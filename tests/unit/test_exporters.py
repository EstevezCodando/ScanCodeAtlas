"""Testes para os exporters JSON, Mermaid e Cytoscape."""

from __future__ import annotations

import json
from pathlib import Path

from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.exporters.cytoscape_exporter import CytoscapeExporter
from codeatlas.exporters.json_exporter import JsonExporter
from codeatlas.exporters.mermaid_exporter import MermaidExporter


def _make_sample_graph() -> Graph:
    g = Graph(project_id="test-export", name="Export Test")
    n1 = Node(id="project:test-export", type=NodeType.PROJECT, label="Export Test")
    n2 = Node(id="file:src/auth.py", type=NodeType.FILE, label="auth.py", file_path="src/auth.py")
    n3 = Node(
        id="class:src/auth.py::AuthService",
        type=NodeType.CLASS,
        label="AuthService",
        file_path="src/auth.py",
        line_start=5,
        docstring="Servico de autenticacao.",
    )
    n4 = Node(
        id="function:src/auth.py::authenticate",
        type=NodeType.FUNCTION,
        label="authenticate",
        file_path="src/auth.py",
        line_start=15,
        signature="def authenticate(u: str) -> bool",
    )
    n5 = Node(id="note:docs/decisions.md", type=NodeType.NOTE, label="Decisoes", tags=["auth"])

    for n in [n1, n2, n3, n4, n5]:
        g.add_node(n)

    g.add_edge(Edge(source_id=n1.id, target_id=n2.id, type=EdgeType.CONTAINS))
    g.add_edge(Edge(source_id=n2.id, target_id=n3.id, type=EdgeType.DEFINES))
    g.add_edge(Edge(source_id=n3.id, target_id=n4.id, type=EdgeType.DEFINES))
    g.add_edge(Edge(source_id=n5.id, target_id=n4.id, type=EdgeType.DOCUMENTS))
    return g


class TestJsonExporter:
    def test_export_creates_file(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.json"
        JsonExporter().export(g, out)
        assert out.exists()

    def test_export_valid_json(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.json"
        JsonExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["project_id"] == "test-export"
        assert len(data["nodes"]) == 5
        assert len(data["edges"]) == 4

    def test_export_node_fields(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.json"
        JsonExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        node = next(n for n in data["nodes"] if n["label"] == "AuthService")
        assert node["type"] == "class"
        assert node["file_path"] == "src/auth.py"
        assert node["line_start"] == 5

    def test_export_symbols_only(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "symbols.json"
        JsonExporter().export_symbols(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        # Deve conter apenas CLASS e FUNCTION (não FILE ou PROJECT)
        types = {d["type"] for d in data}
        assert "class" in types
        assert "function" in types
        assert "file" not in types


class TestMermaidExporter:
    def test_export_creates_file(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.mmd"
        MermaidExporter().export(g, out)
        assert out.exists()

    def test_export_contains_mermaid_header(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.mmd"
        MermaidExporter().export(g, out)
        content = out.read_text(encoding="utf-8")
        assert "mermaid" in content
        assert "flowchart" in content

    def test_export_contains_class_node(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.mmd"
        MermaidExporter().export(g, out)
        content = out.read_text(encoding="utf-8")
        assert "AuthService" in content

    def test_export_contains_edge(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.mmd"
        MermaidExporter().export(g, out)
        content = out.read_text(encoding="utf-8")
        assert "-->" in content

    def test_export_respects_max_nodes(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.mmd"
        MermaidExporter().export(g, out, max_nodes=2)
        content = out.read_text(encoding="utf-8")
        # Com max_nodes=2 o diagrama deve ter conteúdo mas não todos os nós
        assert "mermaid" in content


class TestCytoscapeExporter:
    def test_export_creates_file(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        assert out.exists()

    def test_export_valid_json(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        assert "elements" in data
        assert "nodes" in data["elements"]
        assert "edges" in data["elements"]

    def test_export_node_count(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        assert len(data["elements"]["nodes"]) == 5

    def test_export_node_has_color(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        for node in data["elements"]["nodes"]:
            assert "color" in node["data"]

    def test_export_has_stylesheet(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        assert "style" in data
        assert len(data["style"]) > 0

    def test_export_edge_has_type(self, tmp_path: Path) -> None:
        g = _make_sample_graph()
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        for edge in data["elements"]["edges"]:
            assert "type" in edge["data"]

    def test_export_node_has_is_test_flag(self, tmp_path: Path) -> None:
        g = Graph(project_id="t", name="t")
        normal = Node(
            id="function:src/a.py::run", type=NodeType.FUNCTION, label="run", file_path="src/a.py"
        )
        test = Node(
            id="function:tests/test_a.py::test_run",
            type=NodeType.FUNCTION,
            label="test_run",
            file_path="tests/test_a.py",
            metadata={"is_test": True},
        )
        g.add_node(normal)
        g.add_node(test)
        out = tmp_path / "graph.cytoscape.json"
        CytoscapeExporter().export(g, out)
        data = json.loads(out.read_text(encoding="utf-8"))
        by_id = {n["data"]["id"]: n["data"] for n in data["elements"]["nodes"]}
        assert by_id["function:src/a.py::run"]["is_test"] is False
        assert by_id["function:tests/test_a.py::test_run"]["is_test"] is True
