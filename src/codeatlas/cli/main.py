"""
CLI principal do Code Atlas.

Comandos:
    codeatlas init          - inicializa o atlas no projeto atual
    codeatlas scan [path]   - escaneia projeto e gera grafo
    codeatlas run <etapa>   - executa etapas da analise separadamente
    codeatlas query <term>  - busca no por nome/semantica
    codeatlas context <id>  - exibe ContextPackage de um no
    codeatlas projects      - lista projetos indexados
    codeatlas stats         - exibe estatisticas do grafo atual
    codeatlas serve         - inicia servidor web (Fase 4)
    codeatlas brain         - gerencia Segundo Cerebro
    codeatlas mcp           - gerencia servidor MCP
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.tree import Tree

from codeatlas import __version__
from codeatlas.cli import analysis
from codeatlas.cli.console import console, err_console
from codeatlas.core.install import install_hint
from codeatlas.core.models import EdgeType, Graph
from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.pipeline.context import prepare_atlas, project_id_from_path

app = typer.Typer(
    name="codeatlas",
    help="Code Atlas -- Second Brain para codigo, estudos e interacoes.",
    add_completion=False,
    rich_markup_mode="rich",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_db_path() -> Path:
    """Localiza atlas.db: primeiro no diretório corrente, depois em ~/.codeatlas/."""
    local = Path.cwd() / ".codeatlas" / "atlas.db"
    if local.exists():
        return local
    return Path.home() / ".codeatlas" / "atlas.db"


# ---------------------------------------------------------------------------
# Comando: version / entry
# ---------------------------------------------------------------------------


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: Annotated[bool, typer.Option("--version", "-v", help="Exibe versao.")] = False,
) -> None:
    """Code Atlas -- [bold cyan]Second Brain[/bold cyan] para codigo, estudos e interacoes."""
    if version:
        console.print(f"[bold]Code Atlas[/bold] v{__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        raw = Prompt.ask(
            "\n  [bold]Diretorio do projeto[/bold]", default=str(Path.cwd()), console=console
        )
        analysis.analyze(Path(raw.strip()))


app.command("run")(analysis.run_stages)
app.command()(analysis.scan)
app.command()(analysis.analyze)
app.command()(analysis.report)
app.command("check")(analysis.check_quality)
app.command("claude-setup")(analysis.claude_setup)


# ---------------------------------------------------------------------------
# Comando: init
# ---------------------------------------------------------------------------


@app.command()
def init(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
    name: Annotated[Optional[str], typer.Option("--name", "-n", help="Nome do projeto.")] = None,
    description: Annotated[str, typer.Option("--desc", "-d", help="Descricao.")] = "",
) -> None:
    """Inicializa o Code Atlas no projeto atual."""
    project_path = (path or Path.cwd()).resolve()

    if not project_path.exists():
        err_console.print(f"Caminho nao encontrado: {project_path}")
        raise typer.Exit(1)

    atlas_dir = project_path / ".codeatlas"
    atlas_dir.mkdir(exist_ok=True)

    db_path = atlas_dir / "atlas.db"
    project_id = project_id_from_path(project_path)
    project_name = name or project_path.name

    with SQLiteBackend(db_path) as backend:
        existing = backend.load_graph(project_id)
        if existing:
            console.print(
                f"[yellow]![/yellow] Atlas ja inicializado: [bold]{existing.name}[/bold] "
                f"({existing.stats['total_nodes']} nos)"
            )
            raise typer.Exit(0)

        graph = Graph(
            project_id=project_id,
            name=project_name,
            description=description,
        )
        backend.save_graph_meta(graph)

    prepare_atlas(atlas_dir)

    console.print(
        Panel(
            f"[green]OK[/green] Atlas inicializado!\n\n"
            f"  [bold]Projeto:[/bold] {project_name}\n"
            f"  [bold]ID:[/bold]      {project_id}\n"
            f"  [bold]DB:[/bold]      {db_path}\n\n"
            f"Proximo passo: [cyan]codeatlas scan {project_path}[/cyan]",
            title="Code Atlas - Init",
            border_style="green",
        )
    )


# ---------------------------------------------------------------------------
# Comando: query
# ---------------------------------------------------------------------------


@app.command()
def query(
    term: Annotated[str, typer.Argument(help="Termo de busca.")],
    path: Annotated[Optional[Path], typer.Option("--path", "-p")] = None,
    limit: Annotated[int, typer.Option("--limit", "-l")] = 20,
    node_type: Annotated[Optional[str], typer.Option("--type", "-t")] = None,
    output_json: Annotated[bool, typer.Option("--json", help="Saida JSON.")] = False,
) -> None:
    """Busca nos no grafo por nome, docstring ou assinatura."""
    project_path = (path or Path.cwd()).resolve()
    db_path = project_path / ".codeatlas" / "atlas.db"

    if not db_path.exists():
        db_path = Path.home() / ".codeatlas" / "atlas.db"
        if not db_path.exists():
            err_console.print("Nenhum atlas encontrado. Execute: codeatlas init")
            raise typer.Exit(1)

    pid = project_id_from_path(project_path)

    with SQLiteBackend(db_path) as backend:
        from codeatlas.core.models import NodeType as NT

        nt = NT(node_type) if node_type else None
        results = backend.search_nodes(pid, term, limit=limit, node_type=nt)

    if output_json:
        console.print(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
        return

    if not results:
        console.print(f"[dim]Nenhum resultado para[/dim] [bold]{term!r}[/bold]")
        return

    table = Table(title=f"Resultados para '{term}'", show_lines=True)
    table.add_column("Tipo", style="cyan", width=14)
    table.add_column("Label", style="bold")
    table.add_column("Arquivo", style="dim")
    table.add_column("Linha", justify="right", style="dim", width=8)
    table.add_column("ID", style="dim")

    for node in results:
        file_display = node.file_path or ""
        if len(file_display) > 50:
            file_display = "..." + file_display[-47:]
        table.add_row(
            node.type.value,
            node.label,
            file_display,
            str(node.line_start) if node.line_start else "",
            node.short_id,
        )

    console.print(table)


# ---------------------------------------------------------------------------
# Comando: context
# ---------------------------------------------------------------------------


@app.command()
def context(
    node_id: Annotated[str, typer.Argument(help="ID do no.")],
    path: Annotated[Optional[Path], typer.Option("--path", "-p")] = None,
    output_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Exibe o ContextPackage estruturado de um no."""
    project_path = (path or Path.cwd()).resolve()
    db_path = project_path / ".codeatlas" / "atlas.db"

    if not db_path.exists():
        db_path = Path.home() / ".codeatlas" / "atlas.db"

    pid = project_id_from_path(project_path)

    with SQLiteBackend(db_path) as backend:
        node = backend.get_node(pid, node_id)
        if not node:
            err_console.print(f"No nao encontrado: {node_id!r}")
            raise typer.Exit(1)

        incoming = backend.get_edges(pid, target_id=node_id)
        outgoing = backend.get_edges(pid, source_id=node_id)
    callers = [e for e in incoming if e.type == EdgeType.CALLS]
    callees = [e for e in outgoing if e.type == EdgeType.CALLS]
    others = [(e.type.value, e.source_id) for e in incoming if e.type != EdgeType.CALLS]
    others += [(e.type.value, e.target_id) for e in outgoing if e.type != EdgeType.CALLS]

    if output_json:
        data = {
            "node": node.model_dump(mode="json"),
            "callers": [e.source_id for e in callers],
            "callees": [e.target_id for e in callees],
            "relations": [{"type": kind, "node": other} for kind, other in others],
        }
        console.print(json.dumps(data, indent=2))
        return

    tree = Tree(f"[bold cyan]{node.label}[/bold cyan] [dim]({node.type.value})[/dim]")
    if node.file_path:
        tree.add(f"[dim]Arquivo:[/dim] {node.file_path}:{node.line_start or '?'}")
    if node.signature:
        tree.add(f"[dim]Assinatura:[/dim] [green]{node.signature}[/green]")
    if node.docstring:
        doc = node.docstring[:200] + "..." if len(node.docstring) > 200 else node.docstring
        tree.add(f"[dim]Docstring:[/dim] {doc}")
    if callers:
        b = tree.add(f"[yellow]Chamado por[/yellow] ({len(callers)})")
        for e in callers[:10]:
            b.add(f"[dim]{e.source_id}[/dim]")
    if callees:
        b = tree.add(f"[blue]Chama[/blue] ({len(callees)})")
        for e in callees[:10]:
            b.add(f"[dim]{e.target_id}[/dim]")
    if others:
        b = tree.add(f"[magenta]Outras relacoes[/magenta] ({len(others)})")
        for kind, other in others[:10]:
            b.add(f"[dim]{kind}: {other}[/dim]")
    if node.tags:
        tree.add(f"[dim]Tags:[/dim] {', '.join(node.tags)}")

    console.print(Panel(tree, title=f"Contexto - {node.short_id}", border_style="cyan"))


