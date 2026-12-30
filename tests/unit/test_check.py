"""Duplicação por corpo, regra que falha e o comando ``codeatlas check``."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.analyzers.code_quality import CodeQualityAnalyzer, Issue
from codeatlas.cli.main import app
from codeatlas.pipeline.context import Context
from codeatlas.pipeline.contracts import load_issues
from codeatlas.pipeline.runner import run

BODY = '''def {name}(rate):
    """{doc}"""
    base = rate * 2
    if base > 10:
        return base - 1
    return base
'''
OTHER = """def {name}(path):
    data = open(path).read()
    lines = data.split()
    return lines[0]
"""
LONG = "def heavy(a, b, c, d, e, f, g, h, i, j):\n    return a\n"


def _project(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _duplicates(root: Path) -> list[Issue]:
    run(Context(root / ".codeatlas"), ("quality",))
    return [i for i in load_issues(root / ".codeatlas") if i.rule_id == "D001"]


def test_same_name_with_another_body_is_not_duplicate(tmp_path: Path) -> None:
    files = {"a.py": BODY.format(name="load", doc="A."), "b.py": OTHER.format(name="load")}
    assert _duplicates(_project(tmp_path, files)) == []


def test_same_body_is_duplicate_whatever_the_name_or_docstring(tmp_path: Path) -> None:
    files = {
        "a.py": BODY.format(name="load", doc="A."),
        "b.py": "# outro\n\n" + BODY.format(name="fetch", doc="B."),
    }
    [issue] = _duplicates(_project(tmp_path, files))
    assert issue.severity.value == "critical"
    assert issue.extra["paths"] == ["a.py", "b.py"]
    assert "load" in issue.title and "fetch" in issue.title


def test_duplicate_that_touches_tests_is_a_warning(tmp_path: Path) -> None:
    files = {
        "tests/test_a.py": BODY.format(name="load", doc="A."),
        "tests/test_b.py": BODY.format(name="load", doc="A."),
    }
    [issue] = _duplicates(_project(tmp_path, files))
    assert issue.severity.value == "warning"


def test_short_functions_are_not_compared(tmp_path: Path) -> None:
    text = "def now():\n    return 1\n"
    assert _duplicates(_project(tmp_path, {"a.py": text, "b.py": text})) == []


def test_rule_that_fails_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: CodeQualityAnalyzer) -> list[Issue]:
        raise KeyError("campo")

    broken.__name__ = "_rule_c002_god_class"
    monkeypatch.setattr(CodeQualityAnalyzer, "_rule_c002_god_class", broken)
    [issue] = CodeQualityAnalyzer({"nodes": [], "edges": []}).run()
    assert issue.rule_id == "X001"
    assert "c002" in issue.title and "campo" in issue.description


def _check(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["check", *args])
    return result.exit_code, " ".join(result.output.split())


def test_check_fails_on_critical_and_passes_without(tmp_path: Path) -> None:
    clean = _project(tmp_path / "clean", {"a.py": OTHER.format(name="load")})
    assert _check(str(clean))[0] == 0
    code, output = _check(str(_project(tmp_path / "bad", {"a.py": LONG})))
    assert code == 1
    assert "heavy" in output


def test_check_against_only_fails_on_what_is_new(tmp_path: Path) -> None:
    base = _project(tmp_path / "base", {"a.py": LONG})
    # A mesma ocorrência em outra linha e com outro número de parâmetros não é nova.
    moved = "import os\n\n\n" + LONG.replace("(a,", "(z, a,")
    head = _project(tmp_path / "head", {"a.py": moved})
    assert _check(str(head), "--against", str(base))[0] == 0
    _project(head, {"b.py": LONG.replace("heavy", "heavier")})
    code, output = _check(str(head), "--against", str(base))
    assert code == 1
    assert "heavier" in output and "`heavy`" not in output


def test_check_level_and_summary(tmp_path: Path) -> None:
    text = LONG.replace(", g, h, i, j", "")  # 6 parâmetros: aviso
    root = _project(tmp_path / "p", {"a.py": text})
    summary = tmp_path / "out.md"
    summary.write_text("antes\n", encoding="utf-8")
    assert _check(str(root), "--summary", str(summary))[0] == 0
    assert _check(str(root), "--fail-on", "warning")[0] == 1
    written = summary.read_text(encoding="utf-8")
    assert written.startswith("antes\n")
    assert "AI Readiness" in written and "| critical |" in written


def test_check_refuses_a_base_that_does_not_exist(tmp_path: Path) -> None:
    root = _project(tmp_path / "p", {"a.py": LONG})
    code, output = _check(str(root), "--against", str(tmp_path / "nada"))
    assert code != 0
    assert "nada" in output or "nao encontrado" in output
