"""Subcomandos ``codeatlas tdd``: ciclo de TDD com prova de cada passo."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Optional

import typer
from rich.markup import escape

from codeatlas.cli.console import console, err_console
from codeatlas.memory.notes import NoteError
from codeatlas.pipeline import Context, PipelineError
from codeatlas.tdd import Cycle, TddError
from codeatlas.tdd.cycle import DEFAULT_TIMEOUT

tdd_app = typer.Typer(
    help="TDD guiado: prova que o teste falha antes e passa depois.", no_args_is_help=True
)
PathOpt = Annotated[Optional[Path], typer.Option("--path", help="Diretorio do projeto.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Saida JSON.")]
TimeoutOpt = Annotated[float, typer.Option("--timeout", help="Limite do comando, em segundos.")]


def _run(
    path: Optional[Path], output_json: bool, action: Callable[[Cycle], dict[str, Any]]
) -> dict[str, Any]:
    """Executa um passo do ciclo e mostra a resposta. Código 1 se ele foi recusado."""
    root = (path or Path.cwd()).resolve()
    try:
        if not root.is_dir():
            raise TddError(f"Diretorio nao encontrado: {root}")
        data = action(Cycle(Context(root / ".codeatlas")))
    except (TddError, NoteError, PipelineError) as exc:
        err_console.print(escape(str(exc)))
        raise typer.Exit(1) from exc
    if output_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        _print(data)
    if data.get("ok") is False:
        raise typer.Exit(1)
    return data


def _print(data: dict[str, Any]) -> None:
    if "ok" in data:
        mark = "[green]OK[/green]" if data["ok"] else "[red]RECUSADO[/red]"
        console.print(f"{mark} {escape(data['message'])}")
    elif data["phase"] is None:
        console.print("Nenhum ciclo em andamento.")
    if data.get("goal"):
        console.print(f"[bold]{escape(data['goal'])}[/bold]")
    if data["phase"]:
        console.print(f"Fase: [cyan]{data['phase']}[/cyan]")
    for target in data.get("targets", []):
        if isinstance(target, dict):
            tests = f"{target['tests_total']} testes" if target["tests"] else "sem teste no mapa"
            console.print(f"  alvo: {escape(target['id'])} ({tests})")
    for key, label in (
        ("test_files", "Escreva o teste em"),
        ("tests_first", "Testes sugeridos"),
        ("steps", "Passos"),
        ("changed_files", "Arquivos alterados"),
        ("untested", "Alterados sem teste no mapa"),
        ("warnings", "Avisos"),
    ):
        if data.get(key):
            console.print(f"{label}:\n" + escape("\n".join(f"  - {item}" for item in data[key])))
    for note in data.get("memory", []):
        console.print(escape(f"Memoria ({note['status']}): {note['content']}"))
    if data.get("output"):
        console.print(escape(data["output"]))
    if data.get("next"):
        console.print(f"Proximo: {escape(data['next'])}")


@tdd_app.command("start")
def start_cmd(
    goal: Annotated[str, typer.Argument(help="Comportamento que a mudanca traz.")] = "",
    target: Annotated[
        Optional[list[str]],
        typer.Option("--target", "-t", help="Nome ou ID do simbolo, ou arquivo. Pode repetir."),
    ] = None,
    improvement: Annotated[
        str, typer.Option("--improvement", help="ID de uma melhoria dos agentes de revisao.")
    ] = "",
    refactor: Annotated[
        bool, typer.Option("--refactor", help="O comportamento nao muda: comeca com testes ok.")
    ] = False,
    path: PathOpt = None,
    output_json: JsonOpt = False,
) -> None:
    """Abre um ciclo e mostra testes existentes, memoria e onde escrever o teste."""
    _run(path, output_json, lambda cycle: cycle.start(goal, target, improvement, refactor))


@tdd_app.command("check")
def check_cmd(
    command: Annotated[
        Optional[list[str]], typer.Argument(help="Comando do teste, depois de --.")
    ] = None,
    accept_test_change: Annotated[
        str, typer.Option("--accept-test-change", help="Por que o teste mudou depois da prova.")
    ] = "",
    timeout: TimeoutOpt = DEFAULT_TIMEOUT,
    path: PathOpt = None,
    output_json: JsonOpt = False,
) -> None:
    """Executa o teste e avanca se ele falhou (red) ou passou (green) como deveria."""
    _run(path, output_json, lambda cycle: cycle.check(command, accept_test_change, timeout))


@tdd_app.command("finish")
def finish_cmd(
    command: Annotated[
        Optional[list[str]],
        typer.Argument(help="Comando da suite inteira, depois de --. Fica lembrado."),
    ] = None,
    decision: Annotated[
        str, typer.Option("--decision", help="Decisao a guardar na memoria, com o motivo.")
    ] = "",
    timeout: TimeoutOpt = DEFAULT_TIMEOUT,
    path: PathOpt = None,
    output_json: JsonOpt = False,
) -> None:
    """Executa a suite e encerra o ciclo, apontando o que mudou sem teste."""
    _run(path, output_json, lambda cycle: cycle.finish(command, decision, timeout))


@tdd_app.command("status")
def status_cmd(path: PathOpt = None, output_json: JsonOpt = False) -> None:
    """Mostra a fase atual e o proximo passo."""
    _run(path, output_json, lambda cycle: cycle.status())


@tdd_app.command("cancel")
def cancel_cmd(path: PathOpt = None) -> None:
    """Abandona o ciclo. Codigo e testes ficam como estao."""

    def cancel(cycle: Cycle) -> dict[str, Any]:
        cycle.cancel()
        return cycle.status()

    _run(path, False, cancel)