# ---------------------------------------------------------------------------
# Comando: projects
# ---------------------------------------------------------------------------


@app.command()
def projects(
    path: Annotated[Optional[Path], typer.Option("--path", "-p")] = None,
    output_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Lista todos os projetos indexados no atlas."""
    project_path = (path or Path.cwd()).resolve()
    db_path = project_path / ".codeatlas" / "atlas.db"
    if not db_path.exists():
        db_path = Path.home() / ".codeatlas" / "atlas.db"

    with SQLiteBackend(db_path) as backend:
        all_projects = backend.list_projects()

    if output_json:
        console.print(json.dumps(all_projects, indent=2))
        return

    if not all_projects:
        console.print("[dim]Nenhum projeto indexado ainda.[/dim]")
        return

    table = Table(title="Projetos Code Atlas", show_lines=True)
    table.add_column("Nome", style="bold")
    table.add_column("ID", style="dim")
    table.add_column("Nos", justify="right", style="cyan")
    table.add_column("Arestas", justify="right", style="green")
    table.add_column("Criado em", style="dim")

    for p in all_projects:
        table.add_row(
            p["name"],
            p["id"],
            str(p["stats"]["total_nodes"]),
            str(p["stats"]["total_edges"]),
            p["created_at"][:10],
        )

    console.print(table)


# ---------------------------------------------------------------------------
# Comando: stats
# ---------------------------------------------------------------------------


@app.command()
def stats(
    path: Annotated[Optional[Path], typer.Option("--path", "-p")] = None,
    output_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Exibe estatisticas do grafo do projeto atual."""
    project_path = (path or Path.cwd()).resolve()
    db_path = project_path / ".codeatlas" / "atlas.db"
    if not db_path.exists():
        db_path = Path.home() / ".codeatlas" / "atlas.db"

    pid = project_id_from_path(project_path)

    with SQLiteBackend(db_path) as backend:
        graph = backend.load_graph(pid)

    if not graph:
        err_console.print("Projeto nao encontrado no atlas.")
        raise typer.Exit(1)

    s = graph.stats

    if output_json:
        console.print(json.dumps(s, indent=2))
        return

    console.print(
        Panel(
            f"[bold]{graph.name}[/bold]\n"
            f"ID: [dim]{graph.project_id}[/dim]\n\n"
            f"[cyan]Total de nos:[/cyan]    {s['total_nodes']}\n"
            f"[green]Total de arestas:[/green] {s['total_edges']}",
            title="Code Atlas - Stats",
            border_style="blue",
        )
    )

    if s["nodes_by_type"]:
        table = Table(title="Nos por tipo", show_header=True)
        table.add_column("Tipo", style="cyan")
        table.add_column("Count", justify="right", style="bold")
        for t, c in sorted(s["nodes_by_type"].items(), key=lambda x: -x[1]):
            table.add_row(t, str(c))
        console.print(table)


# ---------------------------------------------------------------------------
# Comando: serve
# ---------------------------------------------------------------------------


@app.command()
def serve(
    path: Annotated[
        Optional[Path], typer.Argument(help="Diretorio do projeto a visualizar.")
    ] = None,
    port: Annotated[int, typer.Option("--port", "-P", help="Porta do servidor.")] = 3000,
    host: Annotated[str, typer.Option("--host", "-H", help="Host do servidor.")] = "127.0.0.1",
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Abrir browser automaticamente.")
    ] = True,
) -> None:
    """Inicia o servidor de visualizacao web do grafo."""
    project_path = (path or Path.cwd()).resolve()

    if not project_path.exists():
        err_console.print(f"Caminho nao encontrado: {project_path}")
        raise typer.Exit(1)

    atlas_dir = project_path / ".codeatlas"
    graph_file = atlas_dir / "graph.cytoscape.json"

    analysis.ensure_graph(project_path, graph_file.name)

    url = f"http://{host}:{port}"
    console.print(
        Panel(
            f"[green]OK[/green] Servidor iniciando...\n\n"
            f"  [bold]Projeto:[/bold] {project_path.name}\n"
            f"  [bold]Grafo:[/bold]   {graph_file.name}\n"
            f"  [bold]URL:[/bold]     [cyan]{url}[/cyan]\n\n"
            f"Pressione [bold]Ctrl+C[/bold] para encerrar.",
            title="Code Atlas - Visualizador",
            border_style="cyan",
        )
    )

    analysis.launch_server(atlas_dir, host, port, open_browser)


