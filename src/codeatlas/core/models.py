"""
Modelo de dados universal do Code Atlas.

Todos os conceitos — código, notas, decisões, estudos, interações —
são representados como Node e Edge neste grafo único.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, PrivateAttr, model_validator

# ---------------------------------------------------------------------------
# Tipos de nó
# ---------------------------------------------------------------------------


class NodeType(str, Enum):
    """Todos os tipos de entidade que o grafo pode representar."""

    # ── Estrutura de código ──────────────────────────────────────────────────
    PROJECT = "project"
    DIRECTORY = "directory"
    FILE = "file"
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    VARIABLE = "variable"
    IMPORT = "import"
    CONTRACT = "contract"  # tipo, assinatura, interface, Protocol
    ENDPOINT = "endpoint"  # rota HTTP/RPC
    TEST = "test"
    WORKFLOW = "workflow"  # GitHub Actions, scripts de CI

    # ── Segundo Cérebro ──────────────────────────────────────────────────────
    NOTE = "note"
    CONCEPT = "concept"
    DECISION = "decision"  # ADR — Architecture Decision Record
    INTERACTION = "interaction"  # conversa, reunião, thread
    STUDY = "study"  # nota de estudo / resumo
    PRACTICE = "practice"  # padrão recorrente memorizado
    USE_CASE = "use_case"  # caso de uso / user story
    TAG = "tag"  # tag compartilhada entre nós


# ---------------------------------------------------------------------------
# Tipos de aresta
# ---------------------------------------------------------------------------


class EdgeType(str, Enum):
    """Todos os tipos de relação que o grafo pode expressar."""

    # ── Estruturais (código) ─────────────────────────────────────────────────
    CONTAINS = "contains"  # projeto contém arquivo, arquivo contém função
    IMPORTS = "imports"  # módulo importa outro
    CALLS = "calls"  # função chama outra função
    DEFINES = "defines"  # arquivo define classe/função
    IMPLEMENTS = "implements"  # classe implementa contrato/protocolo
    EXTENDS = "extends"  # classe herda de outra
    TESTS = "tests"  # test cobre função/módulo
    DEPENDS_ON = "depends_on"  # dependência genérica
    EXPOSES = "exposes"  # módulo expõe endpoint

    # ── Segundo Cérebro ──────────────────────────────────────────────────────
    LINKS_TO = "links_to"  # [[wikilink]] bidirecional
    EXEMPLIFIES = "exemplifies"  # nota exemplifica conceito
    DOCUMENTS = "documents"  # nota documenta função/módulo
    USES_PATTERN = "uses_pattern"  # código segue uma prática
    RELATES_TO = "relates_to"  # relação semântica genérica
    TAGGED_WITH = "tagged_with"  # nó tem tag
    REFERENCES = "references"  # nota cita/referencia estudo


# ---------------------------------------------------------------------------
# Nó
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Node(BaseModel):
    """
    Unidade atômica do grafo. Representa qualquer entidade: função Python,
    nota Markdown, decisão arquitetural, caso de uso, etc.

    O campo ``id`` é canônico e imutável após criação. Convenção:
        ``{type}:{file_path}::{label}``

    Exemplos:
        ``function:src/auth/login.py::authenticate``
        ``note:docs/decisions/use-sqlite.md``
        ``concept:authentication``
    """

    id: str
    type: NodeType
    label: str
    file_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    signature: str | None = None  # assinatura completa (funções, métodos)
    docstring: str | None = None  # docstring ou primeiras linhas da nota
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    embedding_id: str | None = None  # ID no ChromaDB
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    model_config = {"frozen": False}

    def touch(self) -> None:
        """Atualiza updated_at para agora."""
        self.updated_at = _now()

    @property
    def short_id(self) -> str:
        """ID legível para exibição (últimos 2 segmentos)."""
        parts = self.id.split(":")
        return ":".join(parts[-2:]) if len(parts) >= 2 else self.id

    def __repr__(self) -> str:
        return f"Node({self.type.value}:{self.label!r})"


# ---------------------------------------------------------------------------
# Aresta
# ---------------------------------------------------------------------------


class Edge(BaseModel):
    """
    Relação dirigida entre dois nós.

    source → [type] → target

    O campo ``id`` é derivado automaticamente se não fornecido.
    """

    id: str | None = None
    source_id: str
    target_id: str
    type: EdgeType
    weight: float = 1.0
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_now)

    @model_validator(mode="after")
    def _set_id(self) -> "Edge":
        if self.id is None:
            self.id = f"{self.source_id}--{self.type.value}-->{self.target_id}"
        return self

    def __repr__(self) -> str:
        return f"Edge({self.source_id} --{self.type.value}--> {self.target_id})"


# ---------------------------------------------------------------------------
# Grafo
# ---------------------------------------------------------------------------


class Graph(BaseModel):
    """
    Grafo de conhecimento completo de um projeto ou vault.

    Em memória usa dicts para acesso O(1) por ID.
    Para persistência, veja ``StorageBackend``.
    """

    project_id: str
    name: str
    description: str = ""
    nodes: dict[str, Node] = Field(default_factory=dict)
    edges: list[Edge] = Field(default_factory=list)
    _edge_ids: set[str | None] = PrivateAttr(default_factory=set)
    _indexed: tuple[int, int] = PrivateAttr(default=(0, -1))
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    # ── Operações de nó ─────────────────────────────────────────────────────

    def add_node(self, node: Node) -> Node:
        """Adiciona ou atualiza um nó. Retorna o nó."""
        self.nodes[node.id] = node
        self.updated_at = _now()
        return node

    def get_node(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)

    def remove_node(self, node_id: str) -> bool:
        """Remove nó e todas as arestas incidentes."""
        if node_id not in self.nodes:
            return False
        del self.nodes[node_id]
        self.edges = [e for e in self.edges if e.source_id != node_id and e.target_id != node_id]
        self.updated_at = _now()
        return True

    # ── Operações de aresta ──────────────────────────────────────────────────

    def add_edge(self, edge: Edge) -> Edge:
        """Adiciona aresta. Verifica se os nós existem."""
        if edge.source_id not in self.nodes:
            raise ValueError(f"Nó de origem não encontrado: {edge.source_id!r}")
        if edge.target_id not in self.nodes:
            raise ValueError(f"Nó de destino não encontrado: {edge.target_id!r}")
        # Evita duplicatas pelo id canônico. ``edges`` é pública: se mudou por fora, reindexa.
        if self._indexed != (id(self.edges), len(self.edges)):
            self._edge_ids = {e.id for e in self.edges}
        if edge.id not in self._edge_ids:
            self.edges.append(edge)
            self._edge_ids.add(edge.id)
            self.updated_at = _now()
        self._indexed = (id(self.edges), len(self.edges))
        return edge

    def edges_from(self, node_id: str, edge_type: EdgeType | None = None) -> list[Edge]:
        """Arestas que saem de node_id."""
        edges = [e for e in self.edges if e.source_id == node_id]
        if edge_type:
            edges = [e for e in edges if e.type == edge_type]
        return edges

    def edges_to(self, node_id: str, edge_type: EdgeType | None = None) -> list[Edge]:
        """Arestas que chegam em node_id."""
        edges = [e for e in self.edges if e.target_id == node_id]
        if edge_type:
            edges = [e for e in edges if e.type == edge_type]
        return edges

    def neighbors(self, node_id: str) -> list[Node]:
        """Nós vizinhos (saída + entrada)."""
        out_ids = {e.target_id for e in self.edges_from(node_id)}
        in_ids = {e.source_id for e in self.edges_to(node_id)}
        all_ids = out_ids | in_ids
        return [self.nodes[nid] for nid in all_ids if nid in self.nodes]

    # ── Filtros ──────────────────────────────────────────────────────────────

    def nodes_by_type(self, node_type: NodeType) -> list[Node]:
        return [n for n in self.nodes.values() if n.type == node_type]

    def nodes_by_tag(self, tag: str) -> list[Node]:
        return [n for n in self.nodes.values() if tag in n.tags]

    def nodes_by_file(self, file_path: str) -> list[Node]:
        return [n for n in self.nodes.values() if n.file_path == file_path]

    # ── Estatísticas ─────────────────────────────────────────────────────────

    @property
    def stats(self) -> dict[str, Any]:
        type_counts: dict[str, int] = {}
        for n in self.nodes.values():
            type_counts[n.type.value] = type_counts.get(n.type.value, 0) + 1
        edge_counts: dict[str, int] = {}
        for e in self.edges:
            edge_counts[e.type.value] = edge_counts.get(e.type.value, 0) + 1
        return {
            "total_nodes": len(self.nodes),
            "total_edges": len(self.edges),
            "nodes_by_type": type_counts,
            "edges_by_type": edge_counts,
        }

    def __repr__(self) -> str:
        return f"Graph({self.name!r}, nodes={len(self.nodes)}, edges={len(self.edges)})"


# ---------------------------------------------------------------------------
# Context Package — contexto estruturado para IA
# ---------------------------------------------------------------------------


class StructuralContext(BaseModel):
    """Relações estruturais verificadas do código."""

    callers: list[str] = Field(default_factory=list)  # IDs de quem chama este nó
    callees: list[str] = Field(default_factory=list)  # IDs que este nó chama
    imports: list[str] = Field(default_factory=list)  # IDs de imports
    imported_by: list[str] = Field(default_factory=list)  # quem importa este módulo
    tests: list[str] = Field(default_factory=list)  # IDs de testes que cobrem
    parent: str | None = None  # nó pai (arquivo/módulo)


class SemanticContext(BaseModel):
    """Contexto semântico enriquecido (gerado ou manual)."""

    summary: str = ""
    responsibility: str = ""
    patterns_used: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    related_concepts: list[str] = Field(default_factory=list)


class ChangeGuidance(BaseModel):
    """Orientações para modificar este nó com segurança."""

    safe_to_modify: bool | None = None
    potential_impacts: list[str] = Field(default_factory=list)
    recommended_tests: list[str] = Field(default_factory=list)
    notes: str = ""


class ContextPackage(BaseModel):
    """
    Pacote de contexto estruturado para consumo por agentes de IA.

    Contém tudo que um LLM precisa para entender e modificar
    um nó do grafo com segurança.
    """

    target: Node
    structural_context: StructuralContext = Field(default_factory=StructuralContext)
    semantic_context: SemanticContext = Field(default_factory=SemanticContext)
    change_guidance: ChangeGuidance = Field(default_factory=ChangeGuidance)
    related_notes: list[Node] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=_now)

    def to_prompt_text(self) -> str:
        """Serializa o pacote como texto para injetar em prompts de IA."""
        lines = [
            f"# Contexto: {self.target.label} ({self.target.type.value})",
            f"ID: {self.target.id}",
        ]
        if self.target.file_path:
            lines.append(f"Arquivo: {self.target.file_path}")
        if self.target.signature:
            lines.append(f"Assinatura: {self.target.signature}")
        if self.target.docstring:
            lines.append(f"Docstring: {self.target.docstring}")

        sc = self.structural_context
        if sc.callers:
            lines.append(f"\nChamado por: {', '.join(sc.callers)}")
        if sc.callees:
            lines.append(f"Chama: {', '.join(sc.callees)}")
        if sc.tests:
            lines.append(f"Testado por: {', '.join(sc.tests)}")

        sem = self.semantic_context
        if sem.summary:
            lines.append(f"\nResumo: {sem.summary}")
        if sem.risks:
            lines.append(f"Riscos: {'; '.join(sem.risks)}")

        cg = self.change_guidance
        if cg.potential_impacts:
            lines.append(f"\nImpactos potenciais: {'; '.join(cg.potential_impacts)}")
        if cg.recommended_tests:
            lines.append(f"Testes recomendados: {', '.join(cg.recommended_tests)}")
        if cg.notes:
            lines.append(f"Limites da analise: {cg.notes}")

        if self.related_notes:
            notes_labels = [n.label for n in self.related_notes]
            lines.append(f"\nNotas relacionadas: {', '.join(notes_labels)}")

        return "\n".join(lines)
