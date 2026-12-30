"""Defeitos que a revisão por agentes encontrou no próprio Code Atlas."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from codeatlas.cli.main import app
from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.exporters.claude_exporter import ClaudeContextExporter
from codeatlas.graph.queries import GraphQueries
from codeatlas.memory.notes import NoteStore, read_notes
from codeatlas.memory.semantic_search import SemanticSearch
from codeatlas.parsers.python_parser import PythonParser
from codeatlas.pipeline import SCAN_STAGES, Context, run
from codeatlas.scanner.file_scanner import IgnoreRules
from codeatlas.tdd import Cycle, TddError
from codeatlas.visual import api


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _cli(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, list(args))
    return result.exit_code, result.output


# ── TDD e memória ────────────────────────────────────────────────────────────


def test_finish_refuses_a_test_changed_after_the_last_proof(tmp_path: Path) -> None:
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    test = "from shop import tax\n\n\ndef test_tax():\n    assert tax(1) == {}\n"
    _write(tmp_path, {"shop.py": "def tax(p):\n    return p\n", "test_shop.py": test.format(2)})
    _write(tmp_path, {"conftest.py": ""})

    def cycle() -> Cycle:
        return Cycle(Context(tmp_path / ".codeatlas"))

    cycle().start("imposto", ["tax"])
    assert cycle().check(command)["ok"]
    _write(tmp_path, {"shop.py": "def tax(p):\n    return p * 2\n"})
    assert cycle().check()["ok"]
    _write(tmp_path, {"shop.py": "def tax(p):\n    return p * 3\n", "test_shop.py": test.format(3)})
    answer = cycle().finish(command)
    assert not answer["ok"] and "accept-test-change" in answer["message"]
    assert cycle().check(accept_test_change="a taxa passou a ser 3")["ok"]
    assert cycle().finish(command)["ok"]
    with pytest.raises(TddError):
        cycle().finish(command)


def test_replaces_is_honoured_when_the_new_note_already_exists(tmp_path: Path) -> None:
    store = NoteStore(tmp_path, {})
    old, kept = store.add("Usar REST."), store.add("Usar gRPC.")
    assert store.add("Usar gRPC.", replaces=old.id).id == kept.id
    notes = read_notes(tmp_path)
    assert notes[old.id].retired and not notes[kept.id].retired
    assert store.add("Usar gRPC.", replaces=kept.id).id == kept.id
    assert not read_notes(tmp_path)[kept.id].retired


def test_search_fills_the_page_when_the_index_has_stale_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = [{"id": f"n{i}", "type": "function", "label": f"alpha_{i}"} for i in range(3)]
    search = SemanticSearch(tmp_path)
    monkeypatch.setattr(search, "_load_nodes", lambda: nodes)
    monkeypatch.setattr(search._embedder, "count", lambda: 9)
    stale = {f"velho{i}": 0.99 for i in range(5)}
    monkeypatch.setattr(search, "_vector_search", lambda *a, **k: stale)
    assert len(search.search("alpha", n_results=3)) == 3


# ── Grafo ────────────────────────────────────────────────────────────────────


def _graph(*pairs: str) -> Graph:
    graph = Graph(project_id="p", name="p")
    for name in sorted({name for pair in pairs for name in pair}):
        graph.add_node(Node(id=name, type=NodeType.FUNCTION, label=name))
    for source, target in pairs:
        graph.add_edge(Edge(source_id=source, target_id=target, type=EdgeType.CALLS))
    return graph


def test_callers_are_not_repeated() -> None:
    queries = GraphQueries(_graph("AT", "BT", "CA", "CB"))
    assert sorted(n.id for n in queries.find_callers("T", 2)) == ["A", "B", "C"]
    queries = GraphQueries(_graph("TA", "TB", "AC", "BC"))
    assert sorted(n.id for n in queries.find_callees("T", 2)) == ["A", "B", "C"]


def test_depth_counts_the_shortest_path() -> None:
    queries = GraphQueries(_graph("AT", "BA", "BT", "CB", "DC"))
    assert {n.id for n in queries.find_callers("T", 3)} == {"A", "B", "C", "D"}
    queries = GraphQueries(_graph("SA", "AB", "SB", "BC"))
    assert set(queries.subgraph_for("S", 2).nodes) == {"S", "A", "B", "C"}


def test_adding_edges_does_not_read_all_the_others() -> None:
    graph = _graph("AB")
    reads = 0

    class Counted(Edge):
        def __getattribute__(self, name: str) -> object:
            nonlocal reads
            reads += name == "id"
            return super().__getattribute__(name)

    for i in range(200):
        graph.add_node(Node(id=f"n{i}", type=NodeType.FUNCTION, label="n"))
        graph.add_edge(Counted(source_id="A", target_id=f"n{i}", type=EdgeType.CALLS))
    assert len(graph.edges) == 201
    assert reads < 5_000
    graph.add_edge(Edge(source_id="A", target_id="n5", type=EdgeType.CALLS))
    assert len(graph.edges) == 201
    graph.edges = graph.edges[:1]  # trocada por fora: a aresta removida pode voltar
    graph.add_edge(Edge(source_id="A", target_id="n5", type=EdgeType.CALLS))
    assert len(graph.edges) == 2


def _structure(root: Path) -> Graph:
    ctx = Context(root / ".codeatlas")
    run(ctx, ("structure",))
    return ctx.graph


def test_wikilink_goes_to_the_note_not_to_a_variable(tmp_path: Path) -> None:
    files = {"a.py": "config = 1\nimport json\n", "z/config.md": "# config\n\nNota.\n"}
    graph = _structure(_write(tmp_path, files | {"n.md": "# n\n\n[[config]] e [[json]]\n"}))
    targets = [e.target_id for e in graph.edges if e.type == EdgeType.LINKS_TO]
    assert [graph.nodes[t].type for t in targets] == [NodeType.NOTE]


def test_java_field_goes_to_the_imported_class(tmp_path: Path) -> None:
    service = "package {0};\npublic class UserService {{\n  public void save() {{\n  }}\n}}\n"
    user = (
        "package web;\nimport b.UserService;\npublic class Api {\n"
        "  private UserService users;\n  public void run() {\n    users.save();\n  }\n}\n"
    )
    files = {"a/UserService.java": service.format("a"), "b/UserService.java": service.format("b")}
    graph = _structure(_write(tmp_path, files | {"web/Api.java": user}))
    kinds = (EdgeType.CALLS, EdgeType.DEPENDS_ON)
    found = {(e.type, graph.nodes[e.target_id].file_path) for e in graph.edges if e.type in kinds}
    assert found == {(kind, "b/UserService.java") for kind in kinds}


# ── Consultas ────────────────────────────────────────────────────────────────


def test_type_and_tags_are_filtered_before_the_limit(tmp_path: Path) -> None:
    graph = Graph(project_id="p", name="p")
    for i in range(30):
        graph.add_node(Node(id=f"f{i}", type=NodeType.FUNCTION, label=f"auth_{i:02}"))
    graph.add_node(Node(id="c", type=NodeType.CLASS, label="zz_auth", tags=["x"]))
    with SQLiteBackend(tmp_path / "a.db") as backend:
        backend.replace_graph(graph)
        found = backend.search_nodes("p", "auth", limit=5, node_type=NodeType.CLASS)
        assert [n.id for n in found] == ["c"]
        assert [n.id for n in backend.list_nodes("p", tags=["x"], limit=5)] == ["c"]


def test_query_and_context_commands(tmp_path: Path) -> None:
    functions = "".join(f"def auth_{i:02}():\n    return {i}\n\n\n" for i in range(25))
    more = "class ZzAuth:\n    def go(self):\n        return auth_00()\n"
    test = "from a import auth_00\n\n\ndef test_a():\n    assert auth_00() == 0\n"
    run(
        Context(_write(tmp_path, {"a.py": functions + more, "test_a.py": test}) / ".codeatlas"),
        SCAN_STAGES,
    )
    code, output = _cli("query", "auth", "--type", "class", "--path", str(tmp_path), "--json")
    assert code == 0 and [n["label"] for n in json.loads(output)] == ["ZzAuth"]
    node = "function:a.py::a.auth_00"
    data = json.loads(_cli("context", node, "--path", str(tmp_path), "--json")[1])
    assert all(caller.startswith(("method:", "function:", "test:")) for caller in data["callers"])
    assert "method:a.py::a.ZzAuth.go" in data["callers"]
    assert {"type": "defines", "node": "file:a.py::a.py"} in data["relations"] or any(
        r["type"] != "calls" for r in data["relations"]
    )


def test_vscode_configuration_and_unknown_client(tmp_path: Path) -> None:
    code, output = _cli("mcp", "config", str(tmp_path), "--client", "vscode")
    assert code == 0 and '"servers"' in output and "mcp.json" in output
    assert _cli("mcp", "config", str(tmp_path), "--client", "outro")[0] != 0


def test_route_tags_reach_the_endpoint() -> None:
    source = '@router.get("/x", response_model=int, tags=["Auth", nome])\ndef x():\n    return 1\n'
    symbols = PythonParser().parse("a.py", source).symbols
    [endpoint] = [s for s in symbols if s.kind == "endpoint"]
    assert endpoint.metadata["tags"] == ["Auth"]


# ── Arquivos do projeto ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("patterns", "path", "ignored"),
    [
        ("/gerado", "gerado", True),
        ("/gerado", "gerado/a.py", True),
        ("/gerado", "src/gerado", False),
        ("*.log\n!keep.log", "logs/keep.log", False),
        ("*.log\n!keep.log", "logs/a.log", True),
        ("docs/*.md", "docs/a.md", True),
        ("docs/*.md", "docs/b/a.md", False),
        ("a/**/z.py", "a/b/c/z.py", True),
        ("a/**/z.py", "a/z.py", True),
        ("tmp/", "src/tmp/a.py", True),
        ("\\!estranho.py", "!estranho.py", True),
        ("x[0-9].py", "src/x7.py", True),
    ],
)
def test_gitignore_rules(tmp_path: Path, patterns: str, path: str, ignored: bool) -> None:
    rules = IgnoreRules()
    rules.load_file(_write(tmp_path, {".gitignore": patterns + "\n"}) / ".gitignore")
    assert rules.should_ignore(path) is ignored


def test_invalid_mcp_json_does_not_hold_the_digest(tmp_path: Path) -> None:
    root = _write(tmp_path, {"a.py": "def f():\n    return 1\n"})
    ctx = Context(root / ".codeatlas")
    run(ctx, SCAN_STAGES)
    (root / ".mcp.json").write_text("{ruim", encoding="utf-8")
    digest = root / ".codeatlas" / "CLAUDE.md"
    digest.unlink()
    with pytest.raises(ValueError, match="mcp.json"):
        ClaudeContextExporter(ctx.atlas_dir, root).export()
    assert digest.exists()
    assert (root / ".mcp.json").read_text(encoding="utf-8") == "{ruim"


# ── Visualizador ─────────────────────────────────────────────────────────────


@pytest.fixture
def atlas(tmp_path: Path) -> Path:
    root = _write(tmp_path, {"a.py": "def f():\n    return 1\n"})
    run(Context(root / ".codeatlas"), SCAN_STAGES)
    return root / ".codeatlas"


def test_another_site_cannot_trigger_actions(atlas: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(api.create_app(atlas, download_assets=False))
    opened: list[object] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: opened.append(a))
    for headers in (
        {"origin": "https://mau.example"},
        {"sec-fetch-site": "cross-site"},
        {"origin": "null"},
    ):
        assert client.post("/api/rescan", headers=headers).status_code == 403
        assert client.get("/api/open-file?path=a.py", headers=headers).status_code == 403
    assert opened == []
    assert client.get("/api/stats", headers={"sec-fetch-site": "cross-site"}).status_code == 200
    same = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
    assert client.post("/api/rescan", headers=same).status_code == 200


def test_rescan_swaps_the_data_in_the_event_loop(
    atlas: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rotas e troca na mesma thread: nenhuma rota vê os dados pela metade."""
    threads: list[int] = []

    class Watched(dict):
        def clear(self) -> None:
            threads.append(threading.get_ident())
            super().clear()

    load = api._load_graph_data
    monkeypatch.setattr(api, "_load_graph_data", lambda d: tuple(Watched(x) for x in load(d)))
    with TestClient(api.create_app(atlas, download_assets=False)) as watched:
        loop: list[int] = []

        @watched.app.get("/thread")  # type: ignore[attr-defined]
        async def thread() -> int:
            loop.append(threading.get_ident())
            return 1

        watched.get("/thread")
        assert watched.post("/api/rescan").status_code == 200
    assert threads and set(threads) == set(loop)
