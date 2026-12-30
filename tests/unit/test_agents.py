"""Agentes de revisão: estrutura → problemas → verificador → melhorias."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.agents import ROLES, Review, brief, install, status, submit
from codeatlas.agents.evidence import find_quote
from codeatlas.cli.main import app
from codeatlas.mcp.server import _load_state
from codeatlas.mcp.tools import call_tool
from codeatlas.pipeline import Context

LONG = "".join(f"    total += {i}\n" for i in range(90))
FILES = {
    "shop/cart.py": (
        "def add_item(cart: list, item: str, qty: int = 0) -> None:\n"
        "    if qty < 0:\n"
        "        cart.append((item, qty))\n"
        "\n"
        "\n"
        "def total(cart: list) -> int:\n"
        "    total = 0\n" + LONG + "    return total\n"
    ),
    "shop/api.py": (
        "from shop.cart import add_item, total\n"
        "\n"
        "\n"
        "def checkout(cart: list) -> int:\n"
        "    add_item(cart, 'bag', 1)\n"
        "    return total(cart)\n"
    ),
    "tools/clean.py": "def clean(path: str) -> None:\n    print('limpando', path)\n",
    "tests/test_cart.py": (
        "from shop.cart import total\n\n\ndef test_total_of_cart():\n    assert total([]) > 0\n"
    ),
}
STRUCTURE = {
    "summary": "Loja com carrinho e utilitários.",
    "modules": [
        {"name": "Loja", "paths": ["shop"], "responsibility": "Carrinho e compra"},
        {"name": "API", "paths": ["shop/api.py"], "responsibility": "Entrada das compras"},
    ],
}
FINDING = {
    "title": "add_item ignora quantidades positivas",
    "claim": "Só acrescenta ao carrinho quando qty é negativo.",
    "impact": "Compras normais não entram no carrinho.",
    "kind": "bug",
    "severity": "critical",
    "evidence": [{"file": "shop/cart.py", "quote": "if qty < 0:\n    cart.append((item, qty))"}],
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for name, source in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source, encoding="utf-8")
    return root


def _review(root: Path) -> Review:
    return Review(Context(root / ".codeatlas"))


def _submit(root: Path, role: str, **data: object) -> dict:
    result = submit(_review(root), role, data)
    assert result["errors"] == []
    return result


def _finding_id(root: Path, **changes: object) -> str:
    result = _submit(root, "problemas", part="loja", findings=[{**FINDING, **changes}])
    return result["saved"][0]


def _confirm(root: Path, finding: str, verdict: str = "confirmed") -> None:
    evidence = [{"file": "shop/api.py", "quote": "add_item(cart, 'bag', 1)"}]
    item = {"finding": finding, "verdict": verdict, "reason": "Conferi.", "evidence": evidence}
    _submit(root, "verificador", verdicts=[item])


def _improvement(*findings: str) -> dict:
    return {
        "title": "Corrigir a condição de add_item",
        "findings": list(findings),
        "change": "Acrescentar quando qty for positivo.",
        "tests_first": ["test_add_item_positive: add_item([], 'a', 1) acrescenta o item"],
        "steps": ["Trocar a condição"],
        "files": ["shop/cart.py"],
        "effort": "small",
        "risk": "low",
    }


# ── Evidência ────────────────────────────────────────────────────────────────


def test_quote_is_found_whatever_the_indentation() -> None:
    source = "a = 1\n\ndef f():\n    if x:\n        return 'valor'\n"
    assert find_quote(source, "if x:\n return 'valor'") == (4, 5)
    assert find_quote(source, "return 'outro'") is None


def test_repeated_quote_uses_the_line_hint() -> None:
    source = "valor = calcula()\n" * 9
    assert find_quote(source, "valor = calcula()", line=6) == (6, 6)


# ── Estrutura e divisão do trabalho ──────────────────────────────────────────


def test_first_step_is_the_structure(project: Path) -> None:
    review = _review(project)
    assert status(review)["next"]["role"] == "estrutura"
    data = brief(review, "estrutura")
    assert {f["folder"] for f in data["folders"]} >= {"shop", "tools", "tests"}
    assert data["central_symbols"][0]["file"]


def test_modules_split_the_files_by_the_most_specific_path(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    parts = {p["part"]: p for p in status(_review(project))["parts"]}
    assert parts["loja"]["files"] == 1  # cart.py; api.py tem módulo próprio
    assert parts["api"]["files"] == 1
    assert parts["restante"]["files"] == 2  # nenhum arquivo fica sem dono


def test_structure_with_unknown_path_is_rejected(project: Path) -> None:
    module = {"name": "XY", "paths": ["inexistente"], "responsibility": "Nada"}
    result = submit(_review(project), "estrutura", {"summary": "Resumo", "modules": [module]})
    assert "inexistente" in result["errors"][0]
    assert status(_review(project))["next"]["role"] == "estrutura"


def test_module_names_that_become_the_same_part_are_rejected(project: Path) -> None:
    modules = [{**STRUCTURE["modules"][0]}, {**STRUCTURE["modules"][1], "name": "loja!"}]
    result = submit(_review(project), "estrutura", {"summary": "Resumo", "modules": modules})
    assert "loja" in result["errors"][0]


# ── Problemas ────────────────────────────────────────────────────────────────


def test_candidates_come_from_the_quality_stage_and_leave_when_triaged(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    data = brief(_review(project), "problemas", part="loja")
    [candidate] = data["candidates"]
    assert candidate["rule"] == "C001" and candidate["file"] == "shop/cart.py"
    dismissed = [{"candidate": candidate["id"], "reason": "Soma linear, sem ramificações."}]
    _submit(project, "problemas", part="loja", findings=[], dismissed=dismissed)
    assert brief(_review(project), "problemas", part="loja")["candidates"] == []
    parts = {p["part"]: p for p in status(_review(project))["parts"]}
    assert parts["loja"]["reviewed"] and not parts["api"]["reviewed"]


def test_part_is_reviewed_only_after_all_candidates(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    result = _submit(project, "problemas", part="loja", findings=[FINDING])
    assert result["left"] == 1
    parts = {p["part"]: p for p in status(_review(project))["parts"]}
    assert not parts["loja"]["reviewed"]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"evidence": [{"file": "shop/cart.py", "quote": "if qty <= 100:"}]}, "não encontrado"),
        ({"evidence": [{"file": "../fora.py", "quote": "segredo = 'abc'"}]}, "fora do mapa"),
        ({"evidence": [{"file": "shop/cart.py", "quote": "if"}]}, "quote"),
        ({"evidence": []}, "evidence"),
        ({"severity": "gravíssimo"}, "severity"),
        ({"candidates": ["c-nao-existe"]}, "c-nao-existe"),
        ({"palpite": 1}, "palpite"),
    ],
)
def test_finding_without_valid_evidence_is_rejected(
    project: Path, change: dict, expected: str
) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    good = {**FINDING, "title": "Outro achado válido"}
    data = {"part": "loja", "findings": [{**FINDING, **change}, good]}
    result = submit(_review(project), "problemas", data)
    assert len(result["errors"]) == 1 and expected in result["errors"][0]
    assert result["errors"][0].startswith("findings[0]")
    assert len(result["saved"]) == 1  # o item válido não se perde


def test_same_finding_twice_is_one_finding(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    assert _finding_id(project) == _finding_id(project)
    assert status(_review(project))["findings"]["to_verify"] == 1


# ── Verificador ──────────────────────────────────────────────────────────────


def test_verifier_gets_the_current_code_and_not_the_severity(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    finding = _finding_id(project)
    [item] = brief(_review(project), "verificador")["findings"]
    assert item["id"] == finding
    assert "cart.append((item, qty))" in item["evidence"][0]["code"]
    assert item["evidence"][0]["callers"] == ["function:shop/api.py::shop.api.checkout"]
    assert "severity" not in item and "impact" not in item


def test_verdict_needs_evidence_unless_uncertain(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    finding = _finding_id(project)
    item = {"finding": finding, "verdict": "confirmed", "reason": "Parece certo."}
    result = submit(_review(project), "verificador", {"verdicts": [item]})
    assert "evidence" in result["errors"][0]
    _submit(project, "verificador", verdicts=[{**item, "verdict": "uncertain"}])
    assert status(_review(project))["findings"]["uncertain"] == 1


def test_fixed_code_retires_the_finding_and_its_verdict(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    [candidate] = brief(_review(project), "problemas", part="loja")["candidates"]
    finding = _finding_id(project, candidates=[candidate["id"]])
    _confirm(project, finding)
    _submit(project, "melhorias", improvements=[_improvement(finding)])
    cart = project / "shop/cart.py"
    cart.write_text(cart.read_text("utf-8").replace("qty < 0", "qty > 0"), encoding="utf-8")
    result = status(_review(project))
    assert result["findings"] == {
        "to_verify": 0, "confirmed": 0, "refuted": 0, "uncertain": 0, "outdated": 1,
    }  # fmt: skip
    assert result["improvements"] == 0
    # O candidato ligado a ele continua no código, então volta para a triagem.
    assert len(brief(_review(project), "problemas", part="loja")["candidates"]) == 1


# ── Melhorias ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("verdict", [None, "refuted", "uncertain"])
def test_improvement_requires_confirmed_findings(project: Path, verdict: str | None) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    finding = _finding_id(project)
    if verdict:
        _confirm(project, finding, verdict)
    assert brief(_review(project), "melhorias")["findings"] == []
    data = {"improvements": [_improvement(finding)]}
    result = submit(_review(project), "melhorias", data)
    assert finding in result["errors"][0] and result["saved"] == []


def test_improvement_requires_a_test_first(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    finding = _finding_id(project)
    _confirm(project, finding)
    data = {"improvements": [{**_improvement(finding), "tests_first": []}]}
    assert "tests_first" in submit(_review(project), "melhorias", data)["errors"][0]


def test_whole_review_ends_with_a_report(project: Path) -> None:
    one = {**STRUCTURE, "modules": [{"name": "Tudo", "paths": ["."], "responsibility": "Loja"}]}
    _submit(project, "estrutura", **one)
    assert status(_review(project))["next"] == {"role": "problemas", "parts": ["tudo"]}
    candidates = [c["id"] for c in brief(_review(project), "problemas", part="tudo")["candidates"]]
    found = {**FINDING, "candidates": candidates}
    [finding] = _submit(project, "problemas", part="tudo", findings=[found])["saved"]
    assert status(_review(project))["next"] == {"role": "verificador", "parts": ["tudo"]}
    _confirm(project, finding)
    assert status(_review(project))["next"] == {"role": "melhorias"}
    [item] = brief(_review(project), "melhorias")["findings"]
    assert item["symbols"][0]["callers"] == 1
    _submit(project, "melhorias", improvements=[_improvement(finding)])
    final = status(_review(project))
    assert final["next"] is None
    text = Path(final["report"]).read_text(encoding="utf-8")
    assert "Corrigir a condição de add_item" in text
    assert "shop/cart.py:2" in text and "test_add_item_positive" in text


def test_briefs_stay_small_and_serve_the_rest_later(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    many = [{**FINDING, "title": f"Achado {i}", "claim": "x" * 600} for i in range(40)]
    _submit(project, "problemas", part="loja", findings=many)
    seen: set[str] = set()
    for _ in range(40):
        data = brief(_review(project), "verificador", part="loja")
        assert len(json.dumps(data, ensure_ascii=False)) / 4 < 4000
        ids = [f["id"] for f in data["findings"]]
        if not ids:
            break
        assert data["left"] == 40 - len(seen)
        seen.update(ids)
        for finding in ids:
            _confirm(project, finding, "refuted")
    assert len(seen) == 40


# ── Portas de entrada ────────────────────────────────────────────────────────


def test_mcp_tools_run_the_same_flow(project: Path) -> None:
    status(_review(project))
    state = _load_state(project / ".codeatlas")
    assert call_tool(state, "atlas_agent_status", {})["next"]["role"] == "estrutura"
    assert call_tool(state, "atlas_agent_brief", {"role": "estrutura"})["ok"]
    sent = call_tool(state, "atlas_agent_submit", {"role": "estrutura", "result": STRUCTURE})
    assert sent["ok"] and sent["errors"] == []
    as_text = {"role": "estrutura", "result": json.dumps(STRUCTURE)}
    assert call_tool(state, "atlas_agent_submit", as_text)["ok"]
    bad = call_tool(state, "atlas_agent_brief", {"role": "outro"})
    assert not bad["ok"] and "verificador" in bad["error"]
    assert not call_tool(state, "atlas_agent_brief", {"role": "problemas", "part": "x"})["ok"]


def test_cli_runs_the_same_flow(project: Path) -> None:
    runner = CliRunner()
    path = ["--path", str(project)]
    first = runner.invoke(app, ["agents", "brief", "estrutura", *path])
    assert first.exit_code == 0 and json.loads(first.output)["folders"]
    text = json.dumps(STRUCTURE)
    sent = runner.invoke(app, ["agents", "submit", "estrutura", "-", *path], input=text)
    assert sent.exit_code == 0, sent.output
    bad = runner.invoke(app, ["agents", "submit", "problemas", "-", *path], input='{"part": "z"}')
    assert bad.exit_code == 1 and json.loads(bad.output)["errors"]
    shown = runner.invoke(app, ["agents", "status", "--json", *path])
    assert json.loads(shown.output)["next"]["role"] == "problemas"
    assert "problemas" in runner.invoke(app, ["agents", "status", *path]).output


def test_install_writes_read_only_agents_and_the_command(tmp_path: Path) -> None:
    actions = install(tmp_path)
    assert set(actions.values()) == {"created"}
    for role in ROLES:
        text = (tmp_path / f".claude/agents/codeatlas-{role}.md").read_text(encoding="utf-8")
        tools = next(line for line in text.splitlines() if line.startswith("tools:"))
        assert not {"Write", "Edit", "Bash"} & set(tools[6:].replace(",", " ").split())
    assert (tmp_path / ".claude/commands/codeatlas-revisar.md").exists()


def test_install_preserves_agents_the_user_changed(tmp_path: Path) -> None:
    install(tmp_path)
    mine = tmp_path / ".claude/agents/codeatlas-problemas.md"
    mine.write_text(mine.read_text(encoding="utf-8") + "Minha regra.\n", encoding="utf-8")
    actions = install(tmp_path)
    assert actions.pop(".claude/agents/codeatlas-problemas.md") == "preserved"
    assert set(actions.values()) == {"unchanged"}
    assert "Minha regra." in mine.read_text(encoding="utf-8")
    assert install(tmp_path, force=True)[".claude/agents/codeatlas-problemas.md"] == "updated"


def test_install_updates_what_an_older_version_wrote(tmp_path: Path) -> None:
    from codeatlas.agents.installer import signed

    install(tmp_path)
    old = tmp_path / ".claude/agents/codeatlas-problemas.md"
    old.write_text(signed("---\nname: antigo\n---\nTexto antigo\n"), encoding="utf-8")
    assert install(tmp_path)[".claude/agents/codeatlas-problemas.md"] == "updated"


def test_format_shown_to_the_agents_is_the_one_accepted() -> None:
    from codeatlas.agents import contracts as c

    c.Structure.model_validate(c.FORMATS["estrutura"])
    for role, lists in {
        "problemas": {"findings": c.Finding, "dismissed": c.Dismissal},
        "verificador": {"verdicts": c.Verdict},
        "melhorias": {"improvements": c.Improvement, "deferred": c.Deferral},
    }.items():
        for name, model in lists.items():
            model.model_validate(c.FORMATS[role][name][0])


def test_mcp_keeps_the_graph_of_an_atlas_without_the_code(project: Path, tmp_path: Path) -> None:
    status(_review(project))
    atlas = tmp_path / "copia" / ".codeatlas"
    atlas.mkdir(parents=True)
    graph = (project / ".codeatlas/graph.json").read_bytes()
    (atlas / "graph.json").write_bytes(graph)
    assert call_tool(_load_state(atlas), "atlas_agent_status", {})["ok"]
    assert (atlas / "graph.json").read_bytes() == graph


def test_part_without_code_needs_no_agent(project: Path) -> None:
    (project / "docs").mkdir()
    (project / "docs/guia.md").write_text("# Guia\n\nTexto.\n", encoding="utf-8")
    paths = ["shop", "tools", "tests"]
    module = {"name": "Código", "paths": paths, "responsibility": "Todo o código"}
    _submit(project, "estrutura", summary="Loja de exemplo.", modules=[module])
    result = status(_review(project))
    assert [p["part"] for p in result["parts"]] == ["codigo", "restante"]
    assert result["next"] == {"role": "problemas", "parts": ["codigo"]}


def test_mcp_server_reads_accents_sent_as_utf8(project: Path) -> None:
    status(_review(project))
    module = {"name": "Núcleo", "paths": ["."], "responsibility": "Coração do sistema"}
    arguments = {"role": "estrutura", "result": {"summary": "Visão geral.", "modules": [module]}}
    params = {"name": "atlas_agent_submit", "arguments": arguments}
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    done = subprocess.run(
        [sys.executable, "-c", "from codeatlas.mcp.server import main; main()", str(project)],
        input=json.dumps(request, ensure_ascii=False).encode() + b"\n",
        capture_output=True,
        env={**env, "PYTHONPATH": str(Path(__file__).parents[2] / "src")},
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _review(project).structure["modules"][0]["name"] == "Núcleo"


def test_changed_claim_does_not_inherit_the_old_verdict(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    first = _finding_id(project)
    _confirm(project, first)
    second = _finding_id(project, claim="Falha quando qty é zero.")
    assert second != first
    assert status(_review(project))["findings"]["to_verify"] == 1


def test_verifier_is_told_only_what_is_left_in_its_part(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    mine = _finding_id(project)
    other = [{"file": "shop/api.py", "quote": "return total(cart)"}]
    _finding_id(project, title="Achado de outra parte", evidence=other)
    item = {"finding": mine, "verdict": "uncertain", "reason": "Falta saber a regra."}
    assert _submit(project, "verificador", verdicts=[item])["left"] == 0


def test_deferred_finding_needs_no_improvement(project: Path) -> None:
    _submit(project, "estrutura", **STRUCTURE)
    finding = _finding_id(project)
    _confirm(project, finding)
    deferred = [{"finding": finding, "reason": "Módulo será removido."}]
    assert _submit(project, "melhorias", deferred=deferred)["left"] == 0
    result = status(_review(project))
    assert result["deferred"] == 1
    assert "Módulo será removido." in Path(result["report"]).read_text(encoding="utf-8")
