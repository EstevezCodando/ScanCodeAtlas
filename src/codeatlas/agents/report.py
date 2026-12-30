"""Situação da revisão e relatório final em Markdown."""

from __future__ import annotations

from typing import Any

from codeatlas.agents.contracts import SEVERITIES
from codeatlas.agents.review import Review
from codeatlas.core.files import write_atomic

REPORT_FILE = "REPORT.md"
_SEVERITY = {"critical": "crítico", "warning": "aviso", "info": "info"}
_EFFORT = {"small": "pequeno", "medium": "médio", "large": "grande"}
_RISK = {"low": "baixo", "medium": "médio", "high": "alto"}


def status(review: Review) -> dict[str, Any]:
    """O que está pronto, o que falta e qual agente vem a seguir. Atualiza o relatório."""
    counts = {
        name: len(review.findings_with(name))
        for name in ("to_verify", "confirmed", "refuted", "uncertain")
    }
    counts["outdated"] = len(review.records("findings")) - len(review.findings)
    review.dir.mkdir(parents=True, exist_ok=True)
    path = review.dir / REPORT_FILE
    write_atomic(path, _render(review))
    return {
        "parts": [
            {
                "part": part,
                "files": len(files),
                "open_candidates": len(review.open_candidates(part)),
                "reviewed": review.is_reviewed(part),
            }
            for part, files in review.parts.items()
        ],
        "findings": counts,
        "improvements": len(review.improvements),
        "applied": len(review.applied),
        "deferred": len(set(review.records("deferred")) & set(review.findings_with("confirmed"))),
        "next": _next(review),
        "report": str(path),
    }


def _next(review: Review) -> dict[str, Any] | None:
    """Próximo agente; ``parts`` lista as partes que podem ir para agentes simultâneos."""
    if review.structure is None:
        return {"role": "estrutura"}
    if parts := [part for part in review.parts if not review.is_reviewed(part)]:
        return {"role": "problemas", "parts": parts}
    if parts := [part for part in review.parts if review.findings_with("to_verify", part)]:
        return {"role": "verificador", "parts": parts}
    return {"role": "melhorias"} if review.uncovered() else None


# ── Relatório ────────────────────────────────────────────────────────────────


def _render(review: Review) -> str:
    lines = [f"# Revisão de {review.ctx.name}", ""]
    if review.structure:
        lines += [review.structure["summary"], "", "## Módulos", ""]
        lines += [
            f"- **{m['name']}** ({', '.join(f'`{p}`' for p in m['paths'])}): {m['responsibility']}"
            for m in review.structure["modules"]
        ]
        lines += [f"- {note}" for note in review.structure["notes"]] + [""]
    lines += _improvements(review)
    if review.applied:
        lines += ["## Melhorias aplicadas", "", *(f"- {d['title']}" for d in review.applied), ""]
    lines += _findings(review, "confirmed", "Problemas confirmados")
    lines += _findings(review, "uncertain", "Sem conclusão")
    lines += _findings(review, "to_verify", "Ainda não verificados")
    lines += _findings(review, "refuted", "Descartados na verificação")
    return "\n".join(lines).rstrip() + "\n"


def _improvements(review: Review) -> list[str]:
    def weight(item: tuple[str, dict[str, Any]]) -> tuple[int, int]:
        """Resolve o mais grave antes e, entre iguais, o que custa menos."""
        data = item[1]
        worst = min(SEVERITIES.index(review.findings[f]["severity"]) for f in data["findings"])
        return worst, list(_EFFORT).index(data["effort"])

    found = sorted(review.improvements.items(), key=weight)
    lines = ["## Melhorias, por prioridade", ""] if found else []
    for number, (key, data) in enumerate(found, 1):
        solved = "; ".join(review.findings[f]["title"] for f in data["findings"])
        lines += [
            f"### {number}. {data['title']}",
            "",
            data["change"],
            "",
            f"- **Resolve:** {solved}",
            f"- **Esforço:** {_EFFORT[data['effort']]} · **Risco:** {_RISK[data['risk']]}",
            f"- **Arquivos:** {', '.join(f'`{f}`' for f in data['files'])}",
            f"- **Aplicar:** `codeatlas tdd start --improvement {key}`",
            "- **Testes antes da mudança:**",
            *(f"    - {test}" for test in data["tests_first"]),
            "- **Passos:**",
            *(f"    {i}. {step}" for i, step in enumerate(data["steps"], 1)),
            "",
        ]
    return lines


def _findings(review: Review, wanted: str, title: str) -> list[str]:
    found = review.findings_with(wanted)
    lines = [f"## {title} ({len(found)})", ""] if found else []
    for key, data in found.items():
        places = [
            f"`{e['file']}:{(review.locate(e) or (e['line'], 0))[0]}`" for e in data["evidence"]
        ]
        lines += [
            f"- **{data['title']}** ({_SEVERITY[data['severity']]}, {', '.join(places)}): "
            f"{data['claim']} {data['impact']}"
        ]
        if verdict := review.records("verdicts").get(key):
            lines.append(f"    - Verificação: {verdict['reason']}")
        if wanted == "confirmed" and (later := review.records("deferred").get(key)):
            lines.append(f"    - Adiado: {later['reason']}")
    return [*lines, ""] if found else []
