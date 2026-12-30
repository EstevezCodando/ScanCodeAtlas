"""Subcomandos ``codeatlas memory``: decisões e notas ligadas ao código."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Optional

import typer
from rich.markup import escape

from codeatlas.cli.console import console, err_console
from codeatlas.memory.notes import NOTE_TYPES, Note, NoteError, NoteStore
from codeatlas.pipeline import Context, PipelineError, check, run

memory_app = typer.Typer(
    help="Memoria do projeto: decisoes e notas ligadas ao codigo.", no_args_is_help=True
)
_STATUS = {
    "current": "[green]atual[/green]",
    "changed": "[yellow]o codigo mudou depois[/yellow]",
    "missing": "[red]o codigo nao existe mais[/red]",
}
PathOpt = Annotated[Optional[Path], typer.Option("--path", help="Diretorio do projeto.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Saida JSON.")]


def _with_store(path: Optional[Path], action: Callable[[NoteStore], Any]) -> Any:
    """Executa ``action`` com a memória do projeto; erro de uso encerra com código 1."""
    ctx = Context((path or Path.cwd()).resolve() / ".codeatlas")
    try:
        if not ctx.root.is_dir():
            raise NoteError(f"Diretorio nao encontrado: {ctx.root}")
        check(run(ctx, ["structure"]))
        return action(NoteStore(ctx.atlas_dir, ctx.graph.nodes))
    except (NoteError, PipelineError) as exc:
        err_console.print(escape(str(exc)))
        raise typer.Exit(1) from exc


def _print(notes: list[dict[str, Any]]) -> None:
    for note in notes:
        about = f"\n    sobre: {', '.join(note['about'])}" if "about" in note else ""
        console.print(
            f"[bold]{escape(note['title'])}[/bold] ({note['type']}, {_STATUS[note['status']]})\n"
            f"    {escape(note['content'])}{escape(about)}\n    [dim]{escape(note['note_id'])}[/dim]"
        )


@memory_app.command("add")
def add_cmd(
    content: Annotated[str, typer.Argument(help="O que foi decidido e por que.")],
    title: Annotated[str, typer.Option("--title")] = "",
    type: Annotated[str, typer.Option("--type", help=", ".join(NOTE_TYPES))] = "decision",
    about: Annotated[
        Optional[list[str]],
        typer.Option("--about", help="Nome ou ID do simbolo, ou arquivo. Pode repetir."),
    ] = None,
    replaces: Annotated[str, typer.Option("--replaces", help="ID da nota substituida.")] = "",
    path: PathOpt = None,
    output_json: JsonOpt = False,
) -> None:
    """Grava uma decisao ou nota. Ligada ao codigo, ela avisa quando ele muda."""

    def add(store: NoteStore) -> dict[str, Any]:
        return store.summary(store.add(content, title, type, (), about or (), replaces))

    note = _with_store(path, add)
    if output_json:
        typer.echo(json.dumps(note, ensure_ascii=False, indent=2))
    else:
        _print([note])


@memory_app.command("list")
def list_cmd(
    stale: Annotated[
        bool, typer.Option("--stale", help="So as que precisam de revisao: o codigo mudou.")
    ] = False,
    path: PathOpt = None,
    output_json: JsonOpt = False,
) -> None:
    """Lista a memoria ativa e se ela ainda corresponde ao codigo."""
    notes = _with_store(path, lambda store: [store.summary(note) for note in store.active()])
    if stale:
        notes = [note for note in notes if note["status"] != "current"]
    if output_json:
        typer.echo(json.dumps(notes, ensure_ascii=False, indent=2))
    elif notes:
        _print(notes)
    else:
        console.print("[dim]Nenhuma nota.[/dim]")


@memory_app.command("confirm")
def confirm_cmd(note_id: Annotated[str, typer.Argument()], path: PathOpt = None) -> None:
    """Declara que a nota continua valendo para o codigo como esta agora."""
    note: Note = _with_store(path, lambda store: store.confirm(note_id))
    console.print(f"[green]OK[/green] Nota confirmada: {escape(note.title)}")


@memory_app.command("retire")
def retire_cmd(
    note_id: Annotated[str, typer.Argument()],
    reason: Annotated[str, typer.Option("--reason", help="Por que deixou de valer.")],
    path: PathOpt = None,
) -> None:
    """Tira a nota das consultas. Ela continua no arquivo, com o motivo."""
    note: Note = _with_store(path, lambda store: store.retire(note_id, reason))
    console.print(f"[green]OK[/green] Nota aposentada: {escape(note.title)}")
