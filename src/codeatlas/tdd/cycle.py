"""Fases de um ciclo de TDD e o que cada uma exige."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any

from codeatlas.core.files import write_atomic
from codeatlas.core.targets import find_targets
from codeatlas.memory.notes import NoteStore
from codeatlas.pipeline import Context, check, run
from codeatlas.symbols.extractor import is_test_file
from codeatlas.tdd.command import Outcome, run_command

DEFAULT_TIMEOUT = 600.0
_NEXT = {
    "red": "Escreva o teste e prove que ele falha: codeatlas tdd check -- <comando do teste>",
    "baseline": "Prove que os testes atuais passam: codeatlas tdd check -- <comando dos testes>",
    "green": "Mude o codigo, sem tocar no teste, ate passar: codeatlas tdd check",
    "refactor": "Arrume o codigo se precisar (codeatlas tdd check) e termine: "
    'codeatlas tdd finish --decision "o que foi decidido e por que" -- <comando da suite>',
}
_NOT_PROOF = {
    "broken": "O teste nao chegou a rodar (erro de sintaxe, import ou preparacao): isso nao prova "
    "nada sobre o comportamento. Se a funcao ainda nao existe, crie-a vazia ou importe-a "
    "dentro do teste.",
    "empty": "O comando nao encontrou nenhum teste.",
    "timeout": "O comando passou do tempo limite e foi encerrado.",
}


class TddError(ValueError):
    """Pedido que não cabe na fase atual do ciclo."""


class Cycle:
    """O ciclo em andamento de um projeto, guardado em ``.codeatlas/tdd/current.json``."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.dir = ctx.atlas_dir / "tdd"

    # ── Comandos ─────────────────────────────────────────────────────────────

    def start(
        self,
        goal: str = "",
        targets: list[str] | None = None,
        improvement: str = "",
        refactor: bool = False,
    ) -> dict[str, Any]:
        """Abre um ciclo e devolve o que é preciso para escrever o teste."""
        if self._read("current.json"):
            raise TddError("Ja ha um ciclo em andamento: termine (finish) ou abandone (cancel).")
        self._analyze()
        plan = self._improvement(improvement) if improvement else {}
        goal = goal.strip() or plan.get("title", "")
        if not goal:
            raise TddError("Informe o objetivo da mudanca ou --improvement.")
        ids = list(dict.fromkeys(self._resolve(t) for t in (targets or plan.get("targets", []))))
        state: dict[str, Any] = {
            "goal": goal,
            "targets": ids,
            "improvement": improvement,
            "phase": "baseline" if refactor else "red",
            "started_at": _now(),
            "files": self._files(),
            "symbols": self._symbols(),
            "steps": [],
            "warnings": [],
        }
        store = NoteStore(self.ctx.atlas_dir, self.ctx.graph.nodes)
        notes = {note.id: note for target in ids for note in store.for_code(target)}
        guide: dict[str, Any] = {
            "goal": goal,
            "phase": state["phase"],
            "targets": [self._describe(target) for target in ids],
            "test_files": self._test_files(ids),
            "memory": [store.summary(note) for note in list(notes.values())[:5]],
            **{key: plan[key] for key in ("change", "tests_first", "steps") if key in plan},
            "next": _NEXT[state["phase"]],
        }
        self._write("current.json", state)
        return guide

    def check(
        self,
        command: list[str] | None = None,
        accept_test_change: str = "",
        timeout: float = DEFAULT_TIMEOUT,
    ) -> dict[str, Any]:
        """Executa o teste e avança a fase se o resultado for o que ela exige."""
        state = self._current()
        phase = state["phase"]
        if phase in ("red", "baseline"):
            if not command:
                raise TddError(f"Informe o comando do teste. {_NEXT[phase]}")
            state["command"] = command
        elif command and command != state["command"]:
            raise TddError("Use o mesmo comando que falhou antes, ou omita-o: codeatlas tdd check")

        files = self._files()
        changed_tests = _changed(state.get("proof", files), files, tests=True)
        changed_code = _changed(state.get("proof", files), files, tests=False)
        # Trocar o teste antes de mexer no código é só refazer o red.
        redo_red = phase == "green" and bool(changed_tests) and not changed_code
        if changed_tests and not redo_red:
            if not accept_test_change.strip():
                return self._refuse(
                    state,
                    f"Os testes mudaram depois da prova: {', '.join(changed_tests)}. Desfaca a "
                    "mudanca, ou explique-a com --accept-test-change.",
                )
            state["warnings"].append(
                f"Testes alterados depois da prova ({', '.join(changed_tests)}): "
                f"{accept_test_change.strip()}"
            )

        result = self._execute(state["command"], timeout)
        if result.kind in _NOT_PROOF:
            return self._refuse(state, _NOT_PROOF[result.kind], result)
        must_fail = phase == "red" or redo_red
        if must_fail and result.kind == "passed":
            return self._refuse(
                state,
                "O teste ja passa sem mudanca no codigo"
                + (f" ({', '.join(changed_tests)} mudou)" if redo_red else "")
                + ": ele nao mostra o que falta. Faca-o exigir o comportamento novo, ou use "
                "start --refactor se o comportamento nao muda.",
                result,
            )
        if not must_fail and result.kind == "failed":
            return self._refuse(state, "O teste falhou.", result)

        if must_fail and not result.recognized:
            state["warnings"].append(
                "Executor desconhecido: confira na saida se falhou pelo motivo esperado."
            )
        if phase == "green" and not must_fail and not changed_code:
            state["warnings"].append(
                "O teste passou sem que nenhum codigo do projeto mudasse: pode ser instavel ou "
                "depender do ambiente."
            )
        state["phase"] = "green" if must_fail else "refactor"
        state["proof"] = files
        self._record(state, "red" if must_fail else phase, result)
        self._write("current.json", state)
        message = "Falha comprovada." if must_fail else "Os testes passam."
        return self._answer(state, True, message, result, show_output=must_fail)

    def finish(
        self,
        command: list[str] | None = None,
        decision: str = "",
        timeout: float = DEFAULT_TIMEOUT,
    ) -> dict[str, Any]:
        """Executa o teste do ciclo e a suíte. Se passarem, encerra e registra o ciclo."""
        state = self._current()
        if state["phase"] != "refactor":
            raise TddError(f"O ciclo ainda esta em {state['phase']}. {_NEXT[state['phase']]}")
        if late := _changed(state["proof"], self._files(), tests=True):
            return self._refuse(
                state,
                f"Os testes mudaram depois da ultima prova: {', '.join(late)}. Desfaca a mudanca, "
                "ou explique-a com codeatlas tdd check --accept-test-change.",
            )
        suite = command or self._read("config.json").get("suite")
        if not suite:
            raise TddError("Informe o comando da suite: codeatlas tdd finish -- <comando>")
        for current in [state["command"]] + ([suite] if suite != state["command"] else []):
            result = self._execute(current, timeout)
            if current == suite:
                self._write("config.json", {"suite": suite})
            if result.kind != "passed":
                reason = _NOT_PROOF.get(result.kind, "Ha testes falhando; o ciclo continua aberto.")
                return self._refuse(state, reason, result)
        self._record(state, "finish", result)

        files = self._files()
        self._analyze()
        changed = [
            key for key, digest in self._symbols().items() if state["symbols"].get(key) != digest
        ]
        untested = [key for key in changed if not self._tests_of(key)]
        changed_files = _changed(state["files"], files)
        kept = ("goal", "targets", "improvement", "started_at", "command", "steps", "warnings")
        entry = {key: state[key] for key in kept}
        entry |= {"finished_at": _now(), "changed_files": changed_files, "untested": untested}
        note = self._remember(decision, state["targets"] or changed[:3]) if decision else ""
        if note:
            entry["decision"] = note
        with (self.dir / "history.jsonl").open("a", encoding="utf-8") as history:
            history.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if state["improvement"]:
            self._mark_applied(state["improvement"], entry)
        self.cancel()
        return {
            "ok": True,
            "phase": None,
            "message": "Ciclo concluido.",
            "changed_files": changed_files,
            "untested": untested,
            "warnings": state["warnings"],
            **({"decision": note} if note else {}),
        }

    def status(self) -> dict[str, Any]:
        """Fase atual e o próximo passo; ``phase`` é None sem ciclo aberto."""
        state = self._read("current.json")
        if not state:
            return {"phase": None}
        shown = {key: state[key] for key in ("phase", "goal", "targets", "warnings")}
        return {**shown, "command": state.get("command", []), "next": _NEXT[state["phase"]]}

    def cancel(self) -> None:
        """Fecha o ciclo. O código e os testes ficam como estão."""
        (self.dir / "current.json").unlink(missing_ok=True)

    # ── Execução e registro ──────────────────────────────────────────────────

    def _execute(self, command: list[str], timeout: float) -> Outcome:
        result = run_command(command, self.ctx.root, timeout)
        if result is None:
            raise TddError(f"Comando nao encontrado: {command[0]}")
        return result

    def _record(self, state: dict[str, Any], phase: str, result: Outcome) -> None:
        step = {"phase": phase, "at": _now(), "exit_code": result.exit_code}
        state["steps"].append({**step, "failed": result.failed} if result.failed else step)

    def _refuse(
        self, state: dict[str, Any], message: str, result: Outcome | None = None
    ) -> dict[str, Any]:
        """A fase não muda e nada do que foi tentado é gravado."""
        return self._answer(state, False, message, result, show_output=True)

    def _answer(
        self,
        state: dict[str, Any],
        ok: bool,
        message: str,
        result: Outcome | None,
        show_output: bool,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"ok": ok, "phase": state["phase"], "message": message}
        if ok:
            data["next"] = _NEXT[state["phase"]]
            data["warnings"] = state["warnings"]
        if result and show_output:
            data["output"] = result.output
        return data

    def _current(self) -> dict[str, Any]:
        state = self._read("current.json")
        if not state:
            raise TddError("Nenhum ciclo em andamento. Comece com codeatlas tdd start.")
        return state

    def _read(self, name: str) -> dict[str, Any]:
        try:
            data = json.loads((self.dir / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise TddError(f"{self.dir / name} esta ilegivel: {exc}") from exc
        return data if isinstance(data, dict) else {}

    def _write(self, name: str, data: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_atomic(self.dir / name, json.dumps(data, ensure_ascii=False))

    # ── Projeto ──────────────────────────────────────────────────────────────

    def _analyze(self) -> None:
        check(run(self.ctx, ["structure"]))
        self.__dict__.pop("_tests", None)

    def _files(self) -> dict[str, str]:
        """Impressão de cada arquivo do projeto, relida do disco."""
        self.ctx.__dict__.pop("index", None)
        self.ctx.__dict__.pop("sources_digest", None)
        found = {}
        for file in self.ctx.index.files:
            try:
                content = file.path.read_bytes()
            except OSError:
                continue
            found[file.rel_path.replace("\\", "/")] = hashlib.sha256(content).hexdigest()[:16]
        return found

    def _symbols(self) -> dict[str, str]:
        """Impressão de cada função e método de produção, pelas linhas do grafo atual."""
        lines: dict[str, list[str]] = {}
        found = {}
        for node in self.ctx.graph.nodes.values():
            file = (node.file_path or "").replace("\\", "/")
            if node.type.value not in ("function", "method") or is_test_file(file):
                continue
            if not node.line_start or not node.line_end or node.label.startswith("__"):
                continue
            if file not in lines:
                try:
                    text = (self.ctx.root / file).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                lines[file] = text.splitlines()
            body = "\n".join(lines[file][node.line_start - 1 : node.line_end])
            found[node.id] = hashlib.sha256(body.encode()).hexdigest()[:16]
        return found

    @cached_property
    def _tests(self) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for edge in self.ctx.graph.edges:
            if edge.type.value == "tests":
                found.setdefault(edge.target_id, []).append(edge.source_id)
        return found

    def _tests_of(self, target: str) -> list[str]:
        return sorted(set(self._tests.get(target, [])))

    def _resolve(self, target: str) -> str:
        """ID do símbolo ou caminho do arquivo, a partir de um ID, nome ou caminho."""
        found = find_targets(self.ctx.graph.nodes, target)
        if len(found) == 1:
            return found[0]
        if found:
            raise TddError(f"{target} e ambiguo. Use um destes IDs: {', '.join(found[:8])}")
        raise TddError(
            f"alvo desconhecido: {target}. Para codigo que ainda nao existe, use o arquivo onde "
            "ele vai ficar ou omita --target."
        )

    def _describe(self, target: str) -> dict[str, Any]:
        node = self.ctx.graph.nodes.get(target)
        tests = self._tests_of(target)
        place = {"file": node.file_path, "line": node.line_start} if node else {}
        return {"id": target, **place, "tests": tests[:8], "tests_total": len(tests)}

    def _test_files(self, targets: list[str]) -> list[str]:
        """Onde escrever o teste: junto dos que já cobrem o alvo, ou os vizinhos dele."""
        nodes = self.ctx.graph.nodes
        files = {(nodes[t].file_path if t in nodes else t) or "" for t in targets}
        near = [t for t in self._tests if t in nodes and nodes[t].file_path in files]
        for group in (targets, near):
            tests = {nodes[s].file_path for t in group for s in self._tests_of(t) if s in nodes}
            if found := sorted(path for path in tests if path and is_test_file(path)):
                return found[:5]
        folder = "tests/" if (self.ctx.root / "tests").is_dir() else ""
        return [
            f"{folder}test_{PurePosixPath(file).stem}.py"
            for file in sorted(files)
            if file.endswith(".py")
        ]

    # ── Agentes e memória ────────────────────────────────────────────────────

    def _improvement(self, key: str) -> dict[str, Any]:
        """Melhoria proposta pelos agentes, com os símbolos dos achados como alvos."""
        from codeatlas.agents import Review

        review = Review(self.ctx, snapshot=True)
        if key not in review.improvements:
            raise TddError(
                f"Melhoria {key} nao existe, ja foi aplicada ou perdeu a validade. "
                "Veja codeatlas agents status."
            )
        data = review.improvements[key]
        targets = []
        for finding in data["findings"]:
            for evidence in review.findings[finding]["evidence"]:
                place = review.locate(evidence)
                symbol = review.symbol_at(evidence["file"], place[0]) if place else None
                if not is_test_file(evidence["file"]):
                    targets.append(symbol["id"] if symbol else evidence["file"])
        return {**data, "targets": targets}

    def _mark_applied(self, key: str, entry: dict[str, Any]) -> None:
        from codeatlas.agents import Review

        done = {"finished_at": entry["finished_at"], "changed_files": entry["changed_files"]}
        Review(self.ctx, snapshot=True).save("applied", key, done)

    def _remember(self, decision: str, targets: list[str]) -> str:
        """Grava a decisão ligada ao que ainda existe dos alvos."""
        nodes = self.ctx.graph.nodes
        about = [t for t in targets if t in nodes or f"file:{t}" in nodes]
        return NoteStore(self.ctx.atlas_dir, nodes).add(decision, type="decision", about=about).id


def _changed(before: dict[str, str], after: dict[str, str], tests: bool | None = None) -> list[str]:
    """Arquivos criados, alterados ou apagados. ``tests`` filtra só testes ou só o resto."""
    names = sorted(n for n in before.keys() | after.keys() if before.get(n) != after.get(n))
    return [name for name in names if tests is None or _is_test(name) == tests]


def _is_test(file: str) -> bool:
    return is_test_file(file) or Path(file).name == "conftest.py"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
