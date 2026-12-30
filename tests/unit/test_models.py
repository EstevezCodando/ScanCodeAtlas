"""
Testes unitários para core/models.py
"""

from __future__ import annotations

import pytest

from codeatlas.core.models import (
    ChangeGuidance,
    ContextPackage,
    Edge,
    EdgeType,
    Graph,
    Node,
    NodeType,
    SemanticContext,
    StructuralContext,
)

# ---------------------------------------------------------------------------
# Node
# ---------------------------------------------------------------------------


class TestNode:
    def test_create_function_node(self) -> None:
        node = Node(
            id="function:src/auth.py::authenticate",
            type=NodeType.FUNCTION,
            label="authenticate",
            file_path="src/auth.py",
            line_start=10,
            signature="def authenticate(username: str) -> bool",
        )
        assert node.type == NodeType.FUNCTION
        assert node.label == "authenticate"
        assert node.line_start == 10

    def test_short_id(self) -> None:
        node = Node(
            id="function:src/auth.py::authenticate", type=NodeType.FUNCTION, label="authenticate"
        )
        assert "::" in node.short_id or ":" in node.short_id

    def test_touch_updates_timestamp(self) -> None:
        node = Node(id="note:test", type=NodeType.NOTE, label="Test Note")
        original = node.updated_at
        import time

        time.sleep(0.01)
        node.touch()
        assert node.updated_at >= original

    def test_node_defaults(self) -> None:
        node = Node(id="concept:auth", type=NodeType.CONCEPT, label="Authentication")
        assert node.tags == []
        assert node.metadata == {}
        assert node.file_path is None
        assert node.embedding_id is None

    def test_all_code_node_types(self) -> None:
        code_types = [
            NodeType.PROJECT,
            NodeType.FILE,
            NodeType.MODULE,
            NodeType.CLASS,
            NodeType.FUNCTION,
            NodeType.METHOD,
            NodeType.VARIABLE,
            NodeType.IMPORT,
            NodeType.CONTRACT,
            NodeType.ENDPOINT,
            NodeType.TEST,
        ]
        for nt in code_types:
            node = Node(id=f"{nt.value}:test", type=nt, label="test")
            assert node.type == nt

    def test_all_brain_node_types(self) -> None:
        brain_types = [
            NodeType.NOTE,
            NodeType.CONCEPT,
            NodeType.DECISION,
            NodeType.INTERACTION,
            NodeType.STUDY,
            NodeType.PRACTICE,
            NodeType.USE_CASE,
            NodeType.TAG,
        ]
        for nt in brain_types:
            node = Node(id=f"{nt.value}:test", type=nt, label="test")
            assert node.type == nt

    def test_repr(self) -> None:
        node = Node(id="function:src/f.py::foo", type=NodeType.FUNCTION, label="foo")
        assert "function" in repr(node)
        assert "foo" in repr(node)


# ---------------------------------------------------------------------------
# Edge
# ---------------------------------------------------------------------------


class TestEdge:
    def test_create_edge(self) -> None:
        edge = Edge(source_id="node-a", target_id="node-b", type=EdgeType.CALLS)
        assert edge.source_id == "node-a"
        assert edge.target_id == "node-b"
        assert edge.type == EdgeType.CALLS

    def test_id_auto_generated(self) -> None:
        edge = Edge(source_id="a", target_id="b", type=EdgeType.IMPORTS)
        assert edge.id is not None
        assert "a" in edge.id
        assert "b" in edge.id
        assert "imports" in edge.id

    def test_id_explicit(self) -> None:
        edge = Edge(id="custom-id", source_id="a", target_id="b", type=EdgeType.CALLS)
        assert edge.id == "custom-id"

    def test_default_weight(self) -> None:
        edge = Edge(source_id="a", target_id="b", type=EdgeType.CONTAINS)
        assert edge.weight == 1.0

    def test_all_edge_types(self) -> None:
        all_types = list(EdgeType)
        for et in all_types:
            edge = Edge(source_id="x", target_id="y", type=et)
            assert edge.type == et

    def test_repr(self) -> None:
        edge = Edge(source_id="func-a", target_id="func-b", type=EdgeType.CALLS)
        assert "calls" in repr(edge)


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


