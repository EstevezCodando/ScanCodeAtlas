"""Contratos da análise: o que é uma etapa e o formato dos arquivos trocados entre elas."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from codeatlas.analyzers.code_quality import Issue, Severity
from codeatlas.core.files import write_atomic
from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType

if TYPE_CHECKING:
    from codeatlas.pipeline.context import Context

SOURCES = "sources"  # entrada especial: os arquivos do projeto, e não um arquivo do atlas


@dataclass(frozen=True)
class Stage:
    """Uma etapa da análise.

    ``action`` só pode ler ``inputs`` e só pode gravar ``outputs`` (nomes de arquivos em
    ``.codeatlas/``) e ``side_effects`` (arquivos na raiz do projeto).
    """

    name: str
    summary: str
    action: Callable[[Context], dict[str, Any]]  # devolve os números do resultado
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    requires: tuple[str, ...] = ()
    side_effects: tuple[str, ...] = ()
    optional: bool = False  # falhar não invalida o scan

    def to_dict(self) -> dict[str, Any]:
        """Contrato da etapa, sem a implementação."""
        return {
            "stage": self.name,
            "summary": self.summary,
            "requires": list(self.requires),
            "inputs": list(self.inputs),
            "outputs": list(self.outputs),
            "side_effects": list(self.side_effects),
            "optional": self.optional,
        }


@dataclass
class StageResult:
    """O que aconteceu com uma etapa em uma execução.

    ``status``: ``done`` (executada), ``cached`` (já estava em dia), ``kept`` (usada como
    está, a pedido), ``failed`` ou ``skipped`` (depende de uma que falhou).
    """

    stage: str
    status: str
    outputs: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("done", "cached", "kept")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ContractError(ValueError):
    """Arquivo de entrada ausente ou fora do formato combinado."""

    def __init__(self, name: str, stage: str, reason: str) -> None:
        super().__init__(f"{name}: {reason}. Para gerar: codeatlas run {stage}")


# ---------------------------------------------------------------------------
# Arquivos
# ---------------------------------------------------------------------------


def read_json(atlas_dir: Path, name: str, stage: str) -> dict[str, Any]:
    """Objeto JSON gravado pela etapa ``stage``."""
    try:
        data = json.loads((atlas_dir / name).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ContractError(name, stage, "arquivo ausente ou ilegível") from exc
    except ValueError as exc:
        raise ContractError(name, stage, "JSON inválido") from exc
    if not isinstance(data, dict):
        raise ContractError(name, stage, "esperado um objeto JSON")
    return data


def write_json(path: Path, data: Any) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))


def load_graph_dict(atlas_dir: Path) -> dict[str, Any]:
    """graph.json como dicionário, com ``nodes`` e ``edges`` garantidos."""
    data = read_json(atlas_dir, "graph.json", "structure")
    if not isinstance(data.get("nodes"), list) or not isinstance(data.get("edges", []), list):
        raise ContractError("graph.json", "structure", "faltam as listas nodes e edges")
    data.setdefault("edges", [])
    return data


def load_graph(atlas_dir: Path, strict: bool = True) -> Graph:
    """Grafo gravado em graph.json. ``strict=False`` ignora itens malformados."""
    data = load_graph_dict(atlas_dir)
    graph = Graph(
        project_id=data.get("project_id", atlas_dir.parent.name),
        name=data.get("name", atlas_dir.parent.name),
        description=data.get("description", ""),
    )
    for raw in data["nodes"]:
        try:
            node = _node(raw)
        except (TypeError, ValueError, KeyError) as exc:
            if strict:
                raise ContractError("graph.json", "structure", f"nó inválido ({exc})") from exc
            continue
        graph.nodes[node.id] = node
    for raw in data["edges"]:
        try:
            graph.edges.append(_edge(raw))
        except (TypeError, ValueError, KeyError) as exc:
            if strict:
                raise ContractError("graph.json", "structure", f"aresta inválida ({exc})") from exc
    return graph


def _node(raw: dict[str, Any]) -> Node:
    return Node(
        id=raw["id"],
        type=NodeType(raw["type"]),
        label=raw["label"],
        file_path=raw.get("file_path"),
        line_start=raw.get("line_start"),
        line_end=raw.get("line_end"),
        signature=raw.get("signature"),
        docstring=raw.get("docstring"),
        tags=raw.get("tags", []),
        metadata=raw.get("metadata", {}),
    )


def _edge(raw: dict[str, Any]) -> Edge:
    return Edge(
        id=raw.get("id"),
        source_id=raw.get("source") or raw["source_id"],
        target_id=raw.get("target") or raw["target_id"],
        type=EdgeType(raw["type"]),
        weight=raw.get("weight", 1.0),
        metadata=raw.get("metadata", {}),
    )


def save_issues(atlas_dir: Path, issues: list[Issue]) -> None:
    """Grava issues.json: total, contagem por severidade e a lista de problemas."""
    found = Counter(issue.severity for issue in issues)
    data = {
        "total": len(issues),
        "by_severity": {severity.value: found[severity] for severity in Severity},
        "issues": [asdict(issue) for issue in issues],
    }
    write_json(atlas_dir / "issues.json", data)


def load_issues(atlas_dir: Path) -> list[Issue]:
    """Problemas gravados pela etapa quality."""
    data = read_json(atlas_dir, "issues.json", "quality")
    try:
        return [Issue(**{**raw, "severity": Severity(raw["severity"])}) for raw in data["issues"]]
    except (TypeError, ValueError, KeyError) as exc:
        raise ContractError("issues.json", "quality", f"problema inválido ({exc})") from exc
