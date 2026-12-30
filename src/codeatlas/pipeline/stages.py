"""As etapas da análise, na ordem em que podem rodar."""

from __future__ import annotations

from collections import Counter
from typing import Any

from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.pipeline.context import DB_FILE, Context
from codeatlas.pipeline.contracts import (
    SOURCES,
    Stage,
    load_issues,
    read_json,
    save_issues,
    write_json,
)


def _structure(ctx: Context) -> dict[str, Any]:
    from codeatlas.exporters.json_exporter import JsonExporter
    from codeatlas.graph.builder import GraphBuilder

    builder = GraphBuilder(ctx.project_id, ctx.name, ctx.root)
    graph = builder.build(ctx.index, ctx.cache)
    graph.description = ctx.description
    JsonExporter().export(graph, ctx.atlas_dir / "graph.json")
    ctx.cache.save()
    ctx.structure_changed(graph)
    stats = graph.stats
    return {
        "files": ctx.index.total,
        "languages": ctx.index.summary(),
        "ignored": ctx.index.skipped_count,
        "parsed": len(ctx.cache.parsed),
        "nodes": stats["total_nodes"],
        "edges": stats["total_edges"],
        "nodes_by_type": stats["nodes_by_type"],
    }


def _database(ctx: Context) -> dict[str, Any]:
    with SQLiteBackend(ctx.atlas_dir / DB_FILE) as backend:
        backend.replace_graph(ctx.graph)
    return {"nodes": len(ctx.graph.nodes), "edges": len(ctx.graph.edges)}


def _layout(ctx: Context) -> dict[str, Any]:
    from codeatlas.exporters.positions_exporter import PositionsExporter

    PositionsExporter().export(ctx.graph, ctx.atlas_dir)
    return {"positions": len(read_json(ctx.atlas_dir, "positions.json", "layout"))}


def _clusters(ctx: Context) -> dict[str, Any]:
    from codeatlas.exporters.cluster_exporter import ClusterExporter

    ClusterExporter().export(ctx.graph, ctx.atlas_dir)
    return {"clusters": read_json(ctx.atlas_dir, "clusters.json", "clusters")["total"]}


def _docs(ctx: Context) -> dict[str, Any]:
    from codeatlas.exporters.cytoscape_exporter import CytoscapeExporter
    from codeatlas.exporters.docs_exporter import DocsExporter
    from codeatlas.exporters.json_exporter import JsonExporter
    from codeatlas.exporters.mermaid_exporter import MermaidExporter

    DocsExporter().export(ctx.graph, ctx.atlas_dir / "ARCHITECTURE.md")
    DocsExporter().export_context_json(ctx.graph, ctx.atlas_dir / "context.json")
    JsonExporter().export_symbols(ctx.graph, ctx.atlas_dir / "symbols.json")
    CytoscapeExporter().export(ctx.graph, ctx.atlas_dir / "graph.cytoscape.json")
    MermaidExporter().export(ctx.graph, ctx.atlas_dir / "graph.mmd")
    return {}


def _quality(ctx: Context) -> dict[str, Any]:
    from codeatlas.analyzers.code_quality import CodeQualityAnalyzer

    issues = CodeQualityAnalyzer(ctx.graph_dict).run()
    save_issues(ctx.atlas_dir, issues)
    found = Counter(issue.severity.value for issue in issues)
    return {"issues": len(issues), **{s: found[s] for s in ("critical", "warning", "info")}}


def _metrics(ctx: Context) -> dict[str, Any]:
    from codeatlas.analyzers.readiness import ReadinessAnalyzer
    from codeatlas.analyzers.token_index import TokenIndex

    tokens = TokenIndex(ctx.graph_dict, ctx.root).run()
    write_json(ctx.atlas_dir / "token_index.json", tokens)
    readiness = ReadinessAnalyzer(ctx.graph_dict, load_issues(ctx.atlas_dir)).run()
    write_json(ctx.atlas_dir / "readiness.json", readiness)
    return _indicators(tokens, readiness)


def _indicators(tokens: dict[str, Any], readiness: dict[str, Any]) -> dict[str, Any]:
    return {
        "token_reduction_pct": tokens.get("reduction_pct", 0.0),
        "ai_readiness": readiness.get("ai_readiness", 0),
        "tech_debt": readiness.get("tech_debt", 0),
    }


def _report(ctx: Context) -> dict[str, Any]:
    from codeatlas.analyzers.code_quality import ReportRenderer

    metrics = _indicators(
        read_json(ctx.atlas_dir, "token_index.json", "metrics"),
        read_json(ctx.atlas_dir, "readiness.json", "metrics"),
    )
    html = ReportRenderer(load_issues(ctx.atlas_dir), ctx.name, metrics=metrics).render()
    (ctx.atlas_dir / "report.html").write_text(html, encoding="utf-8")
    return {}


def _context(ctx: Context) -> dict[str, Any]:
    from codeatlas.exporters.claude_exporter import ClaudeContextExporter

    return ClaudeContextExporter(ctx.atlas_dir, ctx.root).export()


_ALL = (
    Stage(
        "structure",
        "Lê o código e monta o grafo de símbolos e relações",
        _structure,
        inputs=(SOURCES,),
        outputs=("graph.json",),
    ),
    Stage(
        "database",
        "Grava o grafo no banco consultado pela CLI",
        _database,
        inputs=("graph.json",),
        outputs=(DB_FILE,),
        requires=("structure",),
    ),
    Stage(
        "layout",
        "Calcula a posição dos nós no visualizador",
        _layout,
        inputs=("graph.json",),
        outputs=("positions.json",),
        requires=("structure",),
    ),
    Stage(
        "clusters",
        "Agrupa os símbolos em comunidades",
        _clusters,
        inputs=("graph.json", "positions.json"),
        outputs=("clusters.json",),
        requires=("layout",),
    ),
    Stage(
        "docs",
        "Gera a documentação e as exportações do grafo",
        _docs,
        inputs=("graph.json",),
        outputs=(
            "ARCHITECTURE.md",
            "context.json",
            "symbols.json",
            "graph.cytoscape.json",
            "graph.mmd",
        ),
        requires=("structure",),
    ),
    Stage(
        "quality",
        "Identifica problemas no código",
        _quality,
        inputs=("graph.json",),
        outputs=("issues.json",),
        requires=("structure",),
        optional=True,
    ),
    Stage(
        "metrics",
        "Calcula economia de tokens, prontidão para IA e dívida técnica",
        _metrics,
        inputs=("graph.json", "issues.json", SOURCES),
        outputs=("token_index.json", "readiness.json"),
        requires=("quality",),
        optional=True,
    ),
    Stage(
        "report",
        "Gera o relatório HTML de qualidade",
        _report,
        inputs=("issues.json", "token_index.json", "readiness.json"),
        outputs=("report.html",),
        requires=("metrics",),
    ),
    Stage(
        "context",
        "Gera o resumo do projeto para o Claude Code",
        _context,
        inputs=(
            "graph.json",
            "clusters.json",
            "context.json",
            "issues.json",
            "token_index.json",
            "readiness.json",
        ),
        outputs=("CLAUDE.md",),
        requires=("clusters", "docs", "metrics"),
        side_effects=(".mcp.json", "CLAUDE.md"),
        optional=True,
    ),
)

STAGES: dict[str, Stage] = {stage.name: stage for stage in _ALL}
SCAN_STAGES = tuple(name for name in STAGES if name != "report")
