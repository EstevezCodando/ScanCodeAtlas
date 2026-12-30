"""Exercise the installed pipeline through CLI, MCP and HTTP interfaces."""

import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from codeatlas.cli.main import app
from codeatlas.mcp.server import _load_state
from codeatlas.mcp.tools import call_tool
from codeatlas.visual.api import create_app

runner = CliRunner()


@pytest.fixture
def analyzed_project(tmp_path):
    (tmp_path / "service.py").write_text(
        'def normalize(value: str) -> str:\n    """Normalize a user name."""\n'
        "    return value.strip()\n\n"
        'def login(user: str) -> str:\n    """Validate a login name."""\n'
        "    return normalize(user)\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["analyze", str(tmp_path), "--no-serve", "--no-open"])
    assert result.exit_code == 0, result.output
    return tmp_path


def test_cli_scan_query_and_removed_symbols(analyzed_project):
    root = analyzed_project
    result = runner.invoke(app, ["query", "login", "--path", str(root), "--json"])
    nodes = json.loads(result.output)
    assert any(n["label"] == "login" for n in nodes)
    node_id = next(n["id"] for n in nodes if n["label"] == "login")
    context = runner.invoke(app, ["context", node_id, "--path", str(root), "--json"])
    assert json.loads(context.output)["node"]["label"] == "login"
    (root / "service.py").write_text("def replacement():\n    return 42\n", encoding="utf-8")
    result = runner.invoke(app, ["scan", str(root)])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["query", "login", "--path", str(root), "--json"])
    assert json.loads(result.output) == []
    result = runner.invoke(app, ["report", str(root), "--no-open"])
    assert result.exit_code == 0, result.output
    assert (root / ".codeatlas/report.html").exists()


def test_mcp_search_context_impact_and_memory_persistence(analyzed_project):
    atlas = analyzed_project / ".codeatlas"
    state = _load_state(atlas)
    status = call_tool(state, "atlas_status", {})
    assert status["nodes"] > 0
    listed = call_tool(state, "atlas_list_nodes", {"node_type": "function"})
    login = next(n["id"] for n in listed["nodes"] if n["label"] == "login")
    normalize = next(n["id"] for n in listed["nodes"] if n["label"] == "normalize")
    assert call_tool(state, "atlas_get_node", {"node_id": login})["node"]["label"] == "login"
    assert call_tool(state, "atlas_get_file", {"file_path": "service.py"})["total"] >= 2
    search = call_tool(state, "atlas_search", {"query": "normalize", "node_types": ["function"]})
    assert search["results"][0]["node_id"] == normalize
    callers = call_tool(state, "atlas_find_callers", {"node_id": normalize})
    assert login in [n["id"] for n in callers["callers"]]
    callees = call_tool(state, "atlas_find_callees", {"node_id": login})
    assert normalize in [n["id"] for n in callees["callees"]]
    context = call_tool(state, "atlas_get_context", {"node_id": login})
    assert context["change_guidance"]["safe_to_modify"] is None
    assert "normalize" in context["prompt_text"]
    impact = call_tool(state, "atlas_impact_analysis", {"node_id": normalize})
    assert impact["total_affected"] >= 1
    graph = call_tool(state, "atlas_get_subgraph", {"node_id": login})
    assert graph["n_nodes"] >= 2
    for name in (
        "atlas_get_clusters",
        "atlas_get_wiki",
        "atlas_token_savings",
        "atlas_readiness",
        "atlas_quality_issues",
    ):
        result = call_tool(state, name, {})
        assert result.get("ok") is not False, result
    pack = call_tool(state, "atlas_context_pack", {"node_id": login, "budget": 200})
    assert pack["tokens_used"] <= 200
    assert call_tool(state, "atlas_find_dependents", {"node_id": login})["node_id"] == login
    assert call_tool(state, "atlas_find_similar", {"node_id": login})["node_id"] == login
    saved = call_tool(
        state,
        "atlas_memory_store",
        {"title": "Offline decision", "content": "Keep local storage.", "type": "decision"},
    )
    assert saved["stored"]
    reloaded = _load_state(atlas)
    assert reloaded.graph.get_node(saved["node_id"]).docstring == "Keep local storage."
    assert call_tool(state, "does_not_exist", {})["ok"] is False
    assert call_tool(state, "atlas_get_context", {"node_id": "missing"})["ok"] is False


def test_http_graph_report_and_rescan(analyzed_project):
    atlas = analyzed_project / ".codeatlas"
    with TestClient(create_app(atlas, download_assets=False)) as client:
        for route in (
            "/",
            "/api/graph",
            "/api/graph?level=full",
            "/api/graph?level=clusters",
            "/api/stats",
            "/api/clusters",
            "/api/positions",
            "/api/nodes",
            "/api/search?q=login",
            "/api/docs",
            "/api/docs/raw",
            "/api/report",
        ):
            response = client.get(route)
            assert response.status_code == 200, (route, response.text)
        assert analyzed_project.name in client.get("/api/report").text
        assert client.get("/api/node/missing").status_code == 404
        assert client.get("/api/open-file", params={"path": "../outside.py"}).status_code == 403
        (analyzed_project / "added.py").write_text(
            "def newly_added():\n    return 1\n", encoding="utf-8"
        )
        assert client.post("/api/rescan").status_code == 200
        assert "newly_added" in client.get("/api/graph?level=full").text
