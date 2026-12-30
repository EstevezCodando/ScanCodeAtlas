"""Busca textual: memória gravada precisa voltar e nomes compostos precisam ser achados."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codeatlas.core.models import Graph
from codeatlas.graph.queries import GraphQueries
from codeatlas.mcp.server import _load_state
from codeatlas.mcp.tools import AtlasState, call_tool
from codeatlas.memory.semantic_search import SemanticSearch


def _write_graph(atlas: Path, labels: list[str]) -> None:
    nodes = [
        {"id": f"function:src/a.py::{name}", "type": "function", "label": name} for name in labels
    ]
    (atlas / "graph.json").write_text(json.dumps({"nodes": nodes, "edges": []}), encoding="utf-8")


def _state(atlas: Path) -> AtlasState:
    graph = Graph(project_id="p", name="p")
    return AtlasState(atlas_dir=atlas, graph=graph, queries=GraphQueries(graph))


def _store(state: AtlasState, content: str, title: str = "Fila de eventos") -> str:
    saved = call_tool(
        state, "atlas_memory_store", {"type": "decision", "title": title, "content": content}
    )
    return saved["node_id"]


def test_stored_decision_is_found_in_the_same_session(tmp_path: Path) -> None:
    _write_graph(tmp_path, ["enviar"])
    state = _state(tmp_path)
    call_tool(state, "atlas_search", {"query": "enviar"})  # aquece o cache antes de gravar
    node_id = _store(state, "Usamos rabbitmq porque o consumo precisa de confirmacao.")
    results = call_tool(state, "atlas_search", {"query": "rabbitmq"})["results"]
    assert [r["node_id"] for r in results] == [node_id]
    assert "rabbitmq" in results[0]["snippet"]


def test_stored_decision_is_found_in_a_new_session(tmp_path: Path) -> None:
    _write_graph(tmp_path, ["enviar"])
    node_id = _store(_state(tmp_path), "Usamos rabbitmq.")
    results = call_tool(_load_state(tmp_path), "atlas_search", {"query": "rabbitmq"})["results"]
    assert [r["node_id"] for r in results] == [node_id]


def test_long_decision_is_searchable_past_the_docstring_cut(tmp_path: Path) -> None:
    _write_graph(tmp_path, ["enviar"])
    state = _state(tmp_path)
    node_id = _store(state, "contexto " * 100 + "conclusao kafka")
    results = call_tool(state, "atlas_search", {"query": "kafka"})["results"]
    assert [r["node_id"] for r in results] == [node_id]
    assert len(results[0]["snippet"]) <= 240


def test_corrupt_note_line_does_not_hide_the_valid_ones(tmp_path: Path) -> None:
    _write_graph(tmp_path, ["enviar"])
    (tmp_path / "notes.jsonl").write_text(
        '{quebrado\n[]\n{"id": "note:1", "type": "note", "title": "ok", "content": "rabbitmq"}\n',
        encoding="utf-8",
    )
    assert [r.node_id for r in SemanticSearch(tmp_path).search("rabbitmq")] == ["note:1"]


def test_search_sees_a_new_scan_without_restart(tmp_path: Path) -> None:
    _write_graph(tmp_path, ["antiga"])
    search = SemanticSearch(tmp_path)
    assert search.search("antiga")
    _write_graph(tmp_path, ["substituta_nova"])
    assert search.search("antiga") == []
    assert search.search("substituta")


@pytest.mark.parametrize(
    ("query", "label"),
    [
        ("token index", "TokenIndex"),
        ("http server", "HTTPServer"),
        ("impact analysis", "impact_analysis"),
        ("impact_analysis", "impact_analysis"),
        ("orçamento", "calcular_orcamento"),
        ("orcamento", "calcularOrçamento"),
    ],
)
def test_natural_words_find_compound_names(tmp_path: Path, query: str, label: str) -> None:
    _write_graph(tmp_path, ["outra_coisa", label])
    assert [r.label for r in SemanticSearch(tmp_path).search(query)] == [label]


def test_exact_name_ranks_above_names_that_share_its_words(tmp_path: Path) -> None:
    _write_graph(tmp_path, ["notes_load_helper", "load_notes", "notes_load"])
    assert SemanticSearch(tmp_path).search("load_notes")[0].label == "load_notes"
