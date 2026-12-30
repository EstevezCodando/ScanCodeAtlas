"""Situação da revisão: o que os agentes já entregaram e o que ainda vale.

Cada registro é um arquivo em ``.codeatlas/agents/``, com nome tirado do conteúdo. Agentes
simultâneos não disputam o mesmo arquivo, e reenviar a mesma resposta não duplica nada.
Um achado vale enquanto os trechos que o provam existirem no código.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from functools import cached_property
from typing import Any

from codeatlas.agents.contracts import SEVERITIES
from codeatlas.agents.project_view import ProjectView
from codeatlas.analyzers.hotspots import rank_issues
from codeatlas.pipeline import Context, check, run
from codeatlas.pipeline.contracts import load_issues, write_json

AGENTS_DIR = "agents"
REST = "restante"  # arquivos que nenhum módulo cobre


class ReviewError(ValueError):
    """Pedido que não pode ser atendido na situação atual da revisão."""


def record_id(prefix: str, *parts: Any) -> str:
    """Identificador estável, derivado do conteúdo."""
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
    return f"{prefix}-{digest[:10]}"


def slug(name: str) -> str:
    """Nome de parte: minúsculas sem acento, separadas por hífen."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def clean_path(path: str) -> str:
    """Caminho relativo com barras normais; a raiz do projeto é ``.``."""
    return path.replace("\\", "/").removeprefix("./").rstrip("/") or "."


def covers(path: str, file: str) -> bool:
    """True se ``path`` é o arquivo ou uma pasta que o contém."""
    return path == "." or file == path or file.startswith(f"{path}/")


