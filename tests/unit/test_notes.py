"""Memória: notas ligadas ao código, com aviso quando ele muda."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.cli.main import app
from codeatlas.mcp.server import _load_state
from codeatlas.mcp.tools import AtlasState, call_tool
from codeatlas.memory.notes import NoteError, NoteStore
from codeatlas.pipeline import Context, run

SOURCE = (
    "class Cart:\n"
    "    def add(self, item: str) -> None:\n"
    "        self.items = [item]\n"
    "\n"
    "    def total(self) -> int:\n"
    "        return 0\n"
    "\n"
    "\n"
    "def checkout(cart: Cart) -> int:\n"
    "    return cart.total()\n"
)
CHECKOUT = "function:shop.py::shop.checkout"
TOTAL = "method:shop.py::shop.Cart.total"
CART = "class:shop.py::shop.Cart"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "shop.py").write_text(SOURCE, encoding="utf-8")
    run(Context(root / ".codeatlas"), ["structure"])
    return root


def _state(root: Path) -> AtlasState:
    state = _load_state(root / ".codeatlas")
    state.refresh_interval = 0
    return state


def _edit(root: Path, old: str, new: str) -> None:
    path = root / "shop.py"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def _store(state: AtlasState, content: str = "O total ignora frete de propósito.", **more) -> dict:
    params = {"type": "decision", "title": "Frete fora do total", "content": content, **more}
    return call_tool(state, "atlas_memory_store", params)


def _found(state: AtlasState, query: str = "frete") -> list[dict]:
    results = call_tool(state, "atlas_search", {"query": query})["results"]
    return [r for r in results if r["type"] == "decision"]


def _pack(state: AtlasState, node_id: str, **more) -> dict:
    return call_tool(state, "atlas_context_pack", {"node_id": node_id, **more})


# ── Validade ─────────────────────────────────────────────────────────────────


def test_note_follows_the_code_it_is_about(project: Path) -> None:
    state = _state(project)
    _store(state, about=[CHECKOUT])
    assert _found(state)[0]["status"] == "current"
    _edit(project, "class Cart:", "# comentário\nclass Cart:")  # mudou só a posição
    assert _found(state)[0]["status"] == "current"
    _edit(project, "return cart.total()", "return cart.total() + 5")
    assert _found(state)[0]["status"] == "changed"
    _edit(project, "def checkout(", "def close(")
    assert _found(state)[0]["status"] == "missing"


def test_class_note_survives_a_change_inside_a_method(project: Path) -> None:
    state = _state(project)
    _store(state, about=[CART])
    _edit(project, "return 0", "return 1")
    assert _found(state)[0]["status"] == "current"
    _edit(project, "def total(self)", "def total(self, tax: int = 0)")
    assert _found(state)[0]["status"] == "changed"


def test_confirming_a_note_makes_it_current_again(project: Path) -> None:
    state = _state(project)
    note = _store(state, about=[CHECKOUT])["node_id"]
    _edit(project, "return cart.total()", "return cart.total() + 5")
    answer = call_tool(state, "atlas_memory_update", {"note_id": note, "action": "confirm"})
    assert answer["status"] == "current"
    assert _found(_state(project))[0]["status"] == "current"


def test_note_about_code_that_is_gone_cannot_be_confirmed(project: Path) -> None:
    state = _state(project)
    note = _store(state, about=[CHECKOUT])["node_id"]
    _edit(project, "def checkout(", "def close(")
    answer = call_tool(state, "atlas_memory_update", {"note_id": note, "action": "confirm"})
    assert not answer["ok"] and "replaces" in answer["error"]


@pytest.mark.parametrize("target", ["function:shop.py::shop.nada", "../fora.py", "outro.py"])
def test_unknown_target_is_rejected_and_nothing_is_stored(project: Path, target: str) -> None:
    state = _state(project)
    answer = _store(state, about=[target])
    assert not answer["ok"] and target in answer["error"]
    assert _found(state) == []


# ── Substituir e aposentar ───────────────────────────────────────────────────


def test_replaced_note_disappears_everywhere(project: Path) -> None:
    state = _state(project)
    old = _store(state, about=[CHECKOUT])["node_id"]
    new = _store(state, "O frete agora entra no total.", about=[CHECKOUT], replaces=old)
    for current in (state, _state(project)):
        assert [r["node_id"] for r in _found(current)] == [new["node_id"]]
        assert current.graph.get_node(old) is None
    text = _pack(state, CHECKOUT)["prompt_text"]
    assert "agora entra" in text and "de propósito" not in text


def test_retired_note_needs_a_reason_and_stays_in_the_file(project: Path) -> None:
    state = _state(project)
    note = _store(state)["node_id"]
    retire = {"note_id": note, "action": "retire"}
    assert not call_tool(state, "atlas_memory_update", retire)["ok"]
    assert call_tool(state, "atlas_memory_update", {**retire, "reason": "Regra caiu."})["ok"]
    assert _found(state) == []
    assert "de propósito" in (project / ".codeatlas/notes.jsonl").read_text(encoding="utf-8")


def test_replacing_an_unknown_note_is_an_error(project: Path) -> None:
    state = _state(project)
    assert not _store(state, replaces="decision:nao-existe")["ok"]
    assert _found(state) == []


def test_same_note_twice_is_stored_once(project: Path) -> None:
    state = _state(project)
    assert _store(state)["node_id"] == _store(state)["node_id"]
    assert len(_found(state)) == 1


def test_notes_of_the_same_second_do_not_share_an_id(project: Path) -> None:
    state = _state(project)
    ids = {_store(state, f"Texto {i}")["node_id"] for i in range(5)}
    assert len(ids) == 5


def test_storing_shows_the_notes_that_may_conflict(project: Path) -> None:
    state = _state(project)
    first = _store(state, about=[CHECKOUT])
    assert "related" not in first
    second = _store(state, "O frete entra no total.", about=[CHECKOUT])
    assert [r["note_id"] for r in second["related"]] == [first["node_id"]]


# ── Entrega no pacote de contexto ────────────────────────────────────────────


@pytest.mark.parametrize("task", ["understand", "modify", "test"])
def test_context_pack_brings_the_memory_of_the_target(project: Path, task: str) -> None:
    state = _state(project)
    _store(state, about=[CHECKOUT])
    pack = _pack(state, CHECKOUT, task=task)
    assert "memory" in pack["sections"]
    assert "O total ignora frete de propósito." in pack["prompt_text"]
    assert "memory" not in _pack(state, TOTAL, task=task)["sections"]


def test_notes_of_the_class_and_file_reach_the_method(project: Path) -> None:
    state = _state(project)
    _store(state, "Nota do arquivo.", about=["shop.py"])
    _store(state, "Nota da classe.", about=[CART])
    _store(state, "Nota do método.", about=[TOTAL])
    text = _pack(state, TOTAL, budget=1500)["prompt_text"]
    places = [text.index(t) for t in ("Nota do método.", "Nota da classe.", "Nota do arquivo.")]
    assert places == sorted(places)


def test_pack_warns_that_the_code_changed_after_the_note(project: Path) -> None:
    state = _state(project)
    _store(state, about=[CHECKOUT])
    assert "mudou" not in _pack(state, CHECKOUT)["prompt_text"]
    _edit(project, "return cart.total()", "return cart.total() + 5")
    assert "o codigo mudou depois" in _pack(state, CHECKOUT)["prompt_text"]


def test_long_memory_does_not_push_the_code_out(project: Path) -> None:
    state = _state(project)
    for i in range(8):
        _store(state, f"Nota {i}. " + "detalhe longo " * 200, about=[CHECKOUT])
    pack = _pack(state, CHECKOUT, budget=400)
    assert "return cart.total()" in pack["prompt_text"]
    assert pack["tokens_used"] <= 400


# ── Compatibilidade e CLI ────────────────────────────────────────────────────


def test_notes_from_older_versions_still_work(project: Path) -> None:
    line = {"id": "decision:1", "type": "decision", "title": "Antiga", "content": "frete antigo"}
    path = project / ".codeatlas/notes.jsonl"
    path.write_text("{quebrado\n[]\n" + json.dumps(line) + "\n", encoding="utf-8")
    [found] = _found(_state(project))
    assert found["node_id"] == "decision:1" and found["status"] == "current"


def test_agents_receive_the_decisions_of_the_code_they_review(project: Path) -> None:
    from codeatlas.agents import Review, brief, submit

    _store(_state(project), about=[CHECKOUT])
    review = Review(Context(project / ".codeatlas"))
    module = {"name": "Loja", "paths": ["."], "responsibility": "Tudo"}
    submit(review, "estrutura", {"summary": "Loja.", "modules": [module]})
    [note] = brief(review, "problemas", "loja")["decisions"]
    assert note["content"] == "O total ignora frete de propósito."
    evidence = [{"file": "shop.py", "quote": "return cart.total()"}]
    finding = {"title": "Sem frete", "claim": "O total ignora o frete.", "impact": "Cobra menos."}
    finding |= {"kind": "bug", "severity": "warning", "evidence": evidence}
    assert submit(review, "problemas", {"part": "loja", "findings": [finding]})["errors"] == []
    [item] = brief(review, "verificador")["findings"]
    assert item["evidence"][0]["decisions"][0]["content"] == note["content"]


def test_cli_adds_lists_confirms_and_retires(project: Path) -> None:
    runner = CliRunner()

    def cli(*args: str) -> str:
        result = runner.invoke(app, ["memory", *args, "--path", str(project)])
        assert result.exit_code == 0, result.output
        return result.output

    note = json.loads(cli("add", "Sem frete.", "--about", CHECKOUT, "--type", "decision", "--json"))
    _edit(project, "return cart.total()", "return cart.total() + 5")
    [listed] = json.loads(cli("list", "--json"))
    assert listed["note_id"] == note["note_id"] and listed["status"] == "changed"
    cli("confirm", note["note_id"])
    assert json.loads(cli("list", "--stale", "--json")) == []
    cli("retire", note["note_id"], "--reason", "Mudou a regra")
    assert json.loads(cli("list", "--json")) == []
    bad = runner.invoke(app, ["memory", "confirm", "x", "--path", str(project)])
    assert bad.exit_code == 1


def test_store_refuses_empty_content(project: Path) -> None:
    ctx = Context(project / ".codeatlas")
    with pytest.raises(NoteError):
        NoteStore(ctx.atlas_dir, ctx.graph.nodes).add("  ")


def test_note_accepts_the_name_when_it_is_unique(project: Path) -> None:
    state = _state(project)
    _store(state, about=["checkout", "Cart.total"])
    [note] = NoteStore(state.atlas_dir, state.graph.nodes).active()
    assert [item["target"] for item in note.about] == [CHECKOUT, TOTAL]
    (project / "other.py").write_text("def checkout() -> int:\n    return 1\n", encoding="utf-8")
    answer = _store(state, "Outra nota.", about=["checkout"])
    assert not answer["ok"] and "other.checkout" in answer["error"]
