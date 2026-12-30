"""Análise incremental: relê só o que mudou e chega ao mesmo grafo da análise completa."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.cli.main import app
from codeatlas.core.models import Graph
from codeatlas.graph.builder import GraphBuilder
from codeatlas.graph.incremental import CACHE_FILE, AnalysisCache
from codeatlas.mcp.server import _load_state
from codeatlas.mcp.tools import call_tool
from codeatlas.scanner.file_scanner import FileScanner

FILES = {
    "pkg/__init__.py": "from pkg.core import Service\n",
    "pkg/core.py": (
        "from pkg.util import clean\n"
        "class Base:\n    def close(self): ...\n"
        "class Service(Base):\n"
        "    def __init__(self):\n        helper = Engine()\n        self.engine = helper\n"
        "    def run(self, text: str) -> str:\n        return clean(text)\n"
        "class Engine:\n    def ignite(self): ...\n"
    ),
    "pkg/util.py": "def clean(text: str) -> str:\n    return text.strip()\ndef other(): ...\n",
    "pkg/use.py": (
        "from pkg import Service\n"
        "def main(anything):\n"
        "    svc = Service()\n    svc.run('a')\n    svc.engine.ignite()\n    svc.close()\n"
        "    anything.rare_name()\n"
    ),
    "tests/test_use.py": "from pkg.use import main\ndef test_main():\n    main(None)\n",
    "docs/nota.md": "---\ntags: [a, b]\n---\n# Nota\n\nVeja [[Service]].\n",
    "Conta.java": (
        "package a;\npublic class Conta {\n    private Banco banco;\n"
        "    public int saldo() { return banco.total(); }\n}\n"
    ),
    "Banco.java": "package a;\npublic class Banco {\n    public int total() { return 1; }\n}\n",
}


def _write(root: Path, files: dict[str, str | None]) -> None:
    for name, source in files.items():
        path = root / name
        if source is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


def _shape(graph: Graph) -> tuple[list, list]:
    drop = {"created_at", "updated_at"}
    nodes = [n.model_dump(mode="json", exclude=drop) for n in graph.nodes.values()]
    edges = [e.model_dump(mode="json", exclude={"created_at"}) for e in graph.edges]
    return nodes, sorted(edges, key=lambda e: e["id"])


def _full(root: Path) -> Graph:
    return GraphBuilder("p", "p", root).build(FileScanner(root).scan())


def _incremental(root: Path) -> tuple[Graph, AnalysisCache]:
    """Uma execução nova: abre o cache do disco, analisa e grava."""
    cache = AnalysisCache.load(root / ".codeatlas")
    graph = GraphBuilder("p", "p", root).build(FileScanner(root).scan(), cache)
    cache.save()
    return graph, cache


EDITS: list[tuple[str, dict[str, str | None]]] = [
    ("nada", {}),
    ("corpo", {"pkg/util.py": FILES["pkg/util.py"].replace("text.strip()", "other() or text")}),
    ("linhas deslocadas", {"pkg/core.py": "# topo\n\n" + FILES["pkg/core.py"]}),
    ("funcao renomeada", {"pkg/util.py": "def clear(text): ...\n"}),
    ("tipo do atributo", {"pkg/core.py": FILES["pkg/core.py"].replace("= Engine()", "= Base()")}),
    ("heranca", {"pkg/core.py": FILES["pkg/core.py"].replace("Service(Base)", "Service")}),
    ("nome passa a ser unico", {"pkg/new.py": "class N:\n    def rare_name(self): ...\n"}),
    ("nome deixa de ser unico", {"pkg/new2.py": "class M:\n    def rare_name(self): ...\n"}),
    ("reexport", {"pkg/__init__.py": "from pkg.new import N as Service\n"}),
    ("arquivo apagado", {"pkg/new.py": None}),
    ("erro de sintaxe", {"pkg/use.py": "def main(:\n"}),
    ("volta ao original", dict(FILES)),
    (
        "retorno importado no corpo",
        {
            "pkg/make.py": "def make() -> 'Engine':\n    from pkg.core import Engine\n    return Engine()\n",
            "pkg/use.py": "from pkg.make import make\ndef main(a):\n    make().ignite()\n",
        },
    ),
    (
        "so o usuario muda",
        {"pkg/use.py": "from pkg.make import make\ndef go():\n    make().ignite()\n"},
    ),
    ("java", {"Banco.java": FILES["Banco.java"].replace("total", "soma")}),
    ("nota", {"docs/nota.md": "# Nota\n\nVeja [[Engine]].\n"}),
]


def test_every_kind_of_edit_matches_the_full_analysis(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _incremental(tmp_path)
    for name, files in EDITS:
        _write(tmp_path, files)
        graph, _ = _incremental(tmp_path)
        assert _shape(graph) == _shape(_full(tmp_path)), name


def test_only_the_changed_file_is_read_again(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _, first = _incremental(tmp_path)
    assert first.parsed == set(FILES)
    _, same = _incremental(tmp_path)
    assert same.parsed == same.resolved == set()
    _write(tmp_path, {"pkg/util.py": FILES["pkg/util.py"].replace("strip", "upper")})
    _, body = _incremental(tmp_path)
    assert body.parsed == body.resolved == {"pkg/util.py"}


def test_interface_change_resolves_the_calls_of_the_other_files_again(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _incremental(tmp_path)
    _write(tmp_path, {"pkg/util.py": "def clear(): ...\n"})
    _, cache = _incremental(tmp_path)
    assert cache.parsed == {"pkg/util.py"}
    assert cache.resolved == {n for n in FILES if n.endswith(".py")}


def test_touching_a_file_without_changing_it_reads_nothing(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _incremental(tmp_path)
    os.utime(tmp_path / "pkg/util.py", (1, 1))
    _, cache = _incremental(tmp_path)
    assert cache.parsed == set()


@pytest.mark.parametrize("damage", ["{quebrado", "[]", '{"version": "outra", "files": {}}'])
def test_unusable_cache_means_a_full_analysis(tmp_path: Path, damage: str) -> None:
    _write(tmp_path, FILES)
    _incremental(tmp_path)
    (tmp_path / ".codeatlas" / CACHE_FILE).write_text(damage, encoding="utf-8")
    graph, cache = _incremental(tmp_path)
    assert cache.parsed == set(FILES)
    assert _shape(graph) == _shape(_full(tmp_path))


def test_damaged_entry_is_analysed_again(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _incremental(tmp_path)
    path = tmp_path / ".codeatlas" / CACHE_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    data["files"]["pkg/util.py"]["result"] = {"symbols": 3}
    path.write_text(json.dumps(data), encoding="utf-8")
    graph, cache = _incremental(tmp_path)
    assert cache.parsed == {"pkg/util.py"}
    assert _shape(graph) == _shape(_full(tmp_path))


# ── CLI ──────────────────────────────────────────────────────────────────────

runner = CliRunner()


def _scan(root: Path, *options: str) -> str:
    result = runner.invoke(app, ["scan", str(root), *options])
    assert result.exit_code == 0, result.output
    return result.output


def test_scan_without_changes_leaves_the_outputs_alone(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _scan(tmp_path)
    _scan(tmp_path)  # o primeiro cria o CLAUDE.md do projeto, que passa a ser analisado
    graph = tmp_path / ".codeatlas" / "graph.json"
    os.utime(graph, (1, 1))
    assert "Nada mudou" in _scan(tmp_path)
    assert graph.stat().st_mtime == 1
    assert "Nada mudou" not in _scan(tmp_path, "--full")
    assert graph.stat().st_mtime > 1


def test_scan_rebuilds_when_an_output_is_missing_or_a_file_changed(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _scan(tmp_path)
    (tmp_path / ".codeatlas" / "clusters.json").unlink()
    assert "Nada mudou" not in _scan(tmp_path)
    assert (tmp_path / ".codeatlas" / "clusters.json").exists()
    _write(tmp_path, {"pkg/added.py": "def brand_new(): ...\n"})
    assert "Nada mudou" not in _scan(tmp_path)
    assert "brand_new" in (tmp_path / ".codeatlas" / "graph.json").read_text(encoding="utf-8")


# ── MCP ──────────────────────────────────────────────────────────────────────


def test_mcp_follows_edits_without_restart(tmp_path: Path) -> None:
    _write(tmp_path, FILES)
    _scan(tmp_path)
    state = _load_state(tmp_path / ".codeatlas")
    state.refresh_interval = 0
    note = call_tool(state, "atlas_memory_store", {"content": "Decisao", "title": "Guardar"})
    _write(
        tmp_path, {"pkg/added.py": "from pkg.util import clean\ndef brand_new():\n    clean('')\n"}
    )
    found = call_tool(state, "atlas_search", {"query": "brand new"})["results"]
    assert found[0]["label"] == "brand_new"
    clean = "function:pkg/util.py::pkg.util.clean"
    callers = call_tool(state, "atlas_find_callers", {"node_id": clean})["callers"]
    assert "brand_new" in [c["label"] for c in callers]
    pack = call_tool(state, "atlas_context_pack", {"node_id": clean})
    assert "brand_new" in pack["prompt_text"]
    assert state.graph.get_node(note["node_id"])
    # O scan seguinte ainda precisa atualizar as saídas que o MCP não gera.
    assert "Nada mudou" not in _scan(tmp_path)


def test_mcp_keeps_working_when_the_refresh_fails(tmp_path: Path, monkeypatch) -> None:
    _write(tmp_path, FILES)
    _scan(tmp_path)
    state = _load_state(tmp_path / ".codeatlas")
    state.refresh_interval = 0

    def broken(self: FileScanner) -> None:
        raise OSError("disco")

    monkeypatch.setattr(FileScanner, "scan", broken)
    assert call_tool(state, "atlas_status", {})["nodes"] > 0


def test_mcp_without_a_cache_does_not_replace_the_loaded_graph(tmp_path: Path) -> None:
    """Atlas gerado por versão antiga ou copiado sem o fonte: usa o que há em disco."""
    _write(tmp_path, FILES)
    _scan(tmp_path)
    (tmp_path / ".codeatlas" / CACHE_FILE).unlink()
    state = _load_state(tmp_path / ".codeatlas")
    state.refresh_interval = 0
    before = state.graph
    call_tool(state, "atlas_status", {})
    assert state.graph is before