class Review(ProjectView):
    """Revisão de um projeto. Atualiza o grafo e os problemas antes de ler a situação.

    ``snapshot=True`` usa o graph.json como está, para quem já cuida de atualizá-lo.
    """

    def __init__(self, ctx: Context, snapshot: bool = False) -> None:
        check(run(ctx, ["quality"], snapshot=snapshot), optional=False)
        super().__init__(ctx)
        self.dir = ctx.atlas_dir / AGENTS_DIR

    # ── Registros ────────────────────────────────────────────────────────────

    def save(self, kind: str, name: str, data: dict[str, Any]) -> None:
        """Grava um registro e descarta o que foi calculado com os anteriores."""
        folder = self.dir / kind
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / f"{name}.json", data)
        for key in ("_records", "structure", "findings", "improvements", "parts"):
            self.__dict__.pop(key, None)

    def records(self, kind: str) -> dict[str, dict[str, Any]]:
        """Registros de um tipo, por identificador."""
        return self._records.get(kind, {})

    @cached_property
    def _records(self) -> dict[str, dict[str, dict[str, Any]]]:
        found: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for path in sorted(self.dir.glob("*/*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue  # equivale a não ter sido entregue
            if isinstance(data, dict):
                found[path.parent.name][path.stem] = data
        return found

    # ── Partes: a divisão do projeto entre agentes ───────────────────────────

    @cached_property
    def structure(self) -> dict[str, Any] | None:
        return self.records("structure").get("structure")

    def part_of(self, file: str) -> str:
        """Parte dona do arquivo: a do módulo com o caminho mais específico."""
        modules = (self.structure or {}).get("modules", [])
        owners = [
            (0 if path == "." else len(path), slug(module["name"]))
            for module in modules
            for path in module["paths"]
            if file and covers(path, file)
        ]
        return max(owners, key=lambda owner: owner[0])[1] if owners else REST

    @cached_property
    def parts(self) -> dict[str, list[str]]:
        """Arquivos de cada parte. Vazio enquanto não houver estrutura."""
        if self.structure is None:
            return {}
        parts: dict[str, list[str]] = {slug(m["name"]): [] for m in self.structure["modules"]}
        for file in self.files:
            parts.setdefault(self.part_of(file), []).append(file)
        for candidate in self.candidates.values():
            parts.setdefault(self.part_of(candidate["file"]), [])
        return {name: files for name, files in parts.items() if files or name == REST}

    def check_part(self, part: str | None) -> str:
        """Parte válida, ou ReviewError dizendo quais existem."""
        if self.structure is None:
            raise ReviewError("Falta a estrutura: execute antes o agente estrutura.")
        if part not in self.parts:
            raise ReviewError(f"part desconhecida: {part!r}. Partes: {', '.join(self.parts)}")
        return part

    # ── Candidatos: o que a análise estática apontou ─────────────────────────

    @cached_property
    def candidates(self) -> dict[str, dict[str, Any]]:
        """Problemas críticos e avisos da etapa quality, dos mais centrais para os menos."""
        found = {}
        for issue in rank_issues(load_issues(self.ctx.atlas_dir), self.ctx.graph_dict):
            if issue.severity.value == "info":
                continue
            file = clean_path(issue.file_path) if issue.file_path else ""
            found[record_id("c", issue.rule_id, file, issue.title)] = {
                "rule": issue.rule_id,
                "severity": issue.severity.value,
                "file": file,
                "line": issue.line_start,
                "description": issue.description,
                **({"paths": issue.extra["paths"]} if "paths" in issue.extra else {}),
            }
        return found

    def open_candidates(self, part: str) -> dict[str, dict[str, Any]]:
        """Candidatos da parte sem decisão, ou ligados a um achado que deixou de valer."""
        triage = self.records("triage")
        return {
            key: candidate
            for key, candidate in self.candidates.items()
            if self.part_of(candidate["file"]) == part
            and (
                key not in triage
                or (triage[key].get("finding") and triage[key]["finding"] not in self.findings)
            )
        }

    def is_reviewed(self, part: str) -> bool:
        """True se não resta candidato e um agente já leu a parte, ou se nela não há código."""
        if self.open_candidates(part):
            return False
        has_code = any(file in self._symbols_by_file for file in self.parts[part])
        return part in self.records("reviews") or not has_code

    # ── Achados e melhorias ──────────────────────────────────────────────────

    @cached_property
    def findings(self) -> dict[str, dict[str, Any]]:
        """Achados cujos trechos ainda existem, com ``status``; os mais graves antes."""
        verdicts = self.records("verdicts")
        current = {
            key: {**data, "status": verdicts.get(key, {}).get("verdict", "to_verify")}
            for key, data in self.records("findings").items()
            if all(self.locate(evidence) for evidence in data["evidence"])
        }
        return dict(sorted(current.items(), key=lambda i: SEVERITIES.index(i[1]["severity"])))

    def findings_with(self, status: str, part: str | None = None) -> dict[str, dict[str, Any]]:
        return {
            key: data
            for key, data in self.findings.items()
            if data["status"] == status
            and (part is None or self.part_of(data["evidence"][0]["file"]) == part)
        }

    @cached_property
    def improvements(self) -> dict[str, dict[str, Any]]:
        """Melhorias por aplicar, em que todos os achados continuam confirmados."""
        confirmed = self.findings_with("confirmed")
        return {
            key: data
            for key, data in self.records("improvements").items()
            if set(data["findings"]) <= set(confirmed) and key not in self.records("applied")
        }

    @property
    def applied(self) -> list[dict[str, Any]]:
        """Melhorias concluídas em um ciclo de ``codeatlas tdd``."""
        proposed = self.records("improvements")
        return [proposed[key] for key in self.records("applied") if key in proposed]

    def uncovered(self) -> dict[str, dict[str, Any]]:
        """Achados confirmados sem melhoria e sem justificativa para adiar."""
        proposed = [*self.improvements.values(), *self.applied]
        done = {finding for data in proposed for finding in data["findings"]}
        done |= set(self.records("deferred"))
        return {k: v for k, v in self.findings_with("confirmed").items() if k not in done}
