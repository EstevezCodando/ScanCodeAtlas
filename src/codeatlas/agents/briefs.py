"""O que cada agente recebe: só o que ainda falta decidir, dentro de um teto de tokens."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any

from codeatlas.agents.contracts import CHOICES, FORMATS, ROLES
from codeatlas.agents.review import Review, ReviewError, slug
from codeatlas.analyzers.token_index import estimate_tokens
from codeatlas.core.paths import node_file_path
from codeatlas.mcp.limits import to_json

_BUDGET = 2500  # tokens da lista principal; o resto da resposta cabe em ~1000
_CONTEXT_LINES = 8  # código mostrado antes e depois do trecho citado
_MAX_CODE_LINES = 40


def brief(review: Review, role: str, part: str | None = None) -> dict[str, Any]:
    """Material para um agente trabalhar. Chamar de novo traz o próximo lote."""
    if role not in ROLES:
        raise ReviewError(f"role desconhecido: {role!r}. Use: {', '.join(ROLES)}")
    if part or role == "problemas":
        part = review.check_part(part)
    if role == "estrutura":
        data = _structure(review)
    elif role == "problemas":
        data = _problems(review, review.check_part(part))
    elif role == "verificador":
        data = _to_verify(review, part)
    else:
        data = _to_improve(review)
    data["format"] = FORMATS[role]
    if role in CHOICES:
        data["choices"] = CHOICES[role]
    return {"role": role, **({"part": part} if part else {}), **data}


def _fit(items: list[Any], budget: int = _BUDGET) -> list[Any]:
    """Primeiros itens que cabem no orçamento; ao menos um."""
    used = 0
    kept: list[Any] = []
    for item in items:
        used += estimate_tokens(to_json(item))
        if kept and used > budget:
            break
        kept.append(item)
    return kept


# ── Estrutura ────────────────────────────────────────────────────────────────


def _structure(review: Review) -> dict[str, Any]:
    folder_of = {file: str(PurePosixPath(file).parent) for file in review.files}
    files = Counter(folder_of.values())
    symbols = Counter(folder_of.get(node_file_path(n)) for n in review.symbols.values())
    uses: dict[str, Counter[str]] = defaultdict(Counter)
    for edge in review.ctx.graph_dict["edges"]:
        if edge["type"] != "calls":
            continue
        ends = [review.symbols.get(edge[end]) for end in ("source", "target")]
        if ends[0] and ends[1]:
            source, target = (folder_of.get(node_file_path(n)) for n in ends if n)
            if source and target and source != target:
                uses[source][target] += 1
    folders = [
        {
            "folder": folder,
            "files": count,
            "symbols": symbols[folder],
            "calls": [name for name, _ in uses[folder].most_common(6)],
        }
        for folder, count in files.most_common()
    ]
    shown = _fit(folders, 1800)
    return {
        "files": len(review.files),
        "folders": shown,
        "folders_not_shown": len(folders) - len(shown),
        "central_symbols": _central(review, set(review.files), 15),
        "endpoints": [
            n["label"] for n in review.ctx.graph_dict["nodes"] if n["type"] == "endpoint"
        ][:15],
    }


def _central(review: Review, files: set[str], limit: int) -> list[dict[str, Any]]:
    """Símbolos com mais chamadores, onde um defeito pesa mais."""
    ranked = sorted(
        (n for n in review.symbols.values() if node_file_path(n) in files),
        key=lambda n: (-len(review.sources_of("calls", n["id"])), n["id"]),
    )
    return [
        {
            "id": n["id"],
            "file": node_file_path(n),
            "line": n.get("line_start"),
            "callers": len(review.sources_of("calls", n["id"])),
        }
        for n in ranked[:limit]
    ]


# ── Problemas ────────────────────────────────────────────────────────────────


def _problems(review: Review, part: str) -> dict[str, Any]:
    files = review.parts[part]
    modules = (review.structure or {}).get("modules", [])
    responsibility = next((m["responsibility"] for m in modules if slug(m["name"]) == part), "")
    pending = [{"id": key, **data} for key, data in review.open_candidates(part).items()]
    shown = _fit(pending, 1500)
    known = [
        data["title"]
        for data in review.findings.values()
        if review.part_of(data["evidence"][0]["file"]) == part
    ]
    shown_files = _fit(files, 500)
    decisions = review.decisions_in(files)
    return {
        "responsibility": responsibility,
        **({"decisions": _fit(decisions, 400)} if decisions else {}),
        "files": shown_files,
        "files_not_shown": len(files) - len(shown_files),
        "central_symbols": _central(review, set(files), 8),
        "candidates": shown,
        "candidates_not_shown": len(pending) - len(shown),
        "known_findings": _fit(known, 300),
    }


# ── Verificador ──────────────────────────────────────────────────────────────


def _to_verify(review: Review, part: str | None) -> dict[str, Any]:
    pending = review.findings_with("to_verify", part)
    # Sem gravidade nem impacto: o verificador julga a afirmação, não a importância dela.
    items = [
        {
            "id": key,
            "title": data["title"],
            "claim": data["claim"],
            "kind": data["kind"],
            "evidence": [_evidence(review, e) for e in data["evidence"]],
        }
        for key, data in pending.items()
    ]
    return {"findings": _fit(items), "left": len(items)}


def _evidence(review: Review, evidence: dict[str, Any]) -> dict[str, Any]:
    file = evidence["file"]
    start, end = review.locate(evidence) or (1, 1)
    lines = review.source(file).splitlines()
    first = max(1, start - _CONTEXT_LINES)
    last = min(len(lines), end + _CONTEXT_LINES, first + _MAX_CODE_LINES - 1)
    data: dict[str, Any] = {
        "file": file,
        "line": start,
        "code_from_line": first,
        "code": "\n".join(lines[first - 1 : last]),
    }
    if symbol := review.symbol_at(file, start):
        callers = review.sources_of("calls", symbol["id"])
        data["symbol"] = symbol["id"]
        data["callers"] = callers[:5]
        data["callers_total"] = len(callers)
        data["tests"] = len(review.sources_of("tests", symbol["id"]))
        if decisions := review.decisions_about(symbol["id"]):
            data["decisions"] = _fit(decisions, 300)
        if possible := (symbol.get("metadata") or {}).get("possible_callers"):
            data["possible_callers"] = possible
    return data


# ── Melhorias ────────────────────────────────────────────────────────────────


def _to_improve(review: Review) -> dict[str, Any]:
    verdicts = review.records("verdicts")
    items = [
        {
            "id": key,
            **{name: data[name] for name in ("title", "claim", "impact", "kind", "severity")},
            "verified": verdicts[key]["reason"],
            "symbols": _symbols(review, data["evidence"]),
        }
        for key, data in review.uncovered().items()
    ]
    existing = [data["title"] for data in review.improvements.values()]
    return {
        "findings": _fit(items),
        "left": len(items),
        "existing_improvements": _fit(existing, 300),
    }


def _symbols(review: Review, evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Onde mexer, quem é afetado e que testes já existem."""
    places: dict[str, dict[str, Any]] = {}
    for item in evidence:
        line = (review.locate(item) or (0, 0))[0]
        symbol = review.symbol_at(item["file"], line)
        key = symbol["id"] if symbol else item["file"]
        tests = review.sources_of("tests", key)
        places.setdefault(
            key,
            {
                "id": key,
                "file": item["file"],
                "line": line,
                "callers": len(review.sources_of("calls", key)),
                "tests": tests[:4],
                "tests_total": len(tests),
            },
        )
    return list(places.values())
