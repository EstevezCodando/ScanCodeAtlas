"""
Queries de alto nível sobre o grafo de conhecimento.

Funções para:
  - Encontrar quem chama uma função (find_callers)
  - Encontrar dependentes de um módulo (find_dependents)
  - Extrair subgrafo em torno de um nó (subgraph_for)
  - Análise de impacto de mudança (impact_analysis)
  - Listar use cases e práticas
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from codeatlas.core.models import EdgeType, Graph, Node, NodeType


@dataclass
class ImpactReport:
    """Resultado de uma análise de impacto."""

    target: Node
    direct_callers: list[Node] = field(default_factory=list)
    indirect_callers: list[Node] = field(default_factory=list)
    dependent_files: list[Node] = field(default_factory=list)
    covering_tests: list[Node] = field(default_factory=list)
    risk_level: str = "low"  # low | medium | high

    @property
    def total_affected(self) -> int:
        return len(self.direct_callers) + len(self.indirect_callers) + len(self.dependent_files)


class GraphQueries:
    """
    Conjunto de queries sobre um Graph.

    Uso:
        q = GraphQueries(graph)
        callers = q.find_callers("function:src/auth.py::auth.authenticate")
    """

    def __init__(self, graph: Graph) -> None:
        self.graph = graph

    # ── Call graph ────────────────────────────────────────────────────────────

    def find_callers(self, node_id: str, depth: int = 1) -> list[Node]:
        """
        Retorna funções que chamam diretamente (depth=1) ou transitivamente
        o nó dado.
        """
        return self._walk(node_id, depth, lambda n: self._sources(n, EdgeType.CALLS))

    def find_callees(self, node_id: str, depth: int = 1) -> list[Node]:
        """Retorna funções chamadas por node_id."""
        return self._walk(node_id, depth, lambda n: self._targets(n, EdgeType.CALLS))

    def _sources(self, node_id: str, kind: EdgeType | None = None) -> list[str]:
        return [edge.source_id for edge in self.graph.edges_to(node_id, kind)]

    def _targets(self, node_id: str, kind: EdgeType | None = None) -> list[str]:
        return [edge.target_id for edge in self.graph.edges_from(node_id, kind)]

    def _walk(self, start: str, depth: int, step: Callable[[str], list[str]]) -> list[Node]:
        """Nós a até ``depth`` passos, por nível: cada um uma vez, pelo caminho mais curto."""
        seen, level, result = {start}, [start], []
        for _ in range(depth):
            following = []
            for other in dict.fromkeys(o for node_id in level for o in step(node_id)):
                node = self.graph.get_node(other)
                if node and other not in seen:
                    seen.add(other)
                    following.append(other)
                    result.append(node)
            level = following
        return result

    # ── Dependências ──────────────────────────────────────────────────────────

    def find_dependents(self, node_id: str) -> list[Node]:
        """
        Retorna arquivos/módulos que dependem do nó dado
        (via arestas IMPORTS ou DEPENDS_ON).
        """
        result: list[Node] = []
        for edge in self.graph.edges_to(node_id):
            if edge.type in (EdgeType.IMPORTS, EdgeType.DEPENDS_ON):
                node = self.graph.get_node(edge.source_id)
                if node:
                    result.append(node)
        return result

    def find_imports(self, node_id: str) -> list[Node]:
        """Retorna imports do nó dado."""
        result = []
        for edge in self.graph.edges_from(node_id, EdgeType.IMPORTS):
            node = self.graph.get_node(edge.target_id)
            if node:
                result.append(node)
        return result

    # ── Subgrafo ──────────────────────────────────────────────────────────────

    def subgraph_for(self, node_id: str, depth: int = 2) -> Graph:
        """
        Extrai um subgrafo com todos os nós dentro de `depth` hops de node_id.
        Retorna um novo Graph contendo apenas esses nós e as arestas entre eles.
        """
        node = self.graph.get_node(node_id)
        if not node:
            return Graph(project_id=self.graph.project_id, name=f"subgraph:{node_id}")

        near = self._walk(node_id, depth, lambda n: self._targets(n) + self._sources(n))
        visited = {node_id, *(other.id for other in near)}

        subgraph = Graph(
            project_id=self.graph.project_id,
            name=f"subgraph:{node.label}",
        )

        # Adiciona nós
        for nid in visited:
            n = self.graph.get_node(nid)
            if n:
                subgraph.nodes[nid] = n

        # Adiciona arestas internas
        for edge in self.graph.edges:
            if edge.source_id in visited and edge.target_id in visited:
                subgraph.edges.append(edge)

        return subgraph

    # ── Testes ────────────────────────────────────────────────────────────────

    def find_tests_for(self, node_id: str) -> list[Node]:
        """Retorna testes que cobrem o nó dado (arestas TESTS)."""
        result = []
        for edge in self.graph.edges_to(node_id, EdgeType.TESTS):
            node = self.graph.get_node(edge.source_id)
            if node:
                result.append(node)
        return result

    # ── Análise de Impacto ────────────────────────────────────────────────────

    def impact_analysis(self, node_id: str) -> ImpactReport:
        """
        Analisa o impacto de modificar o nó dado.

        Retorna um ImpactReport com:
          - Chamadores diretos e indiretos
          - Arquivos dependentes (via imports)
          - Testes que cobrem
          - Nível de risco estimado
        """
        node = self.graph.get_node(node_id)
        if not node:
            raise ValueError(f"No nao encontrado: {node_id!r}")

        direct_callers = self.find_callers(node_id, depth=1)
        indirect_callers = [
            n for n in self.find_callers(node_id, depth=5) if n not in direct_callers
        ]
        dependent_files = self.find_dependents(node_id)
        covering_tests = self.find_tests_for(node_id)

        total = len(direct_callers) + len(indirect_callers) + len(dependent_files)
        if total == 0:
            risk = "low"
        elif total <= 3:
            risk = "medium"
        else:
            risk = "high"

        return ImpactReport(
            target=node,
            direct_callers=direct_callers,
            indirect_callers=indirect_callers,
            dependent_files=dependent_files,
            covering_tests=covering_tests,
            risk_level=risk,
        )

    # ── Listagens ─────────────────────────────────────────────────────────────

    def list_functions(self, file_path: str | None = None) -> list[Node]:
        """Lista todas as funções e métodos, opcionalmente filtrado por arquivo."""
        nodes = self.graph.nodes_by_type(NodeType.FUNCTION) + self.graph.nodes_by_type(
            NodeType.METHOD
        )
        if file_path:
            nodes = [n for n in nodes if n.file_path == file_path]
        return sorted(nodes, key=lambda n: (n.file_path or "", n.line_start or 0))

    def list_classes(self, file_path: str | None = None) -> list[Node]:
        nodes = self.graph.nodes_by_type(NodeType.CLASS)
        if file_path:
            nodes = [n for n in nodes if n.file_path == file_path]
        return sorted(nodes, key=lambda n: (n.file_path or "", n.line_start or 0))

    def list_notes(self) -> list[Node]:
        return self.graph.nodes_by_type(NodeType.NOTE)

    def list_decisions(self) -> list[Node]:
        return self.graph.nodes_by_type(NodeType.DECISION)

    def list_use_cases(self) -> list[Node]:
        return self.graph.nodes_by_type(NodeType.USE_CASE)

    def orphan_nodes(self) -> list[Node]:
        """Nós sem nenhuma aresta (potencialmente esquecidos)."""
        connected: set[str] = set()
        for edge in self.graph.edges:
            connected.add(edge.source_id)
            connected.add(edge.target_id)
        return [n for n in self.graph.nodes.values() if n.id not in connected]

    # ── Busca ─────────────────────────────────────────────────────────────────

    def search(self, query: str, limit: int = 20) -> list[Node]:
        """Busca textual simples por label, docstring e signature."""
        q = query.lower()
        results: list[tuple[int, Node]] = []

        for node in self.graph.nodes.values():
            score = 0
            if q == node.label.lower():
                score = 100
            elif q in node.label.lower():
                score = 80
            elif node.signature and q in node.signature.lower():
                score = 60
            elif node.docstring and q in node.docstring.lower():
                score = 40
            if score > 0:
                results.append((score, node))

        results.sort(key=lambda x: -x[0])
        return [n for _, n in results[:limit]]
