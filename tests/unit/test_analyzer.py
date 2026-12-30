"""
Testes do CodeQualityAnalyzer — foco nas regras baseadas em assinatura
(SOLID / Tipagem / Nomenclatura) e no parser de assinaturas.
"""

from __future__ import annotations

from codeatlas.analyzers.code_quality import (
    CodeQualityAnalyzer,
    Severity,
    _parse_signature,
)


def _node(node_id: str, **kw) -> dict:
    base = {
        "id": node_id,
        "type": "function",
        "label": kw.get("label", "f"),
        "file_path": kw.get("file_path", "src/app/service.py"),
        "line_start": kw.get("line_start", 1),
        "line_end": kw.get("line_end", 5),
        "signature": kw.get("signature"),
        "docstring": kw.get("docstring", "doc"),
        "tags": [],
        "metadata": {},
    }
    base.update({k: v for k, v in kw.items() if k in base})
    return base


def _run(nodes, edges=None) -> list:
    return CodeQualityAnalyzer({"nodes": nodes, "edges": edges or []}).run()


# ── _parse_signature ──────────────────────────────────────────────────────


def test_parse_signature_counts_params_excluding_self():
    sig = _parse_signature("def m(self, a: int, b: str) -> None")
    assert sig is not None
    assert sig.n_params == 2
    assert sig.annotated == 2
    assert sig.has_return is True


def test_parse_signature_handles_nested_generics():
    sig = _parse_signature("def f(a: dict[str, list[int]], b: tuple[int, str]) -> bool")
    assert sig is not None
    assert sig.n_params == 2  # vírgulas internas dos generics não contam


def test_parse_signature_detects_bool_flags():
    sig = _parse_signature("def f(x: int, verbose: bool = False, dry: bool = True) -> None")
    assert sig is not None
    assert sig.bool_flags == 2


def test_parse_signature_counts_any():
    sig = _parse_signature("def f(a: Any, b: Any) -> Any")
    assert sig is not None
    assert sig.any_count == 3


def test_parse_signature_ignores_varargs():
    sig = _parse_signature("def f(self, *args, **kwargs) -> None")
    assert sig is not None
    assert sig.n_params == 0


# ── SOL002 — muitos parâmetros ────────────────────────────────────────────


def test_sol002_warns_above_five_params():
    sig = "def build(a: int, b: int, c: int, d: int, e: int, f: int) -> None"
    issues = [
        i
        for i in _run([_node("function:src/x.py::build", label="build", signature=sig)])
        if i.rule_id == "SOL002"
    ]
    assert len(issues) == 1
    assert issues[0].severity == Severity.WARNING


def test_sol002_critical_above_eight_params():
    sig = "def big(a, b, c, d, e, f, g, h, i) -> None"
    issues = [
        i
        for i in _run([_node("function:src/x.py::big", label="big", signature=sig)])
        if i.rule_id == "SOL002"
    ]
    assert len(issues) == 1
    assert issues[0].severity == Severity.CRITICAL


def test_sol002_ignores_small_signatures():
    sig = "def small(a: int, b: int) -> int"
    issues = [
        i
        for i in _run([_node("function:src/x.py::small", label="small", signature=sig)])
        if i.rule_id == "SOL002"
    ]
    assert issues == []


# ── SOL003 — flags booleanas ──────────────────────────────────────────────


def test_sol003_flags_three_booleans():
    sig = "def render(x: int, a: bool = False, b: bool = False, c: bool = True) -> None"
    issues = [
        i
        for i in _run([_node("function:src/x.py::render", label="render", signature=sig)])
        if i.rule_id == "SOL003"
    ]
    assert len(issues) == 1


def test_sol003_ignores_two_booleans():
    sig = "def render(a: bool = False, b: bool = True) -> None"
    issues = [
        i
        for i in _run([_node("function:src/x.py::render", label="render", signature=sig)])
        if i.rule_id == "SOL003"
    ]
    assert issues == []