# ---------------------------------------------------------------------------
# Subgrupo: brain (Fase 2)
# ---------------------------------------------------------------------------


brain_app = typer.Typer(help="Comandos do Segundo Cerebro (notas, conceitos, decisoes).")
app.add_typer(brain_app, name="brain")


@brain_app.command("import")
def brain_import(
    vault_path: Annotated[Path, typer.Argument(help="Caminho do vault Obsidian.")],
    project_path: Annotated[Optional[Path], typer.Option("--project", "-p")] = None,
) -> None:
    """Importa um vault Obsidian para o grafo de conhecimento."""
    console.print(f"[cyan]->[/cyan] Importando vault: [bold]{vault_path}[/bold]")
    console.print("[yellow]*[/yellow] Brain import em desenvolvimento (Fase 2).")


@brain_app.command("export")
def brain_export(
    output_path: Annotated[Path, typer.Argument(help="Destino da exportacao.")],
    fmt: Annotated[str, typer.Option("--format", "-f")] = "obsidian",
) -> None:
    """Exporta o grafo como vault Obsidian ou outro formato."""
    console.print(f"[cyan]->[/cyan] Exportando para: [bold]{output_path}[/bold] (formato: {fmt})")
    console.print("[yellow]*[/yellow] Brain export em desenvolvimento (Fase 2).")


