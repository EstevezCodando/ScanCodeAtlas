"""
Testes do TokenIndex — economia de tokens do mapa estrutural e context-pack.
"""

from __future__ import annotations

from codeatlas.analyzers.token_index import (
    CHARS_PER_TOKEN,
    NodeTokens,
    TokenIndex,
    _fit_to_budget,
    estimate_tokens,
)

# ── estimate_tokens ────────────────────────────────────────────────────────


def test_estimate_tokens_empty_is_zero():
    assert estimate_tokens("") == 0
    assert estimate_tokens(None) == 0


def test_estimate_tokens_is_monotonic_and_proportional():
    short = estimate_tokens("a" * 4)
    longer = estimate_tokens("a" * 400)
    assert short == 1
    assert longer == 100
    assert longer > short


def test_estimate_tokens_rounds_up():
    # 5 chars / 4 = 1.25 → ceil = 2
    assert estimate_tokens("abcde") == 2


# ── NodeTokens.reduction_pct ───────────────────────────────────────────────


def test_node_tokens_reduction_pct():
    nt = NodeTokens("id", "function", "x.py", tokens_raw=100, tokens_structural=20)
    assert nt.reduction_pct == 80.0


def test_node_tokens_reduction_pct_zero_raw():
    nt = NodeTokens("id", "function", "x.py", tokens_raw=0, tokens_structural=20)
    assert nt.reduction_pct == 0.0


# ── TokenIndex.run ─────────────────────────────────────────────────────────


def _func_node(node_id: str, **kw) -> dict:
    base = {
        "id": node_id,
        "type": "function",
        "label": kw.get("label", "f"),
        "file_path": kw.get("file_path", "src/app/service.py"),
        "line_start": kw.get("line_start", 1),
        "line_end": kw.get("line_end", 40),
        "signature": kw.get("signature", "def f() -> None"),
        "docstring": kw.get("docstring", "doc"),
        "metadata": kw.get("metadata", {}),
    }
    return base


def test_run_structural_reduction_positive_for_long_body(tmp_path):
    # Cria um arquivo-fonte longo; a representação estrutural deve ser bem menor.
    src = tmp_path / "src" / "app"
    src.mkdir(parents=True)
    body = "\n".join(f"    x{i} = compute({i})  # linha de codigo {i}" for i in range(40))
    (src / "service.py").write_text("def f() -> None:\n    '''doc'''\n" + body, encoding="utf-8")

    node = _func_node("function:src/app/service.py::f", line_start=1, line_end=42)
    report = TokenIndex({"nodes": [node], "edges": []}, tmp_path).run()

    assert report["reduction_pct"] > 0
    assert report["total_structural_tokens"] < report["total_raw_tokens"]
    assert report["node_count"] == 1
    assert report["chars_per_token"] == CHARS_PER_TOKEN


def test_run_fallback_without_source():
    # Sem project_root acessível → usa heurística por número de linhas.
    node = _func_node("function:src/x.py::f", file_path="src/x.py", line_start=1, line_end=50)
    report = TokenIndex({"nodes": [node], "edges": []}, project_root=None).run()
    assert report["total_raw_tokens"] > 0
    assert report["node_count"] == 1


def test_run_ignores_non_code_nodes():
    node = {"id": "note:n::a", "type": "note", "label": "a", "file_path": "n.md"}
    report = TokenIndex({"nodes": [node], "edges": []}, project_root=None).run()
    assert report["node_count"] == 0


# ── _fit_to_budget ─────────────────────────────────────────────────────────


def test_fit_to_budget_respects_budget():
    sections = [("a", "x" * 40), ("b", "y" * 40), ("c", "z" * 40)]  # 10 tokens cada
    text, used, truncated = _fit_to_budget(sections, budget=15)
    assert used <= 15
    assert truncated is True
    assert "b" not in text  # segunda seção não coube


def test_fit_to_budget_all_fit():
    sections = [("a", "xxxx"), ("b", "yyyy")]  # 1 token cada
    text, used, truncated = _fit_to_budget(sections, budget=100)
    assert truncated is False
    assert used == 3  # Includes the two newline separators.


def test_fit_to_budget_hard_truncates_first_section():
    sections = [("a", "x" * 400)]  # 100 tokens, budget só 5
    text, used, truncated = _fit_to_budget(sections, budget=5)
    assert truncated is True
    assert used <= 5
    assert len(text) <= 5 * CHARS_PER_TOKEN
