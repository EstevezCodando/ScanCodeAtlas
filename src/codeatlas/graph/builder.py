"""
Graph Builder — monta o grafo de conhecimento a partir dos símbolos extraídos.

Pipeline:
  1. Cria nó PROJECT raiz
  2. Para cada arquivo: cria nó FILE + conecta ao projeto (CONTAINS)
  3. Para cada símbolo: cria nó + conecta ao arquivo/pai (CONTAINS/DEFINES)
  4. Para cada import: cria nó IMPORT + aresta IMPORTS
  5. Enriquece com call graph (CALLS) via análise de AST
  6. Liga cada teste ao código de produção que ele chama (TESTS)
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.graph.incremental import AnalysisCache
from codeatlas.graph.java_index import JavaIndex
from codeatlas.graph.python_calls import NAME_ONLY_WEIGHT
from codeatlas.parsers.base import ParseResult
from codeatlas.parsers.java_parser import JavaParser
from codeatlas.parsers.markdown_parser import MarkdownParser
from codeatlas.parsers.python_parser import PythonParser
from codeatlas.scanner.file_scanner import FileIndex, ScannedFile
from codeatlas.symbols.extractor import (
    SymbolExtractor,
    make_node_id,
)

# Alvos preferidos de um [[wikilink]], em ordem: o que alguém escreveu para ser citado.
_KNOWLEDGE = [
    NodeType.NOTE,
    NodeType.DECISION,
    NodeType.PRACTICE,
    NodeType.STUDY,
    NodeType.INTERACTION,
    NodeType.USE_CASE,
    NodeType.CONCEPT,
]


class GraphBuilder:
    """
    Constrói um Graph a partir de um FileIndex.

    Uso:
        builder = GraphBuilder(project_id="my-proj", name="My Project")
        graph = builder.build(file_index)
    """

    def __init__(self, project_id: str, name: str, root: Path) -> None:
        self.project_id = project_id
        self.name = name
        self.root = root
        self._extractor = SymbolExtractor()
        self._py_parser = PythonParser()
        self._md_parser = MarkdownParser()
        self._java_parser = JavaParser()
        # Mapa: qualified_name → node_id (para resolução de calls)
        self._qualified_to_id: dict[str, str] = {}

    def build(self, index: FileIndex, cache: AnalysisCache | None = None) -> Graph:
        """Constrói e retorna o grafo completo.

        Com ``cache``, relê só os arquivos alterados; o grafo final é o mesmo.
        """
        cache = cache or AnalysisCache()
        cache.keep_only(index)
        graph = Graph(
            project_id=self.project_id,
            name=self.name,
        )

        # 1. Nó raiz do projeto
        project_node = Node(
            id=f"project:{self.project_id}",
            type=NodeType.PROJECT,
            label=self.name,
            metadata={"root": str(self.root)},
        )
        graph.add_node(project_node)

        # 2. Processa cada arquivo
        parse_results: list[ParseResult] = []

        for scanned_file in index.parseable:
            result = cache.result(scanned_file, self._parse_file)
            parse_results.append(result)
            self._add_file_to_graph(graph, scanned_file, result, project_node.id)

        # 3. Enriquece com call graph
        self._add_python_call_edges(graph, parse_results, cache)
        java = JavaIndex(graph)
        for result in parse_results:
            if result.language == "java":
                self._add_java_endpoint_edges(graph, result)
                self._add_java_call_edges(graph, result, java)
                self._add_java_dependency_edges(graph, result, java)

        self._add_test_edges(graph)

        # 4. Resolve wikilinks de notas Markdown
        for result in parse_results:
            if result.language == "markdown":
                self._add_wikilink_edges(graph, result)

        return graph

    # ── Parse ─────────────────────────────────────────────────────────────────

    def _parse_file(self, scanned_file: ScannedFile) -> ParseResult:
        if scanned_file.language == "python":
            return self._py_parser.parse_file(scanned_file.path, self.root)
        elif scanned_file.language == "markdown":
            return self._md_parser.parse_file(scanned_file.path, self.root)
        elif scanned_file.language == "java":
            return self._java_parser.parse_file(scanned_file.path, self.root)
        # Fallback — arquivo indexado mas não parseado em profundidade
        return ParseResult(
            file_path=scanned_file.rel_path,
            language=scanned_file.language,
        )

    # ── Arquivo + Símbolos → Grafo ────────────────────────────────────────────

    def _add_file_to_graph(
        self,
        graph: Graph,
        scanned: ScannedFile,
        result: ParseResult,
        project_node_id: str,
    ) -> None:
        file_node, symbol_nodes, import_nodes = self._extractor.extract(result)

        # Arquivo
        graph.add_node(file_node)
        self._safe_add_edge(
            graph,
            Edge(source_id=project_node_id, target_id=file_node.id, type=EdgeType.CONTAINS),
        )

        # Símbolos
        for node in symbol_nodes:
            graph.add_node(node)
            self._qualified_to_id[node.metadata.get("qualified_name", "")] = node.id

            # Aresta FILE → símbolo (DEFINES)
            parent_id = self._resolve_parent(graph, node, file_node.id)
            if parent_id:
                self._safe_add_edge(
                    graph,
                    Edge(source_id=parent_id, target_id=node.id, type=EdgeType.DEFINES),
                )

        # Imports
        for imp_node in import_nodes:
            graph.add_node(imp_node)
            self._safe_add_edge(
                graph,
                Edge(source_id=file_node.id, target_id=imp_node.id, type=EdgeType.IMPORTS),
            )

    def _resolve_parent(self, graph: Graph, node: Node, file_node_id: str) -> str | None:
        """Encontra o nó pai (arquivo ou classe) para um símbolo."""
        parent_qname = node.metadata.get("parent", "")
        if not parent_qname:
            return file_node_id

        # Tenta resolver pelo qualified_name do pai
        parent_id = self._qualified_to_id.get(parent_qname)
        if parent_id and parent_id in graph.nodes:
            return parent_id

        return file_node_id

    # ── Call Graph ────────────────────────────────────────────────────────────

    def _add_python_call_edges(
        self, graph: Graph, results: list[ParseResult], cache: AnalysisCache
    ) -> None:
        """Adiciona arestas CALLS entre funções, métodos e classes Python.

        Chamadores possíveis, mas não confirmados, ficam em ``metadata["possible_callers"]``
        do alvo: não viram aresta, e evitam que ele pareça código morto.
        """
        found = cache.python_calls(
            self.root, [r.file_path for r in results if r.language == "python"]
        )
        edges = [
            Edge(
                source_id=make_node_id(*call.caller),
                target_id=make_node_id(*call.target),
                type=EdgeType.CALLS,
                weight=NAME_ONLY_WEIGHT if call.resolution == "name" else 1.0,
                metadata={"line": call.line, "resolution": call.resolution},
            )
            for file_calls in found
            for call in file_calls.calls
        ]
        # O resolvedor já entrega pares únicos; evita a checagem linear de add_edge.
        graph.edges.extend(
            e for e in edges if e.source_id in graph.nodes and e.target_id in graph.nodes
        )
        for target in set().union(*(f.possible_targets for f in found)):
            node = graph.nodes.get(make_node_id(*target))
            if node:
                node.metadata["possible_callers"] = True

    # ── Testes ────────────────────────────────────────────────────────────────

    def _add_test_edges(self, graph: Graph) -> None:
        """Liga cada teste ao código de produção que ele chama (TESTS).

        Segue helpers e fixtures dos arquivos de teste e para no primeiro símbolo de
        produção. É ligação estática: não prova que a linha rodou nem que foi verificada.
        """
        callees: dict[str, list[str]] = defaultdict(list)
        for edge in graph.edges:
            if edge.type == EdgeType.CALLS:
                callees[edge.source_id].append(edge.target_id)

        tests = [n for n in graph.nodes.values() if self._is_test_case(n)]
        for test in tests:
            targets: list[str] = []
            seen = {test.id}
            queue = [test.id]
            while queue:
                for target_id in callees.get(queue.pop(), ()):
                    if target_id in seen:
                        continue
                    seen.add(target_id)
                    if graph.nodes[target_id].metadata.get("is_test"):
                        queue.append(target_id)
                    else:
                        targets.append(target_id)
            graph.edges.extend(
                Edge(source_id=test.id, target_id=t, type=EdgeType.TESTS) for t in targets
            )

    @staticmethod
    def _is_test_case(node: Node) -> bool:
        """Teste executável: ``test*`` em arquivo de teste, ou método anotado com ``@Test``."""
        if node.type not in (NodeType.FUNCTION, NodeType.METHOD) or not node.metadata["is_test"]:
            return False
        decorators = node.metadata.get("decorators") or []
        return node.label.startswith("test") or any(
            str(d).lstrip("@").split("(")[0].endswith("Test") for d in decorators
        )

    # ── Java enrichment ──────────────────────────────────────────────────────

    def _add_java_endpoint_edges(self, graph: Graph, result: ParseResult) -> None:
        """Liga cada nó ENDPOINT ao nó METHOD Java correspondente (DEFINES)."""
        # Mapa: qualified_name do método → node_id
        method_map: dict[str, str] = {}
        for node in graph.nodes.values():
            if node.type == NodeType.METHOD and node.file_path == result.file_path:
                qname = node.metadata.get("qualified_name", "")
                if qname:
                    method_map[qname] = node.id

        for node in graph.nodes.values():
            if node.type != NodeType.ENDPOINT or node.file_path != result.file_path:
                continue
            ep_qname = node.metadata.get("qualified_name", "")
            # endpoint qname: "endpoint:pkg.Class.method"
            method_qname = ep_qname.removeprefix("endpoint:")
            method_id = method_map.get(method_qname)
            if method_id:
                self._safe_add_edge(
                    graph,
                    Edge(source_id=method_id, target_id=node.id, type=EdgeType.DEFINES),
                )

    def _add_java_call_edges(self, graph: Graph, result: ParseResult, java: JavaIndex) -> None:
        """
        Adiciona arestas CALLS para Java resolvendo padrões field.method().
        Só resolve chamadas em que o objeto ref é um campo da classe (instância).
        """
        # Coleta: field_name → tipo simples (sem generics)
        field_types: dict[str, str] = {}
        for sym in result.symbols:
            if sym.kind == "variable":
                raw_type = sym.metadata.get("field_type", "")
                if raw_type:
                    simple = raw_type.split("<")[0].strip()
                    field_types[sym.name] = simple

        for sym in result.symbols:
            if sym.kind not in ("method", "function"):
                continue

            calls = sym.metadata.get("method_calls") or []
            if not calls:
                continue

            caller_id = make_node_id("method", sym.file_path, sym.qualified_name)
            if caller_id not in graph.nodes:
                continue

            seen: set[str] = set()
            for obj_ref, method_name in calls:
                class_type = field_types.get(obj_ref)
                if not class_type:
                    continue

                target = java.method(result, class_type, method_name)
                if target and target.id != caller_id and target.id not in seen:
                    seen.add(target.id)
                    self._safe_add_edge(
                        graph,
                        Edge(
                            source_id=caller_id,
                            target_id=target.id,
                            type=EdgeType.CALLS,
                            metadata={"via": f"{obj_ref}.{method_name}"},
                        ),
                    )

    def _add_java_dependency_edges(
        self, graph: Graph, result: ParseResult, java: JavaIndex
    ) -> None:
        """Adiciona arestas DEPENDS_ON entre classes Java com base nos tipos dos campos."""
        for sym in result.symbols:
            if sym.kind not in ("class", "contract"):
                continue

            # Tenta encontrar o nó da classe no grafo
            class_id: str | None = None
            for kind_try in ("class", "contract"):
                candidate = make_node_id(kind_try, sym.file_path, sym.qualified_name)
                if candidate in graph.nodes:
                    class_id = candidate
                    break
            if not class_id:
                continue

            seen: set[str] = set()
            for field_sym in result.symbols:
                if field_sym.kind != "variable":
                    continue
                # Pertence a esta classe?
                if field_sym.parent != sym.qualified_name:
                    continue

                raw_type = field_sym.metadata.get("field_type", "")
                simple_type = raw_type.split("<")[0].strip()
                if not simple_type or simple_type in seen:
                    continue

                target = java.type_named(result, simple_type)
                if target and target.id != class_id:
                    seen.add(simple_type)
                    self._safe_add_edge(
                        graph,
                        Edge(
                            source_id=class_id,
                            target_id=target.id,
                            type=EdgeType.DEPENDS_ON,
                            metadata={
                                "field_name": field_sym.name,
                                "field_type": simple_type,
                            },
                        ),
                    )

    # ── Wikilinks ─────────────────────────────────────────────────────────────

    def _add_wikilink_edges(self, graph: Graph, result: ParseResult) -> None:
        """Adiciona arestas LINKS_TO para wikilinks encontrados em notas."""
        if not result.symbols:
            return

        # Nó raiz da nota
        note_sym = next((s for s in result.symbols if s.kind == "note"), None)
        if not note_sym:
            return

        note_node_id = make_node_id("note", result.file_path, note_sym.qualified_name)
        if note_node_id not in graph.nodes:
            return

        wikilinks = note_sym.metadata.get("wikilinks", [])
        if not wikilinks:
            return
        for link in wikilinks:
            target_name = link.get("target", "")
            if not target_name:
                continue

            # Tenta resolver: procura nós cujo label ou qualified_name bate
            target_node = self._resolve_wikilink(graph, target_name)
            if target_node:
                self._safe_add_edge(
                    graph,
                    Edge(
                        source_id=note_node_id,
                        target_id=target_node.id,
                        type=EdgeType.LINKS_TO,
                        metadata={"alias": link.get("alias", "")},
                    ),
                )

    def _resolve_wikilink(self, graph: Graph, target_name: str) -> Node | None:
        """Nó de mesmo nome: exato antes de sem caixa, nota antes de código, e sem adivinhar."""
        folded = target_name.lower()
        named = [
            node
            for node in graph.nodes.values()
            if node.type not in (NodeType.IMPORT, NodeType.VARIABLE)
            and node.label.lower() == folded
        ]

        def rank(node: Node) -> tuple[bool, int, bool]:
            return (
                node.label != target_name,
                _KNOWLEDGE.index(node.type) if node.type in _KNOWLEDGE else len(_KNOWLEDGE),
                node.type in (NodeType.FUNCTION, NodeType.METHOD),
            )

        if not named:
            return None
        best = min(rank(node) for node in named)
        candidates = [node for node in named if rank(node) == best]
        return candidates[0] if len(candidates) == 1 else None

    # ── Utilitário ────────────────────────────────────────────────────────────

    @staticmethod
    def _safe_add_edge(graph: Graph, edge: Edge) -> None:
        """Adiciona aresta sem lançar exceção se nós não existirem."""
        if edge.source_id in graph.nodes and edge.target_id in graph.nodes:
            try:
                graph.add_edge(edge)
            except ValueError:
                pass
