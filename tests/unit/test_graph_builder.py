"""Testes para graph/builder.py e graph/queries.py"""

from __future__ import annotations

from pathlib import Path

import pytest

from codeatlas.core.models import EdgeType, NodeType
from codeatlas.graph.builder import GraphBuilder
from codeatlas.graph.queries import GraphQueries
from codeatlas.scanner.file_scanner import FileScanner

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_project"


@pytest.fixture(scope="module")
def built_graph():
    """Grafo construído a partir do projeto de exemplo — compartilhado entre testes."""
    scanner = FileScanner(FIXTURES)
    index = scanner.scan()
    builder = GraphBuilder(project_id="sample-proj", name="Sample", root=FIXTURES)
    return builder.build(index)


class TestGraphBuilder:
    def test_has_project_node(self, built_graph) -> None:
        assert "project:sample-proj" in built_graph.nodes

    def test_has_file_nodes(self, built_graph) -> None:
        file_nodes = built_graph.nodes_by_type(NodeType.FILE)
        assert len(file_nodes) >= 2

    def test_has_auth_py_file(self, built_graph) -> None:
        file_ids = [n.id for n in built_graph.nodes_by_type(NodeType.FILE)]
        assert any("auth.py" in fid for fid in file_ids)

    def test_has_class_nodes(self, built_graph) -> None:
        classes = built_graph.nodes_by_type(NodeType.CLASS)
        names = {c.label for c in classes}
        assert "AuthService" in names

    def test_has_function_nodes(self, built_graph) -> None:
        funcs = built_graph.nodes_by_type(NodeType.FUNCTION) + built_graph.nodes_by_type(
            NodeType.METHOD
        )
        names = {f.label for f in funcs}
        assert "authenticate" in names
        assert "validate_token" in names

    def test_has_import_nodes(self, built_graph) -> None:
        imports = built_graph.nodes_by_type(NodeType.IMPORT)
        modules = {n.metadata.get("module_name", "") for n in imports}
        assert "hashlib" in modules
        assert "os" in modules

    def test_has_module_nodes(self, built_graph) -> None:
        modules = built_graph.nodes_by_type(NodeType.MODULE)
        assert len(modules) >= 1

    def test_contains_edges_exist(self, built_graph) -> None:
        contains_edges = [e for e in built_graph.edges if e.type == EdgeType.CONTAINS]
        assert len(contains_edges) >= 1

    def test_defines_edges_exist(self, built_graph) -> None:
        defines_edges = [e for e in built_graph.edges if e.type == EdgeType.DEFINES]
        assert len(defines_edges) >= 1

    def test_imports_edges_exist(self, built_graph) -> None:
        imports_edges = [e for e in built_graph.edges if e.type == EdgeType.IMPORTS]
        assert len(imports_edges) >= 1

    def test_note_node_from_markdown(self, built_graph) -> None:
        notes = built_graph.nodes_by_type(NodeType.NOTE)
        assert len(notes) >= 1

    def test_note_has_tags(self, built_graph) -> None:
        notes = built_graph.nodes_by_type(NodeType.NOTE)
        # decisions.md tem tags: [auth, security, decisions]
        note = notes[0]
        assert isinstance(note.tags, list)

    def test_graph_stats_complete(self, built_graph) -> None:
        stats = built_graph.stats
        assert stats["total_nodes"] > 0
        assert stats["total_edges"] > 0
        assert "function" in stats["nodes_by_type"] or "method" in stats["nodes_by_type"]

    def test_nodes_have_file_paths(self, built_graph) -> None:
        """Funções e classes devem ter file_path preenchido."""
        for node in built_graph.nodes_by_type(NodeType.FUNCTION):
            assert node.file_path is not None
        for node in built_graph.nodes_by_type(NodeType.CLASS):
            assert node.file_path is not None

    def test_nodes_have_line_numbers(self, built_graph) -> None:
        for node in built_graph.nodes_by_type(NodeType.FUNCTION):
            assert node.line_start is not None
            assert node.line_start > 0


class TestGraphQueries:
    def test_search_by_label(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        results = q.search("authenticate")
        assert any(r.label == "authenticate" for r in results)

    def test_search_case_insensitive(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        results = q.search("AUTHSERVICE")
        assert any("AuthService" in r.label or "auth" in r.label.lower() for r in results)

    def test_list_functions(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        funcs = q.list_functions()
        assert len(funcs) >= 3
        names = {f.label for f in funcs}
        assert "authenticate" in names

    def test_list_classes(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        classes = q.list_classes()
        names = {c.label for c in classes}
        assert "AuthService" in names

    def test_list_notes(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        notes = q.list_notes()
        assert len(notes) >= 1

    def test_subgraph_for_class(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        class_node = next(
            n for n in built_graph.nodes_by_type(NodeType.CLASS) if n.label == "AuthService"
        )
        subgraph = q.subgraph_for(class_node.id, depth=1)
        assert class_node.id in subgraph.nodes

    def test_subgraph_includes_neighbors(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        class_node = next(
            n for n in built_graph.nodes_by_type(NodeType.CLASS) if n.label == "AuthService"
        )
        subgraph = q.subgraph_for(class_node.id, depth=2)
        # O subgrafo deve ter mais de 1 nó
        assert len(subgraph.nodes) > 1

    def test_find_callers_empty_for_isolated(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        # Projeto raiz não tem callers
        project_id = "project:sample-proj"
        callers = q.find_callers(project_id)
        assert callers == []

    def test_impact_analysis(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        auth_node = next(
            n for n in built_graph.nodes_by_type(NodeType.METHOD) if n.label == "authenticate"
        )
        report = q.impact_analysis(auth_node.id)
        assert report.target.id == auth_node.id
        assert report.risk_level in ("low", "medium", "high")
        assert report.total_affected >= 0

    def test_impact_unknown_node_raises(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        with pytest.raises(ValueError):
            q.impact_analysis("function:nonexistent::ghost")

    def test_orphan_nodes(self, built_graph) -> None:
        q = GraphQueries(built_graph)
        orphans = q.orphan_nodes()
        # Pode ter ou não — o importante é não lançar exceção
        assert isinstance(orphans, list)
