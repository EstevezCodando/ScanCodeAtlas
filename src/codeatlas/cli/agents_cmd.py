"""Subcomandos ``codeatlas agents``: revisão do projeto dividida entre agentes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, Any, NoReturn, Optional

import typer
from rich.markup import escape

from codeatlas.agents import ROLES, Review, ReviewError, brief, install, status, submit
from codeatlas.cli.console import console, err_console
from codeatlas.pipeline import Context, PipelineError

agents_app = typer.Typer(
    help="Revisao por agentes: estrutura, problemas, verificador e melhorias.",
    no_args_is_help=True,
)
_ACTIONS = {
    "created": "[green]criado[/green]",
    "updated": "[green]atualizado[/green]",
    "unchanged": "[dim]em dia[/dim]",
    "preserved": "[yellow]mantido (voce editou; use --force para trocar)[/yellow]",
}

PathOpt = Annotated[Optional[Path], typer.Option("--path", help="Diretorio do projeto.")]
RoleArg = Annotated[str, typer.Argument(help=", ".join(ROLES))]


def _root(path: Optional[Path]) -> Path:
    root = (path or Path.cwd()).resolve()
    if not root.is_dir():
        _fail(f"Diretorio nao encontrado: {root}")
    return root


def _review(path: Optional[Path]) -> Review:
    try:
        return Review(Context(_root(path) / ".codeatlas"))
    except PipelineError as exc:
        _fail(str(exc))


def _fail(message: str) -> NoReturn:
    err_console.print(escape(message))
    raise typer.Exit(1)


def _print_json(data: Any) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


@agents_app.command("install")
def install_cmd(
    path: PathOpt = None,
    force: Annotated[
        bool, typer.Option("--force", help="Troca tambem os arquivos que voce editou.")
    ] = False,
) -> None:
    """Grava os agentes e os comandos /codeatlas-revisar e /codeatlas-tdd em .claude/, para o Claude Code."""
    root = _root(path)
    for target, action in install(root, force).items():
        console.print(f"  {target}  {_ACTIONS[action]}")
    console.print(
        "\nNo Claude Code, reinicie a sessao e use [cyan]/codeatlas-revisar[/cyan] ou [cyan]/codeatlas-tdd[/cyan]."
    )
    if not (root / ".mcp.json").exists():
        console.print(
            "Os agentes usam o servidor MCP. Configure com [cyan]codeatlas claude-setup[/cyan]."
        )


@agents_app.command("brief")
def brief_cmd(
    role: RoleArg,
    part: Annotated[Optional[str], typer.Option("--part", help="Parte do projeto.")] = None,
    path: PathOpt = None,
) -> None:
    """Mostra, em JSON, o que o agente precisa ler e o formato da resposta."""
    try:
        _print_json(brief(_review(path), role, part))
    except ReviewError as exc:
        _fail(str(exc))


@agents_app.command("submit")
def submit_cmd(
    role: RoleArg,
    source: Annotated[str, typer.Argument(help="Arquivo JSON, ou - para a entrada padrao.")],
    path: PathOpt = None,
) -> None:
    """Confere e grava a resposta de um agente. Codigo 1 se algum item foi recusado."""
    try:
        raw = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
        data = json.loads(raw.decode("utf-8-sig"))
        result = submit(_review(path), role, data)
    except (OSError, ValueError) as exc:  # inclui JSON inválido e ReviewError
        _fail(str(exc))
    _print_json(result)
    if result["errors"]:
        raise typer.Exit(1)


@agents_app.command("status")
def status_cmd(
    path: PathOpt = None,
    output_json: Annotated[bool, typer.Option("--json", help="Saida JSON.")] = False,
) -> None:
    """Mostra o andamento, atualiza o relatorio e diz qual agente vem a seguir."""
    data = status(_review(path))
    if output_json:
        _print_json(data)
        return
    for part in data["parts"]:
        mark = "[green]OK[/green]" if part["reviewed"] else "[yellow]--[/yellow]"
        console.print(
            f"  {mark} [bold]{part['part']}[/bold]  {part['files']} arquivos · "
            f"{part['open_candidates']} candidatos a triar"
        )
    found = data["findings"]
    console.print(
        f"\n  Achados: {found['confirmed']} confirmados · {found['refuted']} descartados · "
        f"{found['uncertain']} sem conclusao · {found['to_verify']} a verificar · "
        f"{found['outdated']} desatualizados\n  Melhorias: {data['improvements']} a aplicar · {data['applied']} aplicadas"
    )
    step = data["next"]
    text = f"{step['role']} {' '.join(step.get('parts', []))}" if step else "nada; revisao completa"
    console.print(f"  Proximo: [cyan]{text}[/cyan]\n  Relatorio: {data['report']}")
