"""Tamanho das respostas MCP: nenhuma ferramenta pode inundar o contexto do agente."""

from __future__ import annotations

import json

import pytest

from codeatlas.analyzers.token_index import estimate_tokens
from codeatlas.mcp.server import _handle_request, _load_state
from codeatlas.mcp.tools import DEFAULT_MAX_TOKENS, TOOLS, call_tool, get_tools_list

N = 600


def _tokens(data: object) -> int:
    return estimate_tokens(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


@pytest.fixture(scope="module")
def big_state(tmp_path_factory: pytest.TempPathFactory):
    """Atlas de um projeto grande, com um nó central que todos chamam."""
    atlas = tmp_path_factory.mktemp("proj") / ".codeatlas"
    atlas.mkdir()
    ids = [f"function:src/m{i % 9}.py::pacote.m{i % 9}.funcao_{i}" for i in range(N)]
    nodes = [
        {
            "id": node_id,
            "type": "function",
            "label": node_id.rsplit(".", 1)[-1],
            "file_path": f"src/m{i % 9}.py",
            "line_start": i + 1,
            "line_end": i + 200,
            "signature": "def f(a, b)",
            "docstring": "Texto de apoio. " * 20,
            "metadata": {},
        }
        for i, node_id in enumerate(ids)
    ]
    edges = [{"source": i, "target": ids[0], "type": "calls"} for i in ids[1:]]
    files = {
        "graph.json": {"nodes": nodes, "edges": edges},
        "clusters.json": {
            "total": 2,
            "clusters": [
                {"id": f"c{k}", "label": f"m{k}", "count": N, "x": 1.0, "y": 2.0, "size": 9}
                | {"color": "#fff", "dominant_type": "function", "nodes": ids[:100], "members": ids}
                for k in range(2)
            ],
        },
        "token_index.json": {"reduction_pct": 70, "nodes": [{"node_id": i} for i in ids]},
        "context.json": {"modules": ids},
    }
    for name, data in files.items():
        (atlas / name).write_text(json.dumps(data), encoding="utf-8")
    wiki = "# Doc\n\nIntro.\n\n## Visão Geral\n\nResumo do sistema.\n\n## Classes\n\n### Alfa\n\n"
    wiki += "Detalhe alfa.\n\n### Beta\n\n" + "Detalhe beta. " * 4000 + "\n\n## Fim\n\nTchau.\n"
    (atlas / "ARCHITECTURE.md").write_text(wiki, encoding="utf-8")
    return _load_state(atlas), ids


def test_every_tool_fits_the_default_limit(big_state) -> None:
    state, ids = big_state
    params = {"node_id": ids[0], "file_path": "src/m0.py", "query": "texto de apoio", "limit": 500}
    params |= {"depth": 4, "n_results": 50, "include_nodes": True, "include_context": True}
    params["role"] = "estrutura"
    for name in TOOLS:
        if name.startswith("atlas_memory_") or name.startswith("docs_"):
            continue
        result = call_tool(state, name, dict(params))
        assert result.get("ok") is not False, (name, result)
        assert _tokens(result) <= DEFAULT_MAX_TOKENS, name


def test_cut_is_reported_and_can_be_raised(big_state) -> None:
    state, ids = big_state
    result = call_tool(state, "atlas_find_callers", {"node_id": ids[0]})
    cut = result["response_limit"]["cut"]["callers"]
    assert result["total"] == cut["total"] == N - 1
    assert cut["returned"] == len(result["callers"]) < N - 1
    wider = call_tool(state, "atlas_find_callers", {"node_id": ids[0], "max_tokens": 8000})
    assert len(wider["callers"]) > len(result["callers"])
    assert _tokens(wider) <= 8000


def test_small_answers_are_untouched(big_state) -> None:
    state, ids = big_state
    result = call_tool(state, "atlas_find_callees", {"node_id": ids[1]})
    assert result["total"] == 1
    assert "response_limit" not in result


@pytest.mark.parametrize("value", ["muito", None, -5, 0])
def test_invalid_max_tokens_falls_back_to_the_default(big_state, value) -> None:
    state, ids = big_state
    result = call_tool(state, "atlas_find_callers", {"node_id": ids[0], "max_tokens": value})
    assert result["callers"]
    assert _tokens(result) <= DEFAULT_MAX_TOKENS


def test_limiting_does_not_change_the_loaded_state(big_state) -> None:
    state, ids = big_state
    before = state.graph.nodes[ids[0]].model_dump()
    call_tool(state, "atlas_get_node", {"node_id": ids[0], "max_tokens": 200})
    assert state.graph.nodes[ids[0]].model_dump() == before


def test_clusters_omit_members_and_drawing_data_by_default(big_state) -> None:
    state, _ = big_state
    clusters = call_tool(state, "atlas_get_clusters", {})["clusters"]
    assert clusters[0] == {"id": "c0", "label": "m0", "count": N, "dominant_type": "function"}
    one = call_tool(state, "atlas_get_clusters", {"include_nodes": True, "cluster_id": "c1"})
    assert [c["id"] for c in one["clusters"]] == ["c1"]
    assert len(one["clusters"][0]["nodes"]) == 20
    assert "members" not in one["clusters"][0]


def test_wiki_returns_an_index_and_sections_on_demand(big_state) -> None:
    state, _ = big_state
    index = call_tool(state, "atlas_get_wiki", {})
    assert [s["title"] for s in index["sections"]] == ["Visão Geral", "Classes", "Fim"]
    assert "Resumo do sistema." in index["overview"]
    assert "Detalhe" not in json.dumps(index, ensure_ascii=False)
    assert _tokens(index) < 300
    alfa = call_tool(state, "atlas_get_wiki", {"section": "alfa"})
    assert "Detalhe alfa." in alfa["content"]
    assert "beta" not in alfa["content"]
    missing = call_tool(state, "atlas_get_wiki", {"section": "nada"})
    assert missing["ok"] is False
    assert "Classes" in missing["error"]


def test_quality_total_counts_everything_and_critical_comes_first(big_state) -> None:
    state, _ = big_state
    result = call_tool(state, "atlas_quality_issues", {"limit": 3})
    assert result["returned"] == len(result["issues"]) == 3
    assert result["total"] == result["critical"] + result["warning"] + result["info"] > 3
    rank = {"critical": 0, "warning": 1, "info": 2}
    order = [rank[i["severity"]] for i in call_tool(state, "atlas_quality_issues", {})["issues"]]
    assert order == sorted(order)


def test_token_savings_lists_only_the_largest_nodes(big_state) -> None:
    state, _ = big_state
    assert len(call_tool(state, "atlas_token_savings", {})["nodes"]) == 10
    assert len(call_tool(state, "atlas_token_savings", {"limit": 2})["nodes"]) == 2


def test_server_sends_compact_json(big_state) -> None:
    state, _ = big_state
    request = {"id": 1, "method": "tools/call", "params": {"name": "atlas_status"}}
    text = _handle_request(request, state)["result"]["content"][0]["text"]
    assert text == json.dumps(json.loads(text), ensure_ascii=False, separators=(",", ":"))


def test_tool_list_stays_cheap() -> None:
    """A lista é carregada em toda sessão: aumentar o teto precisa ser decisão consciente."""
    assert _tokens({"tools": get_tools_list()}) <= 3000