# ---------------------------------------------------------------------------
# Subgrupo: mcp (Fase 3)
# ---------------------------------------------------------------------------


mcp_app = typer.Typer(help="Gerencia o servidor MCP para agentes de IA.")
app.add_typer(mcp_app, name="mcp")

from codeatlas.cli.agents_cmd import agents_app  # noqa: E402
from codeatlas.cli.memory_cmd import memory_app  # noqa: E402
from codeatlas.cli.tdd_cmd import tdd_app  # noqa: E402

app.add_typer(agents_app, name="agents")
app.add_typer(memory_app, name="memory")
app.add_typer(tdd_app, name="tdd")


@mcp_app.command("serve")
def mcp_serve(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
) -> None:
    """
    Inicia o servidor MCP sobre stdin/stdout.

    Compativel com Claude Desktop, Claude Code e qualquer cliente MCP.
    Configure em claude_desktop_config.json:

        {
          "mcpServers": {
            "codeatlas": {
              "command": "codeatlas",
              "args": ["mcp", "serve", "/caminho/projeto"]
            }
          }
        }
    """
    from codeatlas.mcp.server import run_server

    project_path = (path or Path.cwd()).resolve()
    atlas_dir = project_path / ".codeatlas"

    # O stdout pertence ao protocolo MCP: mensagens vão para o stderr.
    analysis.ensure_graph(project_path, out=Console(stderr=True, highlight=False))

    run_server(atlas_dir)


