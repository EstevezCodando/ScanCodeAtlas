"""
Testes do ReadinessAnalyzer — AI Readiness Score + Tech-Debt contextual.
"""

from __future__ import annotations

from codeatlas.analyzers.code_quality import Issue, Severity
from codeatlas.analyzers.readiness import ReadinessAnalyzer, analyze_readiness


def _func(node_id: str, **kw) -> dict:
    base = {
        "id": node_id,
        "type": "function",
        "label": kw.get("label", "f"),
        "file_path": kw.get("file_path", "src/app/service.py"),
        "line_start": kw.get("line_start", 1),
        "line_end": kw.get("line_end", 10),
        "signature": kw.get("signature", "def f(a: int) -> int"),
        "docstring": kw.get("docstring", "doc"),
        "metadata": {},
    }
    base.update({k: v for k, v in kw.items() if k in base})
    return base


# ── AI Readiness ───────────────────────────────────────────────────────────


def test_readiness_perfect_node_scores_high():
    # Função pública tipada, documentada, curta, sem acoplamento.
    node = _func(
        "function:src/x.py::calc",
        label="calc",
        file_path="src/x.py",
        signature="def calc(a: int, b: int) -> int",
        docstring="Soma dois inteiros.",
        line_start=1,
        line_end=5,
    )
    report = ReadinessAnalyzer({"nodes": [node], "edges": []}, issues=[]).run()
    # typed + documented + sized + coupling = 0.25+0.25+0.20+0.15 = 0.85 garantidos;
    # tested faz fallback (sem testes) → 0. Score >= 85.
    assert report["ai_readiness"] >= 85
    assert 0 <= report["ai_readiness"] <= 100


def test_readiness_drops_when_untyped_and_undocumented():
    typed = _func(
        "function:src/x.py::good",
        label="good",
        file_path="src/x.py",
        signature="def good(a: int) -> int",
        docstring="doc",
    )
    bad = _func(
        "function:src/x.py::bad",
        label="bad",
        file_path="src/x.py",
        signature="def bad(a, b)",
        docstring=None,
    )
    high = ReadinessAnalyzer({"nodes": [typed], "edges": []}, issues=[]).run()
    low = ReadinessAnalyzer({"nodes": [typed, bad], "edges": []}, issues=[]).run()
    assert low["ai_readiness"] < high["ai_readiness"]


def test_readiness_factors_present():
    node = _func("function:src/x.py::f", file_path="src/x.py")
    report = ReadinessAnalyzer({"nodes": [node], "edges": []}, issues=[]).run()
    for key in ("typed", "documented", "sized", "coupling", "tested"):
        assert key in report["factors"]
        assert 0.0 <= report["factors"][key] <= 1.0


# ── Tech-Debt contextual ───────────────────────────────────────────────────


def _issue(file_path: str, line: int, severity: Severity = Severity.WARNING) -> Issue:
    return Issue(
        rule_id="C001",
        severity=severity,
        category="Complexidade",
        title="t",
        description="d",
        suggestion="s",
        file_path=file_path,
        line_start=line,
    )


def test_tech_debt_central_node_weighs_more_than_leaf():
    """Uma issue num nó central deve gerar mais dívida que a mesma num nó folha."""
    central = _func(
        "function:src/x.py::central",
        label="central",
        file_path="src/x.py",
        line_start=1,
        line_end=10,
    )
    leaf = _func(
        "function:src/y.py::leaf", label="leaf", file_path="src/y.py", line_start=1, line_end=10
    )
    others = [
        _func(
            f"function:src/h.py::h{i}",
            label=f"h{i}",
            file_path="src/h.py",
            line_start=i,
            line_end=i,
        )
        for i in range(20)
    ]

    # Arestas: 'central' tem grau alto (todos chamam central); 'leaf' isolado.
    edges = [{"type": "calls", "source": o["id"], "target": central["id"]} for o in others]

    nodes = [central, leaf, *others]
    issue_central = _issue("src/x.py", 1)
    issue_leaf = _issue("src/y.py", 1)

    debt_central, _ = ReadinessAnalyzer(
        {"nodes": nodes, "edges": edges}, issues=[issue_central]
    )._tech_debt()
    debt_leaf, _ = ReadinessAnalyzer(
        {"nodes": nodes, "edges": edges}, issues=[issue_leaf]
    )._tech_debt()
    assert debt_central > debt_leaf


def test_tech_debt_zero_without_issues():
    node = _func("function:src/x.py::f", file_path="src/x.py")
    report = ReadinessAnalyzer({"nodes": [node], "edges": []}, issues=[]).run()
    assert report["tech_debt"] == 0
    assert report["debt_breakdown"]["issues_total"] == 0


def test_tech_debt_in_range():
    node = _func("function:src/x.py::f", file_path="src/x.py")
    issues = [_issue("src/x.py", 1, Severity.CRITICAL) for _ in range(50)]
    report = ReadinessAnalyzer({"nodes": [node], "edges": []}, issues=issues).run()
    assert 0 <= report["tech_debt"] <= 100


# ── convenience helper ─────────────────────────────────────────────────────


def test_analyze_readiness_helper():
    node = _func("function:src/x.py::f", file_path="src/x.py")
    report = analyze_readiness({"nodes": [node], "edges": []}, issues=[])
    assert "ai_readiness" in report
    assert "tech_debt" in report
