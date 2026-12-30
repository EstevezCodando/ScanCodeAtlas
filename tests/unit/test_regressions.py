"""Regression checks for the self-audit fixes."""

import json
import sqlite3

import pytest

from codeatlas.analyzers.code_quality import CodeQualityAnalyzer
from codeatlas.analyzers.token_index import _fit_to_budget, build_context_pack, estimate_tokens
from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.exporters.claude_exporter import ClaudeContextExporter
from codeatlas.memory.context_builder import ContextBuilder


def test_rescan_removes_deleted_symbols_and_preserves_other_projects(tmp_path):
    graph = Graph(project_id="one", name="One")
    for name in ("old", "keep"):
        graph.add_node(Node(id=name, type=NodeType.FUNCTION, label=name))
    graph.add_edge(Edge(source_id="old", target_id="keep", type=EdgeType.CALLS))
    other = Graph(project_id="other", name="Other")
    other.add_node(Node(id="old", type=NodeType.NOTE, label="Preserve"))
    with SQLiteBackend(tmp_path / "atlas.db") as backend:
        backend.replace_graph(graph)
        backend.replace_graph(other)
        graph.remove_node("old")
        backend.replace_graph(graph)
        loaded = backend.load_graph("one")
        assert set(loaded.nodes) == {"keep"}
        assert loaded.edges == []
        assert backend.get_node("other", "old").label == "Preserve"


def test_failed_snapshot_write_rolls_back_existing_graph(tmp_path):
    graph = Graph(project_id="one", name="Before")
    graph.add_node(Node(id="old", type=NodeType.FUNCTION, label="Old"))
    with SQLiteBackend(tmp_path / "atlas.db") as backend:
        backend.replace_graph(graph)
        backend._db.execute("""CREATE TRIGGER reject_bad BEFORE INSERT ON nodes
            WHEN NEW.label = 'bad' BEGIN SELECT RAISE(ABORT, 'rejected'); END""")
        changed = Graph(project_id="one", name="After")
        changed.add_node(Node(id="new", type=NodeType.FUNCTION, label="bad"))
        with pytest.raises(sqlite3.IntegrityError):
            backend.replace_graph(changed)
        loaded = backend.load_graph("one")
        assert loaded.name == "Before"
        assert set(loaded.nodes) == {"old"}


@pytest.mark.parametrize("contents", ["{broken", "[]", '{"mcpServers": []}'])
def test_invalid_mcp_configuration_is_preserved(tmp_path, contents):
    atlas = tmp_path / ".codeatlas"
    atlas.mkdir()
    config = tmp_path / ".mcp.json"
    config.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError):
        ClaudeContextExporter(atlas, tmp_path).export()
    assert config.read_text(encoding="utf-8") == contents


def test_token_budget_counts_separators():
    text, used, truncated = _fit_to_budget([("a", "xxxx"), ("b", "yyyy")], 2)
    assert text == "xxxx"
    assert used == estimate_tokens(text) <= 2
    assert truncated


def test_negative_token_budget_is_rejected():
    with pytest.raises(ValueError):
        _fit_to_budget([("a", "text")], -1)


def test_context_does_not_claim_isolated_code_is_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(ContextBuilder, "_find_related_nodes", lambda *args: [])
    graph = Graph(project_id="test", name="Test")
    graph.add_node(Node(id="f", type=NodeType.FUNCTION, label="f"))
    package = ContextBuilder(graph, tmp_path).build("f")
    assert package.change_guidance.safe_to_modify is None
    assert "nao verificada" in package.to_prompt_text()
    pack = build_context_pack(graph, tmp_path, "f", budget=1)
    assert pack["sections"] == []
    assert "target" in pack["omitted_sections"]
    assert estimate_tokens(pack["prompt_text"]) <= 1


def test_documentation_issues_keep_full_file_paths():
    nodes = []
    for file_path in ("src/a/service.py", "src/b/service.py"):
        for label in ("first", "second"):
            nodes.append(
                {
                    "id": f"{file_path}:{label}",
                    "type": "function",
                    "label": label,
                    "file_path": file_path,
                    "docstring": None,
                    "metadata": {},
                }
            )
    issues = CodeQualityAnalyzer({"nodes": nodes, "edges": []})._rule_doc01_no_docstring()
    assert {issue.file_path for issue in issues} == {"src/a/service.py", "src/b/service.py"}


def test_api_and_packaged_html_work_without_network(tmp_path, monkeypatch):
    import urllib.request

    def forbid_download(*args, **kwargs):
        raise AssertionError("Network access during offline API test")

    monkeypatch.setattr(urllib.request, "urlopen", forbid_download)
    from fastapi.testclient import TestClient

    from codeatlas.visual.api import create_app

    (tmp_path / "graph.cytoscape.json").write_text(
        json.dumps({"elements": {"nodes": [], "edges": []}, "stats": {}}), encoding="utf-8"
    )
    with TestClient(create_app(tmp_path, download_assets=False)) as client:
        assert client.get("/").status_code == 200
        assert "Sigma" in client.get("/").text or "sigma" in client.get("/").text
        assert client.get("/api/graph").status_code == 200
        assert client.get("/static/not-a-vendor.js").status_code == 404


def test_report_escapes_project_text_without_mutating_issues():
    from codeatlas.analyzers.code_quality import Issue, ReportRenderer, Severity

    payload = '<img src=x onerror="alert(1)">'
    issue = Issue(
        rule_id="DOC01",
        category="Documentação",
        severity=Severity.INFO,
        title=payload,
        description=payload,
        suggestion=payload,
        file_path=payload,
        extra={"names": [payload]},
    )
    html = ReportRenderer([issue], payload).render()
    assert payload not in html
    assert "&lt;img" in html
    assert issue.title == payload
    assert "localhost:3004" not in html