# ── TP001 — sem type hints ────────────────────────────────────────────────


def test_tp001_flags_untyped_public_function():
    sig = "def calcular(valor, taxa)"
    issues = [
        i
        for i in _run([_node("function:src/x.py::calcular", label="calcular", signature=sig)])
        if i.rule_id == "TP001"
    ]
    assert len(issues) == 1
    assert issues[0].severity == Severity.INFO


def test_tp001_ignores_typed_function():
    sig = "def calcular(valor: float, taxa: float) -> float"
    issues = [
        i
        for i in _run([_node("function:src/x.py::calcular", label="calcular", signature=sig)])
        if i.rule_id == "TP001"
    ]
    assert issues == []


def test_tp001_ignores_private_and_no_arg_functions():
    nodes = [
        _node("function:src/x.py::_priv", label="_priv", signature="def _priv(a, b)"),
        _node("function:src/x.py::noargs", label="noargs", signature="def noargs()"),
    ]
    issues = [i for i in _run(nodes) if i.rule_id == "TP001"]
    assert issues == []


# ── TP003 — excesso de Any ────────────────────────────────────────────────


def test_tp003_flags_four_any():
    sig = "def f(a: Any, b: Any, c: Any) -> Any"
    issues = [
        i
        for i in _run([_node("function:src/x.py::f", label="f", signature=sig)])
        if i.rule_id == "TP003"
    ]
    assert len(issues) == 1


# ── N003 — prefixo redundante ─────────────────────────────────────────────


def test_n003_detects_stutter():
    issues = [
        i
        for i in _run(
            [
                _node(
                    "function:src/x.py::get_get_user",
                    label="get_get_user",
                    signature="def get_get_user() -> None",
                )
            ]
        )
        if i.rule_id == "N003"
    ]
    assert len(issues) == 1


def test_n003_ignores_normal_names():
    issues = [
        i
        for i in _run(
            [
                _node(
                    "function:src/x.py::get_user",
                    label="get_user",
                    signature="def get_user() -> None",
                )
            ]
        )
        if i.rule_id == "N003"
    ]
    assert issues == []


# ── N004 — nome de teste fraco ────────────────────────────────────────────


def test_n004_flags_weak_test_names():
    nodes = [
        _node("function:tests/t.py::test_1", label="test_1", file_path="tests/t.py"),
        _node("function:tests/t.py::test_ok", label="test_ok", file_path="tests/t.py"),
    ]
    issues = [i for i in _run(nodes) if i.rule_id == "N004"]
    assert len(issues) == 2


def test_n004_ignores_descriptive_test_names():
    node = _node(
        "function:tests/t.py::test_login_invalido_retorna_401",
        label="test_login_invalido_retorna_401",
        file_path="tests/t.py",
    )
    issues = [i for i in _run([node]) if i.rule_id == "N004"]
    assert issues == []


def test_orphans_and_duplicates_carry_full_paths() -> None:
    def fn(path: str, name: str) -> dict:
        return {"id": f"function:{path}::{name}", "type": "function", "label": name,
                "file_path": path, "line_start": 1, "line_end": 2}  # fmt: skip

    nodes = [fn(f"{folder}/util.py", f"{folder}_{i}") for folder in ("aa", "bb") for i in (1, 2)]
    same = {"metadata": {"body_hash": "abc"}}
    nodes += [fn(f"{folder}/util.py", "convert_rate") | same for folder in ("aa", "bb")]
    issues = CodeQualityAnalyzer({"nodes": nodes, "edges": []}).run()
    orphans = {i.file_path: i.extra["count"] for i in issues if i.rule_id == "A002"}
    assert orphans == {"aa/util.py": 3, "bb/util.py": 3}
    [duplicate] = [i for i in issues if i.rule_id == "D001"]
    assert duplicate.extra["paths"] == ["aa/util.py", "bb/util.py"]
