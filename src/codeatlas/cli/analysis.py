"""Comandos que analisam o projeto: run, scan, analyze, report e claude-setup.

Todos passam pelas mesmas etapas (``codeatlas.pipeline``); aqui fica só a interface.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Annotated, Any, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from codeatlas.analyzers.code_quality import Issue, Severity
from codeatlas.analyzers.comparison import at_least, markdown, new_issues
from codeatlas.cli.console import console, err_console
from codeatlas.pipeline import (
    SCAN_STAGES,
    STAGES,
    Context,
    PipelineError,
    StageResult,
    check,
    run,
)
from codeatlas.pipeline.contracts import load_issues

_STATUS = {
    "done": "[green]OK[/green]     ",
    "cached": "[dim]em dia[/dim] ",
    "kept": "[dim]mantida[/dim]",
    "failed": "[red]FALHOU[/red] ",
    "skipped": "[yellow]pulada[/yellow] ",
}
_LABELS = {
    "files": "arquivos",
    "ignored": "ignorados",
    "parsed": "relidos",
    "nodes": "nos",
    "edges": "arestas",
    "positions": "posicoes",
    "clusters": "comunidades",
    "issues": "problemas",
    "critical": "criticos",
    "warning": "avisos",
    "info": "info",
    "token_reduction_pct": "% de reducao de tokens",
    "ai_readiness": "de AI Readiness",
    "tech_debt": "de Tech-Debt",
}


# ---------------------------------------------------------------------------
# Apoio
# ---------------------------------------------------------------------------


def _project_dir(path: Optional[Path]) -> Path:
    root = (path or Path.cwd()).resolve()
    if not root.is_dir():
        err_console.print(f"Diretorio nao encontrado: {root}")
        raise typer.Exit(1)
    return root


def _print_result(result: StageResult) -> None:
    """Uma linha por etapa: situação, nome e números."""
    numbers = " · ".join(
        f"[bold]{result.details[key]}[/bold] {label}"
        for key, label in _LABELS.items()
        if key in result.details and not (key == "parsed" and result.status == "cached")
    )
    text = escape(result.error) if result.error else numbers
    console.print(f"  {_STATUS[result.status]} [bold]{result.stage:<10}[/bold] {text}")


def _run_with_progress(ctx: Context, names: tuple[str, ...], **options: Any) -> list[StageResult]:
    with console.status("", spinner="dots") as status:
        return run(
            ctx,
            names,
            on_start=lambda stage: status.update(f"[cyan]{stage.summary}...[/cyan]"),
            on_done=_print_result,
            **options,
        )


def _check_or_exit(results: list[StageResult], optional: bool = True) -> dict[str, StageResult]:
    """Resultados por etapa; encerra com código 1 se uma etapa necessária falhou."""
    try:
        check(results, optional)
    except PipelineError as exc:
        err_console.print(escape(str(exc)))
        raise typer.Exit(1) from exc
    return {result.stage: result for result in results}


def ensure_graph(project_path: Path, needed: str = "graph.json", out: Console = console) -> None:
    """Analisa o projeto se ``needed`` ainda não existir. ``out`` recebe as mensagens."""
    atlas_dir = project_path / ".codeatlas"
    if (atlas_dir / needed).exists():
        return
    out.print("[dim]Grafo nao encontrado — executando scan automatico...[/dim]")
    details = _check_or_exit(run(Context(atlas_dir), SCAN_STAGES))["structure"].details
    out.print(f"[green]OK[/green] {details['nodes']} nos · {details['edges']} arestas")


def _open(path: Path) -> None:
    import webbrowser

    webbrowser.open(path.as_uri())


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def run_stages(
    stages: Annotated[
        Optional[list[str]], typer.Argument(help="Etapas a executar. Sem nenhuma, lista todas.")
    ] = None,
    path: Annotated[Optional[Path], typer.Option("--path", help="Diretorio do projeto.")] = None,
    project_id: Annotated[Optional[str], typer.Option("--project", "-p")] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Refaz as etapas pedidas mesmo em dia.")
    ] = False,
    snapshot: Annotated[
        bool, typer.Option("--snapshot", help="Usa o graph.json atual, sem reler o codigo.")
    ] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Saida JSON.")] = False,
) -> None:
    """Executa etapas da analise e so o que elas precisam. Sem argumentos, lista as etapas."""
    if not stages:
        _list_stages(output_json)
        return
    if unknown := [name for name in stages if name not in STAGES]:
        raise typer.BadParameter(
            f"etapa desconhecida: {', '.join(unknown)}. Etapas: {', '.join(STAGES)}"
        )
    ctx = Context(_project_dir(path) / ".codeatlas", project_id=project_id)
    options: dict[str, Any] = {"force": force, "snapshot": snapshot}
    if output_json:
        results = run(ctx, stages, **options)
        typer.echo(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        results = _run_with_progress(ctx, tuple(stages), **options)
    if not all(result.ok for result in results):
        raise typer.Exit(1)


def _list_stages(output_json: bool) -> None:
    if output_json:
        contracts = [stage.to_dict() for stage in STAGES.values()]
        typer.echo(json.dumps(contracts, ensure_ascii=False, indent=2))
        return
    table = Table(title="Etapas da analise")
    for column in ("Etapa", "O que faz", "Depende de", "Gera"):
        table.add_column(column)
    for stage in STAGES.values():
        table.add_row(
            stage.name, stage.summary, ", ".join(stage.requires), "\n".join(stage.outputs)
        )
    console.print(table)


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


def scan(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio a escanear.")] = None,
    project_id: Annotated[Optional[str], typer.Option("--project", "-p")] = None,
    watch: Annotated[bool, typer.Option("--watch", "-w", help="Modo live.")] = False,
    no_export: Annotated[
        bool, typer.Option("--no-export", help="Atualiza so o grafo e o banco.")
    ] = False,
    full: Annotated[bool, typer.Option("--full", help="Refaz tudo, sem usar o cache.")] = False,
) -> None:
    """Escaneia projeto e gera/atualiza o grafo, refazendo so o que mudou."""
    from codeatlas.graph.incremental import AnalysisCache

    root = _project_dir(path)
    atlas_dir = root / ".codeatlas"
    console.print(f"[cyan]->[/cyan] Escaneando [bold]{root}[/bold]...")
    started = time.time()
    ctx = Context(atlas_dir, project_id, cache=AnalysisCache(atlas_dir) if full else None)
    names = ("structure", "database") if no_export else SCAN_STAGES
    results = _run_with_progress(ctx, names, force=full)
    details = _check_or_exit(results)["structure"].details

    if all(result.status == "cached" for result in results):
        console.print("[green]OK[/green] Nada mudou desde a última análise.")
    else:
        by_type = sorted(details["nodes_by_type"].items(), key=lambda item: -item[1])[:8]
        console.print(
            Panel(
                f"[green]OK[/green] Scan concluido em {time.time() - started:.1f}s\n\n"
                f"  [cyan]Nos:[/cyan]    {details['nodes']}\n"
                f"  [green]Arestas:[/green] {details['edges']}\n\n"
                + "\n".join(f"  {name}: {count}" for name, count in by_type),
                title=f"Code Atlas - {ctx.name}",
                border_style="green",
            )
        )
    if watch:
        console.print("[dim]Modo --watch ainda nao implementado.[/dim]")


# ---------------------------------------------------------------------------
# analyze
# ---------------------------------------------------------------------------


def analyze(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
    port: Annotated[int, typer.Option("--port", "-P", help="Porta do servidor.")] = 3000,
    host: Annotated[str, typer.Option("--host", "-H", help="Host do servidor.")] = "127.0.0.1",
    no_serve: Annotated[bool, typer.Option("--no-serve", help="Nao inicia servidor web.")] = False,
    no_open: Annotated[
        bool, typer.Option("--no-open", help="Nao abre browser automaticamente.")
    ] = False,
) -> None:
    """
    Pipeline completo: todas as etapas + visualizacao (offline).

    Escaneia o projeto, detecta comunidades, analisa qualidade do codigo,
    gera um relatorio HTML standalone e inicia o servidor de visualizacao.
    Tudo funciona offline apos a instalacao.
    """
    root = _project_dir(path)
    console.rule("[bold cyan]Code Atlas[/bold cyan]")
    console.print(f"\n  [dim]Projeto:[/dim] [bold]{root.name}[/bold]  [dim]({root})[/dim]\n")
    started = time.time()
    ctx = Context(root / ".codeatlas")
    results = _check_or_exit(_run_with_progress(ctx, tuple(STAGES)))
    report_path = ctx.atlas_dir / "report.html"
    url = f"http://{host}:{port}"
    console.print("")
    console.print(
        Panel(
            f"[green]Pipeline concluido em {time.time() - started:.1f}s[/green]\n\n"
            + _summary(results)
            + (
                f"  [bold]Relatorio HTML:[/bold] {report_path}\n\n"
                f"Para visualizar: [cyan]codeatlas serve {root}[/cyan]"
                if no_serve
                else f"  [bold]Grafo:[/bold]     [cyan]{url}[/cyan]\n"
                f"  [bold]Relatorio:[/bold] [cyan]{url}/api/report[/cyan]\n"
                f"  [bold]HTML local:[/bold] {report_path}\n\n"
                f"Pressione [bold]Ctrl+C[/bold] para encerrar."
            ),
            title=f"[bold]Code Atlas — {ctx.name}[/bold]",
            border_style="green",
        )
    )
    if not no_serve:
        launch_server(ctx.atlas_dir, host, port, open_browser=not no_open)
    elif not no_open:
        _open(report_path)


def _summary(results: dict[str, StageResult]) -> str:
    graph, quality = results["structure"].details, results["quality"].details
    metrics = results["metrics"].details
    return (
        f"  [cyan]Nos:[/cyan]      {graph['nodes']}\n"
        f"  [cyan]Arestas:[/cyan]  {graph['edges']}\n"
        f"  [cyan]Clusters:[/cyan] {results['clusters'].details['clusters']}\n"
        f"  [cyan]Issues:[/cyan]   {quality['issues']}  "
        f"([red]{quality['critical']} crit[/red]  "
        f"[yellow]{quality['warning']} warn[/yellow]  "
        f"[blue]{quality['info']} info[/blue])\n\n"
        f"  [magenta]Reducao de tokens:[/magenta] {metrics['token_reduction_pct']:.0f}%\n"
        f"  [magenta]AI Readiness:[/magenta]      {metrics['ai_readiness']}/100\n"
        f"  [magenta]Tech-Debt:[/magenta]         {metrics['tech_debt']}/100\n\n"
    )


def launch_server(atlas_dir: Path, host: str, port: int, open_browser: bool) -> None:
    """Inicia o visualizador e, se pedido, abre o browser logo depois."""
    import threading
    import webbrowser

    import uvicorn

    from codeatlas.visual.api import create_app

    try:
        fast_app = create_app(atlas_dir)
    except FileNotFoundError as exc:
        err_console.print(str(exc))
        raise typer.Exit(1) from exc
    if open_browser:
        timer = threading.Timer(1.2, webbrowser.open, args=[f"http://{host}:{port}"])
        timer.daemon = True
        timer.start()
    uvicorn.run(fast_app, host=host, port=port, log_level="warning")


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def check_quality(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
    against: Annotated[
        Optional[Path],
        typer.Option("--against", help="Outra copia do projeto: so conta o que ela nao tem."),
    ] = None,
    fail_on: Annotated[
        Severity, typer.Option("--fail-on", help="Gravidade minima que reprova.")
    ] = Severity.CRITICAL,
    summary: Annotated[
        Optional[Path], typer.Option("--summary", help="Acrescenta um resumo Markdown ao arquivo.")
    ] = None,
) -> None:
    """Reprova (codigo 1) se a analise estatica achar problemas graves. Feito para o CI."""
    issues, metrics = _measure(_project_dir(path))
    base = _measure(_project_dir(against))[0] if against else []
    new = new_issues(issues, base)
    blocking = at_least(new, fail_on)
    if summary:
        with summary.open("a", encoding="utf-8") as out:
            out.write(markdown(issues, new, blocking, metrics))
    for issue in blocking:
        console.print(f"  {issue.rule_id} {escape(issue.title)} — {escape(issue.file_path)}")
    label = "problemas novos" if against else "problemas"
    console.print(f"{len(blocking)} {label} de gravidade {fail_on.value} ou maior.")
    if blocking:
        raise typer.Exit(1)


def _measure(root: Path) -> tuple[list[Issue], dict[str, Any]]:
    ctx = Context(root / ".codeatlas")
    results = _check_or_exit(run(ctx, ("quality", "metrics")), optional=False)
    return load_issues(ctx.atlas_dir), results["metrics"].details


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def report(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
    output: Annotated[
        Optional[Path], typer.Option("--output", "-o", help="Caminho de saida do HTML.")
    ] = None,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Abre relatorio no browser.")
    ] = True,
) -> None:
    """Gera relatorio de qualidade de codigo como HTML standalone (sem servidor)."""
    root = _project_dir(path)
    ctx = Context(root / ".codeatlas")
    has_graph = (ctx.atlas_dir / "graph.json").exists()
    results = _check_or_exit(_run_with_progress(ctx, ("report",), snapshot=has_graph))

    out_path = ctx.atlas_dir / "report.html"
    if output and output.resolve() != out_path:
        shutil.copy2(out_path, output)
        out_path = output.resolve()
    found = results["quality"].details
    console.print(
        Panel(
            f"[green]OK[/green] Relatorio gerado!\n\n"
            f"  [red]Criticos:[/red]  {found['critical']}\n"
            f"  [yellow]Avisos:[/yellow]    {found['warning']}\n"
            f"  [blue]Info:[/blue]      {found['info']}\n"
            f"  [bold]Total:[/bold]     {found['issues']}\n\n"
            f"  [dim]{out_path}[/dim]",
            title=f"Code Atlas — Qualidade ({ctx.name})",
            border_style="cyan",
        )
    )
    if open_browser:
        _open(out_path)


# ---------------------------------------------------------------------------
# claude-setup
# ---------------------------------------------------------------------------


def claude_setup(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
) -> None:
    """
    Gera .mcp.json + CLAUDE.md para facilitar refatoracao/correcao via Claude Code.

    Registra o servidor MCP do Code Atlas (.mcp.json, mesclado se ja existir) e escreve
    um digest enxuto em .codeatlas/CLAUDE.md (arquitetura, indicadores, hotspots, workflow
    e instrucoes de re-scan). Cria um CLAUDE.md ponteiro na raiz apenas se nao existir.
    """
    ctx = Context(_project_dir(path) / ".codeatlas")
    has_graph = (ctx.atlas_dir / "graph.json").exists()
    results = _run_with_progress(ctx, ("context",), force=True, snapshot=has_graph)
    done = _check_or_exit(results, optional=False)["context"].details

    root_hint = ""
    if done["root_action"] == "exists-manual":
        root_hint = (
            "\n\n[yellow]![/yellow] Ja existe um CLAUDE.md na raiz — preservado.\n"
            "  Adicione esta linha a ele para importar o digest:\n"
            "  [cyan]@.codeatlas/CLAUDE.md[/cyan]"
        )
    console.print(
        Panel(
            f"[green]OK[/green] Integracao com Claude Code pronta!\n\n"
            f"  [bold].mcp.json:[/bold]   {done['mcp_json']}  [dim]({done['mcp_action']})[/dim]\n"
            f"  [bold]Digest:[/bold]      {done['digest']}\n"
            f"  [bold]CLAUDE.md:[/bold]   {done['root_claude_md']}  "
            f"[dim]({done['root_action']})[/dim]\n\n"
            f"Abra o projeto no [cyan]Claude Code[/cyan]: o servidor MCP 'codeatlas' e o\n"
            f"contexto sao carregados automaticamente. Reinicie a sessao se ja estiver aberta."
            + root_hint,
            title="Code Atlas — Claude Code Setup",
            border_style="green",
        )
    )
