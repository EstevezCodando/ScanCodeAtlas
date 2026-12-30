"""Ciclo de TDD: o teste precisa falhar antes e passar depois, sem ser alterado no caminho."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.agents import Review, install, status, submit
from codeatlas.cli.main import app
from codeatlas.memory.notes import read_notes
from codeatlas.pipeline import Context, run
from codeatlas.tdd import Cycle, TddError

PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
SHOP = PYTEST + ["test_shop.py"]
SOURCE = (
    "def discount(price: float, percent: float) -> float:\n"
    "    return price - price * percent\n"
    "\n"
    "\n"
    "def tax(price: float) -> float:\n"
    "    return price\n"
)
OLD_TEST = "from shop import tax\n\n\ndef test_tax():\n    assert tax(1) == 1\n"
NEW_TEST = (
    "from shop import discount\n\n\ndef test_discount():\n    assert discount(100, 10) == 90\n"
)
DISCOUNT = "function:shop.py::shop.discount"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "shop.py").write_text(SOURCE, encoding="utf-8")
    (root / "test_tax.py").write_text(OLD_TEST, encoding="utf-8")
    (root / "conftest.py").write_text("", encoding="utf-8")  # põe a raiz no caminho de import
    return root


def _cycle(root: Path) -> Cycle:
    return Cycle(Context(root / ".codeatlas"))


def _write_test(root: Path, text: str = NEW_TEST) -> None:
    (root / "test_shop.py").write_text(text, encoding="utf-8")


def _edit(root: Path, old: str, new: str) -> None:
    text = (root / "shop.py").read_text(encoding="utf-8")
    assert old in text
    (root / "shop.py").write_text(text.replace(old, new), encoding="utf-8")


def _fix(root: Path) -> None:
    _edit(root, "price * percent", "price * percent / 100")


def _until_green(root: Path, **start: object) -> None:
    _cycle(root).start("Desconto em porcentagem", [DISCOUNT], **start)
    _write_test(root)
    assert _cycle(root).check(SHOP)["ok"]
    _fix(root)
    assert _cycle(root).check()["ok"]


# ── Ciclo completo ───────────────────────────────────────────────────────────


def test_start_shows_where_to_write_the_test(project: Path) -> None:
    guide = _cycle(project).start("Desconto em porcentagem", ["discount"])
    [target] = guide["targets"]
    assert target["id"] == DISCOUNT and target["tests"] == []
    assert guide["phase"] == "red" and guide["test_files"] == ["test_tax.py"]


def test_whole_cycle_is_recorded_with_its_proof(project: Path) -> None:
    _until_green(project)
    result = _cycle(project).finish(PYTEST, decision="O percentual vai de 0 a 100.")
    assert result["ok"] and result["untested"] == []
    assert result["changed_files"] == ["shop.py", "test_shop.py"]
    [line] = (project / ".codeatlas/tdd/history.jsonl").read_text(encoding="utf-8").splitlines()
    entry = json.loads(line)
    assert [s["phase"] for s in entry["steps"]] == ["red", "green", "finish"]
    assert "test_discount" in entry["steps"][0]["failed"][0]
    [note] = read_notes(project / ".codeatlas").values()
    assert note.type == "decision" and note.about[0]["target"] == DISCOUNT
    assert _cycle(project).status() == {"phase": None}


# ── O que não vale como prova ────────────────────────────────────────────────


def test_test_that_already_passes_is_not_red(project: Path) -> None:
    _cycle(project).start("Imposto", ["tax"])
    result = _cycle(project).check([*PYTEST, "test_tax.py"])
    assert not result["ok"] and "ja passa" in result["message"]
    assert _cycle(project).status()["phase"] == "red"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("def test_x(:\n", "nao chegou a rodar"), ("x = 1\n", "nenhum teste")],
)
def test_broken_or_empty_test_is_not_red(project: Path, text: str, expected: str) -> None:
    _cycle(project).start("Desconto", ["discount"])
    _write_test(project, text)
    result = _cycle(project).check(SHOP)
    assert not result["ok"] and expected in result["message"]


def test_changing_the_test_after_red_is_refused_unless_explained(project: Path) -> None:
    _cycle(project).start("Desconto", ["discount"])
    _write_test(project)
    _cycle(project).check(SHOP)
    _write_test(project, NEW_TEST.replace("== 90", "== -900"))
    result = _cycle(project).check()
    assert not result["ok"] and "test_shop.py" in result["message"]
    _write_test(project, NEW_TEST.replace("test_discount", "test_discount_of_ten"))
    _fix(project)
    assert not _cycle(project).check()["ok"]
    assert _cycle(project).check(accept_test_change="Só o nome mudou.")["ok"]
    result = _cycle(project).finish(PYTEST)
    assert result["ok"] and "Só o nome mudou." in result["warnings"][0]


def test_green_needs_the_same_command_as_red(project: Path) -> None:
    _cycle(project).start("Desconto", ["discount"])
    _write_test(project)
    _cycle(project).check(SHOP)
    with pytest.raises(TddError, match="mesmo comando"):
        _cycle(project).check([*PYTEST, "test_tax.py"])


def test_still_failing_test_keeps_the_phase(project: Path) -> None:
    _cycle(project).start("Desconto", ["discount"])
    _write_test(project)
    _cycle(project).check(SHOP)
    result = _cycle(project).check()
    assert not result["ok"] and result["phase"] == "green"
    assert "test_discount" in result["output"]


def test_green_without_touching_the_code_is_a_warning(project: Path) -> None:
    flag = project.parent / "flag.txt"
    _cycle(project).start("Instável", ["discount"])
    _write_test(
        project,
        "from pathlib import Path\ndef test_flag():\n    assert Path('../flag.txt').exists()\n",
    )
    assert _cycle(project).check(SHOP)["ok"]
    flag.write_text("", encoding="utf-8")
    result = _cycle(project).check()
    assert result["ok"] and "nenhum codigo" in result["warnings"][0]


def test_finish_requires_green_and_the_whole_suite(project: Path) -> None:
    _cycle(project).start("Desconto", ["discount"])
    with pytest.raises(TddError, match="red"):
        _cycle(project).finish(PYTEST)
    _write_test(project)
    _cycle(project).check(SHOP)
    _fix(project)
    _cycle(project).check()
    _edit(project, "    return price\n", "    return price * 2\n")
    result = _cycle(project).finish(PYTEST)
    assert not result["ok"] and "test_tax" in result["output"]
    _edit(project, "    return price * 2\n", "    return price\n")
    assert _cycle(project).finish()["ok"]  # lembra o comando da suíte


def test_finish_lists_changed_functions_without_test(project: Path) -> None:
    _until_green(project)
    (project / "shop.py").write_text(
        (project / "shop.py").read_text(encoding="utf-8")
        + "\n\ndef extra() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    result = _cycle(project).finish(PYTEST)
    assert result["ok"] and result["untested"] == ["function:shop.py::shop.extra"]


def test_refactor_starts_from_passing_tests(project: Path) -> None:
    guide = _cycle(project).start("Simplificar imposto", ["tax"], refactor=True)
    assert guide["phase"] == "baseline"
    assert _cycle(project).check([*PYTEST, "test_tax.py"])["phase"] == "refactor"
    _edit(project, "    return price\n", "    return price * 1\n")
    assert _cycle(project).check()["ok"]
    _edit(project, "    return price * 1\n", "    return price * 3\n")
    assert not _cycle(project).check()["ok"]


# ── Execução dos comandos ────────────────────────────────────────────────────


def test_other_runners_count_with_a_warning(project: Path) -> None:
    _cycle(project).start("Outro executor", ["discount"])
    result = _cycle(project).check([sys.executable, "-c", "raise SystemExit(3)"])
    assert result["ok"] and "motivo esperado" in result["warnings"][0]


def test_unknown_command_and_timeout_are_not_red(project: Path) -> None:
    _cycle(project).start("Comando", ["discount"])
    with pytest.raises(TddError, match="nao encontrado"):
        _cycle(project).check(["comando-que-nao-existe"])
    slow = [sys.executable, "-c", "import time; time.sleep(30)"]
    result = _cycle(project).check(slow, timeout=1)
    assert not result["ok"] and "tempo" in result["message"]


def test_long_output_is_cut_to_the_end(project: Path) -> None:
    _cycle(project).start("Saída longa", ["discount"])
    noisy = [sys.executable, "-c", "print('x' * 99999); print('fim'); raise SystemExit(1)"]
    output = _cycle(project).check(noisy)["output"]
    assert len(output) < 3000 and output.endswith("fim")


# ── Início e abandono ────────────────────────────────────────────────────────


def test_start_errors(project: Path) -> None:
    with pytest.raises(TddError, match="alvo desconhecido"):
        _cycle(project).start("X", ["nada"])
    with pytest.raises(TddError, match="objetivo"):
        _cycle(project).start("", ["discount"])
    with pytest.raises(TddError, match="tdd start"):
        _cycle(project).check(SHOP)
    _cycle(project).start("X", ["discount"])
    with pytest.raises(TddError, match="em andamento"):
        _cycle(project).start("Y", ["discount"])
    _cycle(project).cancel()
    assert _cycle(project).start("Y", ["discount"])["phase"] == "red"


def test_ambiguous_name_lists_the_options(project: Path) -> None:
    (project / "other.py").write_text("def discount() -> int:\n    return 1\n", encoding="utf-8")
    with pytest.raises(TddError, match=r"other\.discount"):
        _cycle(project).start("X", ["discount"])


# ── Ligação com os agentes e a memória ───────────────────────────────────────


def _improvement(root: Path) -> str:
    def send(role: str, data: dict) -> list[str]:
        result = submit(Review(Context(root / ".codeatlas")), role, data)
        assert result["errors"] == []
        return result["saved"]

    evidence = [{"file": "shop.py", "quote": "return price - price * percent"}]
    module = {"name": "Loja", "paths": ["."], "responsibility": "Tudo"}
    send("estrutura", {"summary": "Loja.", "modules": [module]})
    finding = {"title": "Percentual errado", "claim": "Não divide por 100.", "kind": "bug"}
    finding |= {"impact": "Preço negativo.", "severity": "critical", "evidence": evidence}
    [found] = send("problemas", {"part": "loja", "findings": [finding]})
    verdict = {"finding": found, "verdict": "confirmed", "reason": "Conferi.", "evidence": evidence}
    send("verificador", {"verdicts": [verdict]})
    improvement = {"title": "Dividir por 100", "findings": [found], "change": "Dividir."}
    improvement |= {"tests_first": ["discount(100, 10) == 90"], "steps": ["Dividir"]}
    improvement |= {"files": ["shop.py"], "effort": "small", "risk": "low"}
    return send("melhorias", {"improvements": [improvement]})[0]


def test_cycle_can_start_from_an_improvement(project: Path) -> None:
    key = _improvement(project)
    report = Path(status(Review(Context(project / ".codeatlas")))["report"])
    assert f"codeatlas tdd start --improvement {key}" in report.read_text(encoding="utf-8")
    guide = _cycle(project).start(improvement=key)
    assert guide["goal"] == "Dividir por 100"
    assert guide["tests_first"] == ["discount(100, 10) == 90"] and guide["steps"] == ["Dividir"]
    assert guide["targets"][0]["id"] == DISCOUNT
    _write_test(project)
    _cycle(project).check(SHOP)
    _fix(project)
    _cycle(project).check()
    _cycle(project).finish(PYTEST)
    result = status(Review(Context(project / ".codeatlas")))
    assert result["applied"] == 1 and result["improvements"] == 0
    assert "Dividir por 100" in report.read_text(encoding="utf-8")


def test_unknown_improvement_is_an_error(project: Path) -> None:
    with pytest.raises(TddError, match="i-nada"):
        _cycle(project).start(improvement="i-nada")


def test_start_brings_the_memory_of_the_target(project: Path) -> None:
    from codeatlas.memory.notes import NoteStore

    ctx = Context(project / ".codeatlas")
    run(ctx, ["structure"])
    NoteStore(ctx.atlas_dir, ctx.graph.nodes).add("Sem arredondar.", about=[DISCOUNT])
    guide = _cycle(project).start("X", ["discount"])
    assert guide["memory"][0]["content"] == "Sem arredondar."


def test_cli_runs_the_cycle(project: Path) -> None:
    runner = CliRunner()

    def cli(*args: str, code: int = 0) -> str:
        path = ["--path", str(project)]
        result = runner.invoke(app, ["tdd", args[0], *path, *args[1:]])
        assert result.exit_code == code, result.output
        return result.output

    assert "Nenhum ciclo" in cli("status")
    assert "test_tax.py" in cli("start", "Desconto", "--target", "discount")
    cli("start", "Outro", "--target", "discount", code=1)
    cli("check", "--", *PYTEST, "test_tax.py", code=1)
    _write_test(project)
    assert json.loads(cli("check", "--json", "--", *SHOP))["phase"] == "green"
    assert "green" in cli("status")
    _fix(project)
    cli("check")
    cli("finish", "--decision", "De 0 a 100.", "--", *PYTEST)
    assert "Nenhum ciclo" in cli("status")


def test_install_brings_the_tdd_command(tmp_path: Path) -> None:
    install(tmp_path)
    text = (tmp_path / ".claude/commands/codeatlas-tdd.md").read_text(encoding="utf-8")
    assert "codeatlas tdd start" in text and "codeatlas tdd finish" in text