@mcp_app.command("config")
def mcp_config(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
    client: Annotated[
        str, typer.Option("--client", "-c", help="cliente: desktop | code | vscode")
    ] = "desktop",
) -> None:
    """Exibe a configuracao MCP para adicionar ao cliente de IA."""
    project_path = (path or Path.cwd()).resolve()
    if client not in ("desktop", "code", "vscode"):
        raise typer.BadParameter(f"cliente desconhecido: {client}. Use desktop, code ou vscode")

    if client == "desktop":
        config = {
            "mcpServers": {
                "codeatlas": {
                    "command": "codeatlas",
                    "args": ["mcp", "serve", str(project_path)],
                    "description": f"Code Atlas — {project_path.name}",
                }
            }
        }
        console.print(
            Panel(
                "Adicione ao arquivo:\n"
                "  [dim]~/Library/Application Support/Claude/claude_desktop_config.json[/dim]"
                "  (macOS) ou\n"
                "  [dim]%APPDATA%\\Claude\\claude_desktop_config.json[/dim] (Windows)\n\n"
                + json.dumps(config, indent=2),
                title="Claude Desktop — Configuracao MCP",
                border_style="cyan",
            )
        )
    elif client == "code":
        config = {
            "mcpServers": {
                "codeatlas": {
                    "command": "codeatlas",
                    "args": ["mcp", "serve", str(project_path)],
                }
            }
        }
        console.print(
            Panel(
                "Adicione ao arquivo [dim].claude/settings.json[/dim] ou\n"
                "use o comando [cyan]/mcp[/cyan] no Claude Code:\n\n"
                + json.dumps(config, indent=2),
                title="Claude Code — Configuracao MCP",
                border_style="cyan",
            )
        )
    else:
        server = {
            "type": "stdio",
            "command": "codeatlas",
            "args": ["mcp", "serve", str(project_path)],
        }
        console.print(
            Panel(
                "Adicione ao arquivo [dim].vscode/mcp.json[/dim]:\n\n"
                + json.dumps({"servers": {"codeatlas": server}}, indent=2),
                title="VS Code — Configuracao MCP",
                border_style="cyan",
            )
        )


@app.command()
def embed(
    path: Annotated[Optional[Path], typer.Argument(help="Diretorio do projeto.")] = None,
) -> None:
    """Gera embeddings ChromaDB para todos os nos do grafo (necessario para busca semantica)."""
    project_path = (path or Path.cwd()).resolve()
    atlas_dir = project_path / ".codeatlas"
    graph_json = atlas_dir / "graph.json"

    analysis.ensure_graph(project_path)

    from codeatlas.core.models import Node, NodeType
    from codeatlas.memory.embedder import AtlasEmbedder

    raw = json.loads(graph_json.read_text(encoding="utf-8"))
    nodes: dict[str, Node] = {}
    for nd in raw.get("nodes", []):
        try:
            nodes[nd["id"]] = Node(
                id=nd["id"],
                type=NodeType(nd["type"]),
                label=nd["label"],
                file_path=nd.get("file_path"),
                line_start=nd.get("line_start"),
                signature=nd.get("signature"),
                docstring=nd.get("docstring"),
                tags=nd.get("tags", []),
                metadata=nd.get("metadata", {}),
            )
        except Exception:
            continue

    from codeatlas.core.models import Graph as G2

    graph = G2(project_id="embed", name=project_path.name, nodes=nodes)

    with console.status("[cyan]Gerando embeddings ChromaDB...[/cyan]", spinner="dots"):
        embedder = AtlasEmbedder(atlas_dir)
        count = embedder.embed_graph(graph)

    if count == 0:
        console.print(
            "[yellow]![/yellow] Nenhum embedding gerado. "
            "Verifique se ChromaDB esta instalado: "
            f"[cyan]{escape(install_hint('semantic'))}[/cyan]"
        )
    else:
        console.print(
            Panel(
                f"[green]OK[/green] {count} embeddings gerados em [dim]{atlas_dir}/chroma/[/dim]\n\n"
                f"Busca semantica ativada para [cyan]codeatlas query[/cyan] e servidor MCP.",
                title="Code Atlas — Embeddings",
                border_style="green",
            )
        )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    app()
