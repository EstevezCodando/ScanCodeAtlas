"""
Interface abstrata de storage para o Code Atlas.

Qualquer backend (SQLite, ArangoDB, in-memory) deve implementar
``StorageBackend``. Isso garante que o resto do sistema nunca
depende de uma implementação concreta.

Padrão herdado de: mempalace/backends/base.py
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Self

from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType


class StorageBackend(ABC):
    """
    Interface de persistência do grafo de conhecimento.

    Implementações disponíveis:
        - ``SQLiteBackend``  (padrão, zero dependências externas)
        - ``MemoryBackend``  (apenas em testes)
        - ArangoDB (Fase 5+)
    """

    # ── Ciclo de vida ────────────────────────────────────────────────────────

    @abstractmethod
    def initialize(self) -> None:
        """Cria tabelas/coleções/índices necessários. Idempotente."""
        ...

    @abstractmethod
    def close(self) -> None:
        """Fecha conexões. Seguro chamar múltiplas vezes."""
        ...

    # ── Projetos / Grafos ────────────────────────────────────────────────────

    @abstractmethod
    def save_graph_meta(self, graph: Graph) -> None:
        """Persiste metadados do grafo (sem nós/arestas)."""
        ...

    @abstractmethod
    def load_graph(self, project_id: str) -> Graph | None:
        """Carrega grafo completo com todos os nós e arestas."""
        ...

    @abstractmethod
    def list_projects(self) -> list[dict[str, Any]]:
        """Lista projetos: [{id, name, description, created_at, stats}]."""
        ...

    @abstractmethod
    def delete_project(self, project_id: str) -> bool:
        """Remove projeto e todos os seus dados. Retorna True se existia."""
        ...

    # ── Nós ─────────────────────────────────────────────────────────────────

    @abstractmethod
    def upsert_node(self, project_id: str, node: Node) -> Node:
        """Insere ou atualiza um nó. Retorna o nó persistido."""
        ...

    @abstractmethod
    def get_node(self, project_id: str, node_id: str) -> Node | None:
        """Busca nó por ID. Retorna None se não encontrado."""
        ...

    @abstractmethod
    def list_nodes(
        self,
        project_id: str,
        node_type: NodeType | None = None,
        tags: list[str] | None = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[Node]:
        """Lista nós com filtros opcionais."""
        ...

    @abstractmethod
    def delete_node(self, project_id: str, node_id: str) -> bool:
        """Remove nó e arestas incidentes."""
        ...

    # ── Arestas ─────────────────────────────────────────────────────────────

    @abstractmethod
    def upsert_edge(self, project_id: str, edge: Edge) -> Edge:
        """Insere ou atualiza uma aresta."""
        ...

    @abstractmethod
    def get_edges(
        self,
        project_id: str,
        source_id: str | None = None,
        target_id: str | None = None,
        edge_type: EdgeType | None = None,
    ) -> list[Edge]:
        """Busca arestas com filtros opcionais."""
        ...

    @abstractmethod
    def delete_edges_for_node(self, project_id: str, node_id: str) -> int:
        """Remove todas as arestas incidentes em node_id. Retorna count."""
        ...

    # ── Busca ────────────────────────────────────────────────────────────────

    @abstractmethod
    def search_nodes(
        self, project_id: str, query: str, limit: int = 20, node_type: NodeType | None = None
    ) -> list[Node]:
        """Busca textual simples por label, docstring e signature."""
        ...

    # ── Utilitários ──────────────────────────────────────────────────────────

    def __enter__(self) -> Self:
        self.initialize()
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Backend in-memory (para testes e uso temporário)
# ---------------------------------------------------------------------------


class MemoryBackend(StorageBackend):
    """
    Backend totalmente em memória. Não persiste nada.
    Útil para testes unitários e processamento temporário.
    """

    def __init__(self) -> None:
        self._graphs: dict[str, Graph] = {}

    def initialize(self) -> None:
        pass

    def close(self) -> None:
        self._graphs.clear()

    # ── Projetos ─────────────────────────────────────────────────────────────

    def save_graph_meta(self, graph: Graph) -> None:
        if graph.project_id not in self._graphs:
            self._graphs[graph.project_id] = graph
        else:
            existing = self._graphs[graph.project_id]
            existing.name = graph.name
            existing.description = graph.description
            existing.updated_at = graph.updated_at

    def load_graph(self, project_id: str) -> Graph | None:
        return self._graphs.get(project_id)

    def list_projects(self) -> list[dict[str, Any]]:
        return [
            {
                "id": g.project_id,
                "name": g.name,
                "description": g.description,
                "created_at": g.created_at.isoformat(),
                "stats": g.stats,
            }
            for g in self._graphs.values()
        ]

    def delete_project(self, project_id: str) -> bool:
        if project_id in self._graphs:
            del self._graphs[project_id]
            return True
        return False

    # ── Nós ─────────────────────────────────────────────────────────────────

    def upsert_node(self, project_id: str, node: Node) -> Node:
        graph = self._graphs.get(project_id)
        if graph is None:
            raise ValueError(f"Projeto não encontrado: {project_id!r}")
        graph.add_node(node)
        return node

    def get_node(self, project_id: str, node_id: str) -> Node | None:
        graph = self._graphs.get(project_id)
        return graph.get_node(node_id) if graph else None

    def list_nodes(
        self,
        project_id: str,
        node_type: NodeType | None = None,
        tags: list[str] | None = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[Node]:
        graph = self._graphs.get(project_id)
        if not graph:
            return []
        nodes = list(graph.nodes.values())
        if node_type:
            nodes = [n for n in nodes if n.type == node_type]
        if tags:
            nodes = [n for n in nodes if any(t in n.tags for t in tags)]
        return nodes[offset : offset + limit]

    def delete_node(self, project_id: str, node_id: str) -> bool:
        graph = self._graphs.get(project_id)
        return graph.remove_node(node_id) if graph else False

    # ── Arestas ─────────────────────────────────────────────────────────────

    def upsert_edge(self, project_id: str, edge: Edge) -> Edge:
        graph = self._graphs.get(project_id)
        if graph is None:
            raise ValueError(f"Projeto não encontrado: {project_id!r}")
        graph.add_edge(edge)
        return edge

    def get_edges(
        self,
        project_id: str,
        source_id: str | None = None,
        target_id: str | None = None,
        edge_type: EdgeType | None = None,
    ) -> list[Edge]:
        graph = self._graphs.get(project_id)
        if not graph:
            return []
        edges = graph.edges
        if source_id:
            edges = [e for e in edges if e.source_id == source_id]
        if target_id:
            edges = [e for e in edges if e.target_id == target_id]
        if edge_type:
            edges = [e for e in edges if e.type == edge_type]
        return edges

    def delete_edges_for_node(self, project_id: str, node_id: str) -> int:
        graph = self._graphs.get(project_id)
        if not graph:
            return 0
        before = len(graph.edges)
        graph.edges = [e for e in graph.edges if e.source_id != node_id and e.target_id != node_id]
        return before - len(graph.edges)

    def search_nodes(
        self, project_id: str, query: str, limit: int = 20, node_type: NodeType | None = None
    ) -> list[Node]:
        graph = self._graphs.get(project_id)
        if not graph:
            return []
        q = query.lower()
        results = []
        for node in graph.nodes.values():
            text = " ".join(filter(None, [node.label, node.docstring, node.signature]))
            if q in text.lower() and node_type in (None, node.type):
                results.append(node)
            if len(results) >= limit:
                break
        return results
