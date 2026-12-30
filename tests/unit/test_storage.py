"""
Testes unitários para storage backends (MemoryBackend e SQLiteBackend).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.core.storage import MemoryBackend

PROJECT_ID = "test-proj-001"


def make_graph() -> Graph:
    return Graph(project_id=PROJECT_ID, name="Test", description="desc")


def make_node(nid: str, ntype: NodeType = NodeType.FUNCTION, label: str | None = None) -> Node:
    return Node(id=nid, type=ntype, label=label or nid, file_path="src/test.py")


def make_edge(src: str, tgt: str, etype: EdgeType = EdgeType.CALLS) -> Edge:
    return Edge(source_id=src, target_id=tgt, type=etype)


# ---------------------------------------------------------------------------
# Testes com MemoryBackend
# ---------------------------------------------------------------------------


class TestMemoryBackend:
    def test_initialize_and_close(self) -> None:
        backend = MemoryBackend()
        backend.initialize()
        backend.close()

    def test_context_manager(self) -> None:
        with MemoryBackend() as backend:
            assert backend is not None

    def test_save_and_load_graph(self) -> None:
        with MemoryBackend() as backend:
            graph = make_graph()
            backend.save_graph_meta(graph)
            loaded = backend.load_graph(PROJECT_ID)
            assert loaded is not None
            assert loaded.name == "Test"

    def test_load_nonexistent_graph_returns_none(self) -> None:
        with MemoryBackend() as backend:
            assert backend.load_graph("no-such-id") is None

    def test_list_projects(self) -> None:
        with MemoryBackend() as backend:
            backend.save_graph_meta(make_graph())
            projects = backend.list_projects()
            assert len(projects) == 1
            assert projects[0]["id"] == PROJECT_ID

    def test_delete_project(self) -> None:
        with MemoryBackend() as backend:
            backend.save_graph_meta(make_graph())
            assert backend.delete_project(PROJECT_ID) is True
            assert backend.load_graph(PROJECT_ID) is None

    def test_upsert_and_get_node(self) -> None:
        with MemoryBackend() as backend:
            backend.save_graph_meta(make_graph())
            node = make_node("func:test::foo", NodeType.FUNCTION)
            backend.upsert_node(PROJECT_ID, node)
            fetched = backend.get_node(PROJECT_ID, "func:test::foo")
            assert fetched is not None
            assert fetched.label == "func:test::foo"

    def test_upsert_node_unknown_project_raises(self) -> None:
        with MemoryBackend() as backend:
            node = make_node("n1")
            with pytest.raises(ValueError):
                backend.upsert_node("ghost-project", node)

    def test_delete_node(self) -> None:
        with MemoryBackend() as backend:
            backend.save_graph_meta(make_graph())
            node = make_node("n1")
            backend.upsert_node(PROJECT_ID, node)
            assert backend.delete_node(PROJECT_ID, "n1") is True
            assert backend.get_node(PROJECT_ID, "n1") is None

    def test_list_nodes_with_type_filter(self) -> None:
        with MemoryBackend() as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(PROJECT_ID, make_node("f1", NodeType.FUNCTION))
            backend.upsert_node(PROJECT_ID, make_node("f2", NodeType.FUNCTION))
            backend.upsert_node(PROJECT_ID, make_node("c1", NodeType.CLASS))
            funcs = backend.list_nodes(PROJECT_ID, node_type=NodeType.FUNCTION)
            assert len(funcs) == 2

    def test_upsert_and_get_edges(self) -> None:
        with MemoryBackend() as backend:
            graph = make_graph()
            graph.add_node(make_node("a"))
            graph.add_node(make_node("b"))
            backend.save_graph_meta(graph)
            backend.upsert_node(PROJECT_ID, make_node("a"))
            backend.upsert_node(PROJECT_ID, make_node("b"))
            edge = make_edge("a", "b")
            backend.upsert_edge(PROJECT_ID, edge)
            edges = backend.get_edges(PROJECT_ID, source_id="a")
            assert len(edges) >= 1

    def test_search_nodes(self) -> None:
        with MemoryBackend() as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(
                PROJECT_ID,
                Node(
                    id="n1",
                    type=NodeType.FUNCTION,
                    label="authenticate_user",
                    docstring="Autentica o usuário com senha.",
                ),
            )
            backend.upsert_node(PROJECT_ID, Node(id="n2", type=NodeType.FUNCTION, label="logout"))
            results = backend.search_nodes(PROJECT_ID, "autent")
            labels = [r.label for r in results]
            assert "authenticate_user" in labels


# ---------------------------------------------------------------------------
# Testes com SQLiteBackend
# ---------------------------------------------------------------------------


class TestSQLiteBackend:
    @pytest.fixture
    def db_path(self, tmp_path: Path) -> Path:
        return tmp_path / "test_atlas.db"

    def test_initialize_creates_file(self, db_path: Path) -> None:
        with SQLiteBackend(db_path):
            assert db_path.exists()

    def test_save_and_load_graph(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            graph = make_graph()
            backend.save_graph_meta(graph)
            loaded = backend.load_graph(PROJECT_ID)
            assert loaded is not None
            assert loaded.name == "Test"

    def test_load_nonexistent_graph(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            assert backend.load_graph("ghost") is None

    def test_upsert_and_get_node(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            node = Node(
                id="function:src/auth.py::login",
                type=NodeType.FUNCTION,
                label="login",
                file_path="src/auth.py",
                line_start=5,
                signature="def login(u: str) -> bool",
                docstring="Login do usuário.",
                tags=["auth"],
                metadata={"complexity": 3},
            )
            backend.upsert_node(PROJECT_ID, node)
            fetched = backend.get_node(PROJECT_ID, "function:src/auth.py::login")
            assert fetched is not None
            assert fetched.label == "login"
            assert fetched.tags == ["auth"]
            assert fetched.metadata == {"complexity": 3}
            assert fetched.line_start == 5

    def test_upsert_updates_existing_node(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            node = make_node("n1", label="original")
            backend.upsert_node(PROJECT_ID, node)
            node.label = "updated"
            node.touch()
            backend.upsert_node(PROJECT_ID, node)
            fetched = backend.get_node(PROJECT_ID, "n1")
            assert fetched.label == "updated"

    def test_delete_node(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(PROJECT_ID, make_node("n1"))
            assert backend.delete_node(PROJECT_ID, "n1") is True
            assert backend.get_node(PROJECT_ID, "n1") is None

    def test_delete_nonexistent_node(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            assert backend.delete_node(PROJECT_ID, "ghost") is False

    def test_list_nodes_by_type(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            for i in range(3):
                backend.upsert_node(PROJECT_ID, make_node(f"func-{i}", NodeType.FUNCTION))
            backend.upsert_node(PROJECT_ID, make_node("class-1", NodeType.CLASS))
            funcs = backend.list_nodes(PROJECT_ID, node_type=NodeType.FUNCTION)
            assert len(funcs) == 3

    def test_upsert_and_query_edges(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(PROJECT_ID, make_node("a"))
            backend.upsert_node(PROJECT_ID, make_node("b"))
            backend.upsert_node(PROJECT_ID, make_node("c"))
            backend.upsert_edge(PROJECT_ID, make_edge("a", "b", EdgeType.CALLS))
            backend.upsert_edge(PROJECT_ID, make_edge("a", "c", EdgeType.IMPORTS))

            all_from_a = backend.get_edges(PROJECT_ID, source_id="a")
            assert len(all_from_a) == 2

            calls_from_a = backend.get_edges(PROJECT_ID, source_id="a", edge_type=EdgeType.CALLS)
            assert len(calls_from_a) == 1
            assert calls_from_a[0].target_id == "b"

    def test_delete_edges_for_node(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(PROJECT_ID, make_node("a"))
            backend.upsert_node(PROJECT_ID, make_node("b"))
            backend.upsert_edge(PROJECT_ID, make_edge("a", "b"))
            count = backend.delete_edges_for_node(PROJECT_ID, "a")
            assert count == 1
            assert backend.get_edges(PROJECT_ID, source_id="a") == []

    def test_search_nodes(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(
                PROJECT_ID,
                Node(
                    id="n1",
                    type=NodeType.FUNCTION,
                    label="validate_token",
                    docstring="Valida JWT token de autenticação.",
                ),
            )
            backend.upsert_node(PROJECT_ID, Node(id="n2", type=NodeType.FUNCTION, label="logout"))
            results = backend.search_nodes(PROJECT_ID, "token")
            assert any(r.id == "n1" for r in results)

    def test_list_projects(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            g1 = Graph(project_id="p1", name="Project One")
            g2 = Graph(project_id="p2", name="Project Two")
            backend.save_graph_meta(g1)
            backend.save_graph_meta(g2)
            projects = backend.list_projects()
            ids = [p["id"] for p in projects]
            assert "p1" in ids
            assert "p2" in ids

    def test_delete_project(self, db_path: Path) -> None:
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            assert backend.delete_project(PROJECT_ID) is True
            assert backend.load_graph(PROJECT_ID) is None

    def test_persistence_across_connections(self, db_path: Path) -> None:
        """Dados persistem quando a conexão é fechada e reaberta."""
        with SQLiteBackend(db_path) as backend:
            backend.save_graph_meta(make_graph())
            backend.upsert_node(
                PROJECT_ID, Node(id="persistent-node", type=NodeType.NOTE, label="Nota persistente")
            )

        with SQLiteBackend(db_path) as backend:
            node = backend.get_node(PROJECT_ID, "persistent-node")
            assert node is not None
            assert node.label == "Nota persistente"