class TestGraph:
    def test_create_empty_graph(self) -> None:
        g = Graph(project_id="proj-001", name="My Project")
        assert g.project_id == "proj-001"
        assert len(g.nodes) == 0
        assert len(g.edges) == 0

    def test_add_node(self) -> None:
        g = Graph(project_id="p1", name="P1")
        node = Node(id="file:main.py", type=NodeType.FILE, label="main.py")
        g.add_node(node)
        assert "file:main.py" in g.nodes

    def test_add_duplicate_node_replaces(self) -> None:
        g = Graph(project_id="p1", name="P1")
        n1 = Node(id="file:main.py", type=NodeType.FILE, label="main.py")
        n2 = Node(id="file:main.py", type=NodeType.FILE, label="main_updated.py")
        g.add_node(n1)
        g.add_node(n2)
        assert len(g.nodes) == 1
        assert g.nodes["file:main.py"].label == "main_updated.py"

    def test_add_edge_valid(self) -> None:
        g = Graph(project_id="p1", name="P1")
        n1 = Node(id="file:a.py", type=NodeType.FILE, label="a.py")
        n2 = Node(id="file:b.py", type=NodeType.FILE, label="b.py")
        g.add_node(n1)
        g.add_node(n2)
        edge = Edge(source_id="file:a.py", target_id="file:b.py", type=EdgeType.IMPORTS)
        g.add_edge(edge)
        assert len(g.edges) == 1

    def test_add_edge_missing_source_raises(self) -> None:
        g = Graph(project_id="p1", name="P1")
        n = Node(id="file:b.py", type=NodeType.FILE, label="b.py")
        g.add_node(n)
        edge = Edge(source_id="MISSING", target_id="file:b.py", type=EdgeType.IMPORTS)
        with pytest.raises(ValueError, match="origem"):
            g.add_edge(edge)

    def test_add_edge_missing_target_raises(self) -> None:
        g = Graph(project_id="p1", name="P1")
        n = Node(id="file:a.py", type=NodeType.FILE, label="a.py")
        g.add_node(n)
        edge = Edge(source_id="file:a.py", target_id="MISSING", type=EdgeType.IMPORTS)
        with pytest.raises(ValueError, match="destino"):
            g.add_edge(edge)

    def test_add_duplicate_edge_ignored(self) -> None:
        g = Graph(project_id="p1", name="P1")
        n1 = Node(id="a", type=NodeType.FILE, label="a")
        n2 = Node(id="b", type=NodeType.FILE, label="b")
        g.add_node(n1)
        g.add_node(n2)
        edge = Edge(source_id="a", target_id="b", type=EdgeType.CALLS)
        g.add_edge(edge)
        g.add_edge(edge)  # duplicata
        assert len(g.edges) == 1

    def test_remove_node_and_edges(self) -> None:
        g = Graph(project_id="p1", name="P1")
        n1 = Node(id="a", type=NodeType.FILE, label="a")
        n2 = Node(id="b", type=NodeType.FILE, label="b")
        g.add_node(n1)
        g.add_node(n2)
        g.add_edge(Edge(source_id="a", target_id="b", type=EdgeType.IMPORTS))
        g.remove_node("a")
        assert "a" not in g.nodes
        assert len(g.edges) == 0

    def test_edges_from(self) -> None:
        g = Graph(project_id="p1", name="P1")
        for nid in ["a", "b", "c"]:
            g.add_node(Node(id=nid, type=NodeType.FILE, label=nid))
        g.add_edge(Edge(source_id="a", target_id="b", type=EdgeType.IMPORTS))
        g.add_edge(Edge(source_id="a", target_id="c", type=EdgeType.CALLS))
        edges = g.edges_from("a")
        assert len(edges) == 2

    def test_edges_to(self) -> None:
        g = Graph(project_id="p1", name="P1")
        for nid in ["a", "b", "c"]:
            g.add_node(Node(id=nid, type=NodeType.FILE, label=nid))
        g.add_edge(Edge(source_id="a", target_id="c", type=EdgeType.CALLS))
        g.add_edge(Edge(source_id="b", target_id="c", type=EdgeType.CALLS))
        edges = g.edges_to("c")
        assert len(edges) == 2

    def test_neighbors(self) -> None:
        g = Graph(project_id="p1", name="P1")
        for nid in ["a", "b", "c"]:
            g.add_node(Node(id=nid, type=NodeType.FILE, label=nid))
        g.add_edge(Edge(source_id="a", target_id="b", type=EdgeType.IMPORTS))
        g.add_edge(Edge(source_id="c", target_id="a", type=EdgeType.CALLS))
        neighbors = g.neighbors("a")
        neighbor_ids = {n.id for n in neighbors}
        assert "b" in neighbor_ids
        assert "c" in neighbor_ids

    def test_nodes_by_type(self) -> None:
        g = Graph(project_id="p1", name="P1")
        g.add_node(Node(id="f1", type=NodeType.FUNCTION, label="f1"))
        g.add_node(Node(id="f2", type=NodeType.FUNCTION, label="f2"))
        g.add_node(Node(id="c1", type=NodeType.CLASS, label="c1"))
        funcs = g.nodes_by_type(NodeType.FUNCTION)
        assert len(funcs) == 2

    def test_nodes_by_tag(self) -> None:
        g = Graph(project_id="p1", name="P1")
        g.add_node(Node(id="n1", type=NodeType.NOTE, label="n1", tags=["auth", "security"]))
        g.add_node(Node(id="n2", type=NodeType.NOTE, label="n2", tags=["auth"]))
        g.add_node(Node(id="n3", type=NodeType.NOTE, label="n3", tags=["other"]))
        auth_nodes = g.nodes_by_tag("auth")
        assert len(auth_nodes) == 2

    def test_stats(self) -> None:
        g = Graph(project_id="p1", name="P1")
        g.add_node(Node(id="a", type=NodeType.FILE, label="a"))
        g.add_node(Node(id="b", type=NodeType.FUNCTION, label="b"))
        stats = g.stats
        assert stats["total_nodes"] == 2
        assert stats["total_edges"] == 0
        assert "file" in stats["nodes_by_type"]

    def test_repr(self) -> None:
        g = Graph(project_id="p1", name="My Proj")
        assert "My Proj" in repr(g)


# ---------------------------------------------------------------------------
# ContextPackage
# ---------------------------------------------------------------------------


class TestContextPackage:
    def test_to_prompt_text_basic(self) -> None:
        node = Node(
            id="function:src/auth.py::authenticate",
            type=NodeType.FUNCTION,
            label="authenticate",
            file_path="src/auth.py",
            line_start=10,
            signature="def authenticate(u: str) -> bool",
            docstring="Autentica usuário.",
        )
        pkg = ContextPackage(
            target=node,
            structural_context=StructuralContext(
                callers=["function:src/main.py::login"],
                callees=["function:src/db.py::get_user"],
                tests=["test:tests/test_auth.py::test_authenticate"],
            ),
            semantic_context=SemanticContext(
                summary="Verifica credenciais do usuário.",
                risks=["SQL injection se input não sanitizado"],
            ),
            change_guidance=ChangeGuidance(
                safe_to_modify=False,
                potential_impacts=["Login flow quebra"],
                recommended_tests=["test_authenticate", "test_login_integration"],
            ),
        )
        text = pkg.to_prompt_text()
        assert "authenticate" in text
        assert "src/auth.py" in text
        assert "Autentica" in text
        assert "login" in text
        assert "SQL injection" in text
        assert "Login flow" in text
