"""
Code Atlas — servidor de visualização web.

Serve uma SPA com Sigma.js (WebGL) + Graphology diretamente do Python.
Arquitetura "grafo como mapa": viewport culling nativo, LOD por zoom,
dados visuais separados dos dados completos.

Endpoints:
    GET /                           → UI HTML (Sigma.js + Graphology)
    GET /api/graph?level=overview   → grafo filtrado (sem variable/import) ← default
    GET /api/graph?level=full       → grafo completo
    GET /api/positions              → posições pré-computadas {node_id: {x, y}}
    GET /api/stats                  → estatísticas do grafo
    GET /api/nodes                  → lista de nós (com filtros opcionais)
    GET /api/node/{node_id}         → detalhes de um nó
    GET /api/search?q=...           → busca por label/tag/tipo
    GET /api/context/{node_id}      → ContextPackage para agentes IA
    GET /api/docs                   → ARCHITECTURE.md como HTML
    GET /api/docs/raw               → ARCHITECTURE.md como JSON
    GET /api/open-file?path=...     → abre arquivo no Explorer do Windows
    GET /api/report                 → relatório HTML de qualidade de código (CodeQualityAnalyzer)

Estratégia de performance:
  1. /api/graph?level=overview devolve ~300 nós (sem variable/import).
  2. /api/positions devolve posições pré-computadas — zero cálculo no browser.
  3. Browser carrega overview + positions em paralelo → render WebGL em < 100ms.
  4. Sigma.js faz viewport culling nativo — nós fora da tela não participam do render.
  5. LOD via nodeReducer: labels só aparecem acima de certo zoom, tamanhos escalados.
  6. Full graph carregado em background como índice JS puro — painel de detalhes usa isso.
  7. Expansão de vizinhança sob demanda (double-click) via graphology.addNode/addEdge.
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response

# ---------------------------------------------------------------------------
# Vendor JS — baixa uma vez, serve localmente (sem dependência de CDN)
# ---------------------------------------------------------------------------

_VENDOR_URLS: dict[str, str] = {
    "graphology.umd.min.js": (
        "https://cdn.jsdelivr.net/npm/graphology@0.25.4/dist/graphology.umd.min.js"
    ),
    "sigma.min.js": ("https://cdn.jsdelivr.net/npm/sigma@2.4.0/build/sigma.min.js"),
}
_VENDOR_CACHE: dict[str, bytes] = {}


def _load_vendor_scripts(cache_dir: Path) -> None:
    """Baixa e cacheia os arquivos JS vendor em ~/.codeatlas/static/."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    for filename, url in _VENDOR_URLS.items():
        cached = cache_dir / filename
        if cached.exists():
            _VENDOR_CACHE[filename] = cached.read_bytes()
            continue
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                data = r.read()
            cached.write_bytes(data)
            _VENDOR_CACHE[filename] = data
        except Exception as exc:
            # Não bloqueia o servidor se CDN falhar — HTML mostrará erro claro
            import warnings

            warnings.warn(f"[CodeAtlas] Falha ao baixar {filename}: {exc}")


# Vendor scripts are loaded explicitly when serving the visualizer.

# ---------------------------------------------------------------------------
# Tipos excluídos do nível "overview" (noise visual sem valor arquitetural)
# ---------------------------------------------------------------------------

_OVERVIEW_EXCLUDE = {"variable", "import"}

# ---------------------------------------------------------------------------
# HTML da SPA
# ---------------------------------------------------------------------------

_HTML = (Path(__file__).parent / "static/index.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Helpers de carregamento de dados (extraídos de create_app)
# ---------------------------------------------------------------------------


def _load_graph_data(codeatlas_dir: Path) -> tuple[dict, dict]:
    """Lê graph.cytoscape.json e retorna (graph_data, nodes_by_id).

    Raises FileNotFoundError se o arquivo não existir.
    """
    graph_file = codeatlas_dir / "graph.cytoscape.json"
    if not graph_file.exists():
        raise FileNotFoundError(f"Arquivo de grafo nao encontrado: {graph_file}")
    graph_data: dict[str, Any] = json.loads(graph_file.read_text(encoding="utf-8"))
    nodes_by_id: dict[str, dict] = {
        n["data"]["id"]: n["data"] for n in graph_data.get("elements", {}).get("nodes", [])
    }
    return graph_data, nodes_by_id


def _build_overview_graph(graph_data: dict) -> dict:
    """Filtra nós do tipo variable e import para gerar o nível overview (~70% menos nós)."""
    _overview_exclude = {"variable", "import"}
    ov_nodes = [
        n for n in graph_data["elements"]["nodes"] if n["data"].get("type") not in _overview_exclude
    ]
    ov_ids = {n["data"]["id"] for n in ov_nodes}
    ov_edges = [
        e
        for e in graph_data["elements"]["edges"]
        if e["data"]["source"] in ov_ids and e["data"]["target"] in ov_ids
    ]
    return {**graph_data, "elements": {"nodes": ov_nodes, "edges": ov_edges}}


def _load_positions_and_clusters(codeatlas_dir: Path, graph_data: dict) -> tuple[dict, dict, dict]:
    """Lê positions.json e clusters.json. Constrói o grafo de supernós de clusters.

    Retorna ``(positions, clusters, clusters_data)`` onde ``clusters_data`` é
    o grafo Cytoscape com 1 supernode por comunidade Louvain.
    """
    positions: dict[str, dict] = {}
    positions_file = codeatlas_dir / "positions.json"
    if positions_file.exists():
        try:
            positions = json.loads(positions_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    clusters: dict = {"clusters": [], "total": 0}
    clusters_file = codeatlas_dir / "clusters.json"
    if clusters_file.exists():
        try:
            clusters = json.loads(clusters_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    cluster_nodes = [
        {
            "data": {
                "id": c["id"],
                "label": c["label"],
                "type": "cluster",
                "x": c["x"],
                "y": c["y"],
                "count": c["count"],
                "dominant_type": c["dominant_type"],
                "color": c["color"],
                "size": c["size"],
            }
        }
        for c in clusters.get("clusters", [])
    ]
    clusters_data = {**graph_data, "elements": {"nodes": cluster_nodes, "edges": []}}

    return positions, clusters, clusters_data


# ---------------------------------------------------------------------------
# FastAPI app factory
# ---------------------------------------------------------------------------


def create_app(codeatlas_dir: Path, *, download_assets: bool = True) -> FastAPI:
    """Cria a aplicação FastAPI apontada para um diretório .codeatlas/.

    Carrega grafo, posições e clusters em memória uma única vez. Delega o
    registro de rotas a 4 funções ``_register_*`` por grupo de responsabilidade.

    Args:
        codeatlas_dir: caminho para a pasta .codeatlas/ do projeto analisado.

    Raises:
        FileNotFoundError: se graph.cytoscape.json não existir.
    """
    if download_assets:
        _load_vendor_scripts(codeatlas_dir / "static")
    graph_data, nodes_by_id = _load_graph_data(codeatlas_dir)
    _overview_data = _build_overview_graph(graph_data)
    _positions, _clusters, _clusters_data = _load_positions_and_clusters(codeatlas_dir, graph_data)

    from codeatlas import __version__

    app = FastAPI(title="Code Atlas", version=__version__)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def same_site_only(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if _has_effect(request) and not _same_site(request):
            return JSONResponse({"detail": "Pedido de outra origem recusado"}, status_code=403)
        return await call_next(request)

    _register_graph_routes(app, graph_data, _overview_data, _clusters_data, _positions, _clusters)
    _register_node_routes(app, nodes_by_id, graph_data)
    _register_utility_routes(app, codeatlas_dir)
    _register_context_route(app, nodes_by_id, graph_data)

    rescan_lock = asyncio.Lock()

    @app.post("/api/rescan")
    async def api_rescan() -> JSONResponse:
        """Re-executa o pipeline de scan e recarrega os dados em memória.

        Regenera graph.json, métricas (token_index/readiness) e o digest do
        Claude Code (.codeatlas/CLAUDE.md). Em seguida atualiza as estruturas
        em memória in-place para que a SPA reflita o novo estado ao recarregar.
        """
        import anyio

        from codeatlas.pipeline import SCAN_STAGES, Context, check, run

        def _do_rescan() -> list[tuple[dict, dict]]:
            check(run(Context(codeatlas_dir), SCAN_STAGES))
            new_graph, new_nodes = _load_graph_data(codeatlas_dir)
            new_overview = _build_overview_graph(new_graph)
            new_pos, new_clusters, new_clusters_data = _load_positions_and_clusters(
                codeatlas_dir, new_graph
            )
            return [
                (graph_data, new_graph),
                (nodes_by_id, new_nodes),
                (_overview_data, new_overview),
                (_positions, new_pos),
                (_clusters, new_clusters),
                (_clusters_data, new_clusters_data),
            ]

        async with rescan_lock:
            try:
                fresh = await anyio.to_thread.run_sync(_do_rescan)
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Falha no re-scan: {exc}")
            # No event loop e sem await: nenhuma rota vê os dados pela metade.
            for current, new in fresh:
                current.clear()
                current.update(new)

        return JSONResponse(content={"status": "ok", "stats": graph_data.get("stats", {})})

    return app


def _has_effect(request: Request) -> bool:
    return request.method not in ("GET", "HEAD", "OPTIONS") or request.url.path == "/api/open-file"


def _same_site(request: Request) -> bool:
    """False se outra página pediu: o CORS só esconde a resposta, não impede o efeito."""
    if request.headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
        return False
    origin = request.headers.get("origin")
    return origin is None or urllib.parse.urlsplit(origin).netloc == request.headers.get("host")


# ---------------------------------------------------------------------------
# Route-group helpers — called by create_app()
# ---------------------------------------------------------------------------


def _register_graph_routes(
    app: FastAPI,
    graph_data: dict,
    _overview_data: dict,
    _clusters_data: dict,
    _positions: dict,
    _clusters: dict,
) -> None:
    """Registra rotas de grafo: /static, /, /api/graph, /api/clusters, /api/positions, /api/stats."""

    @app.get("/static/{filename}")
    async def serve_vendor(filename: str) -> Response:
        """Serve arquivos JS vendor cacheados localmente (sem CDN externo)."""
        if filename not in _VENDOR_URLS:
            raise HTTPException(status_code=404, detail="Unknown asset")
        data = _VENDOR_CACHE.get(filename)
        if data:
            return Response(content=data, media_type="application/javascript")
        raise HTTPException(
            status_code=503,
            detail=f"Arquivo vendor '{filename}' não encontrado. "
            f"Verifique a conexão com a internet e reinicie o servidor.",
        )

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        """Serve a SPA (Single-Page Application) com o visualizador de grafo."""
        return HTMLResponse(content=_HTML)

    @app.get("/api/graph")
    async def get_graph(
        level: str = Query("overview", description="'clusters', 'overview' ou 'full'"),
    ) -> JSONResponse:
        """
        Retorna o grafo.
        - level=clusters: supernós de comunidade (~10–20 nós) — LOD máximo
        - level=overview (padrão): sem variable/import (~70% menos nós)
        - level=full: todos os nós
        """
        if level == "full":
            return JSONResponse(content=graph_data)
        if level == "clusters":
            return JSONResponse(content=_clusters_data)
        return JSONResponse(content=_overview_data)

    @app.get("/api/clusters")
    async def get_clusters() -> JSONResponse:
        """Retorna clusters detectados (Louvain) com centróides e metadados."""
        return JSONResponse(content=_clusters)

    @app.get("/api/positions")
    async def get_positions() -> JSONResponse:
        """Retorna posições pré-computadas {node_id: {x, y}} para layout preset."""
        return JSONResponse(content=_positions)

    @app.get("/api/stats")
    async def get_stats() -> JSONResponse:
        """Retorna estatísticas do grafo: total de nós, arestas e distribuição por tipo."""
        return JSONResponse(content=graph_data.get("stats", {}))


def _register_node_routes(
    app: FastAPI,
    nodes_by_id: dict,
    graph_data: dict,
) -> None:
    """Registra rotas de nós: /api/nodes, /api/node/{id}, /api/search."""

    @app.get("/api/nodes")
    async def api_list_nodes(
        type: str | None = Query(None),
        tag: str | None = Query(None),
        limit: int = Query(100, ge=1, le=2000),
    ) -> JSONResponse:
        """Lista nós com filtros opcionais por tipo e tag. Retorna count + lista paginada."""
        nodes = list(nodes_by_id.values())
        if type:
            nodes = [n for n in nodes if n.get("type") == type]
        if tag:
            nodes = [n for n in nodes if tag in (n.get("tags") or [])]
        return JSONResponse(content={"count": len(nodes), "nodes": nodes[:limit]})

    @app.get("/api/node/{node_id:path}")
    async def api_get_node(node_id: str) -> JSONResponse:
        """Retorna dados completos de um nó pelo ID canônico, incluindo arestas incidentes."""
        node_id = urllib.parse.unquote(node_id)
        node = nodes_by_id.get(node_id)
        if not node:
            raise HTTPException(status_code=404, detail=f"No nao encontrado: {node_id}")
        edges = [
            e["data"]
            for e in graph_data["elements"]["edges"]
            if e["data"]["source"] == node_id or e["data"]["target"] == node_id
        ]
        return JSONResponse(content={"node": node, "edges": edges})

    @app.get("/api/search")
    async def api_search_nodes(
        q: str = Query(..., min_length=1),
        limit: int = Query(20, ge=1, le=100),
    ) -> JSONResponse:
        """Busca nós por score léxico: exact-match > prefix > substring > tipo > tag > arquivo."""
        q_lower = q.lower()
        results = []
        for node in nodes_by_id.values():
            score = 0
            label = (node.get("label") or "").lower()
            ntype = (node.get("type") or "").lower()
            file_path = (node.get("file_path") or "").lower()
            tags = [t.lower() for t in (node.get("tags") or [])]

            if label == q_lower:
                score += 100
            elif label.startswith(q_lower):
                score += 50
            elif q_lower in label:
                score += 20
            if q_lower in ntype:
                score += 10
            if any(q_lower in t for t in tags):
                score += 15
            if q_lower in file_path:
                score += 5

            if score > 0:
                results.append({"score": score, **node})

        results.sort(key=lambda x: -x["score"])
        return JSONResponse(content={"query": q, "count": len(results), "results": results[:limit]})


def _register_utility_routes(
    app: FastAPI,
    codeatlas_dir: Path,
) -> None:
    """Registra rotas utilitárias: /api/snapshot, /api/open-file, /api/docs, /api/docs/raw, /api/report."""

    @app.post("/api/snapshot")
    async def save_snapshot(payload: dict) -> JSONResponse:
        """Salva snapshot PNG do grafo enviado como base64 em codeatlas_dir/snapshot.png."""
        import base64

        png_data = payload.get("png", "")
        if not png_data:
            raise HTTPException(status_code=400, detail="Campo 'png' ausente")
        if "," in png_data:
            png_data = png_data.split(",", 1)[1]
        out_path = codeatlas_dir / "snapshot.png"
        out_path.write_bytes(base64.b64decode(png_data))
        return JSONResponse(content={"saved": str(out_path), "bytes": out_path.stat().st_size})

    @app.get("/api/open-file")
    async def open_file_in_explorer(path: str = Query(...)) -> JSONResponse:
        """Abre o arquivo no Windows Explorer (integração com IDE). Restrito ao projeto."""
        import subprocess

        project_root = codeatlas_dir.parent
        clean = path.replace("\\", "/").lstrip("/")
        full_path = (project_root / clean).resolve()
        try:
            full_path.relative_to(project_root.resolve())
        except ValueError:
            raise HTTPException(status_code=403, detail="Caminho fora do projeto")
        if not full_path.exists():
            raise HTTPException(status_code=404, detail=f"Arquivo nao encontrado: {full_path}")
        try:
            subprocess.Popen(["explorer", "/select,", str(full_path)])
            return JSONResponse(content={"opened": str(full_path)})
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @app.get("/api/docs", response_class=HTMLResponse)
    async def get_docs() -> HTMLResponse:
        """Retorna ARCHITECTURE.md renderizado como HTML estilizado (fundo escuro)."""
        md_file = codeatlas_dir / "ARCHITECTURE.md"
        if not md_file.exists():
            raise HTTPException(
                status_code=404,
                detail="ARCHITECTURE.md nao encontrado. Execute 'codeatlas scan' primeiro.",
            )
        content = md_file.read_text(encoding="utf-8")
        escaped = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return HTMLResponse(
            content=f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8"/>
<title>ARCHITECTURE — Code Atlas</title>
<style>
  body {{ background:#0f1117; color:#e2e8f0; font-family:'Segoe UI',system-ui,sans-serif;
         max-width:900px; margin:0 auto; padding:32px 16px; line-height:1.6; }}
  pre {{ background:#1a1d2e; border:1px solid #2d3154; border-radius:8px;
         padding:16px; overflow-x:auto; font-size:13px; color:#a8d8ea; white-space:pre-wrap; word-break:break-word; }}
  a {{ color:#7c6af7; text-decoration:none; }}
  a:hover {{ text-decoration:underline; }}
  h1,h2,h3 {{ color:#7c6af7; margin-top:1.6em; }}
</style>
</head>
<body>
<pre>{escaped}</pre>
<p style="margin-top:32px;font-size:12px;color:#8892b0">
  Gerado pelo <a href="/">Code Atlas</a> · <a href="/api/docs/raw">Ver raw</a>
</p>
</body>
</html>"""
        )

    @app.get("/api/docs/raw")
    async def get_docs_raw() -> JSONResponse:
        """Retorna o conteúdo de ARCHITECTURE.md como JSON {markdown: str}."""
        md_file = codeatlas_dir / "ARCHITECTURE.md"
        if not md_file.exists():
            raise HTTPException(status_code=404, detail="ARCHITECTURE.md nao encontrado")
        return JSONResponse(content={"markdown": md_file.read_text(encoding="utf-8")})

    @app.get("/api/report", response_class=HTMLResponse)
    async def get_quality_report() -> HTMLResponse:
        """
        Gera relatório HTML de qualidade de código usando CodeQualityAnalyzer.
        Detecta: funções longas, god classes, nomes ruins, duplicidade,
        dependências circulares, dead code, lógica de negócio em routers, etc.
        """
        try:
            from codeatlas.analyzers.code_quality import CodeQualityAnalyzer, ReportRenderer
        except ImportError as exc:
            raise HTTPException(status_code=500, detail=f"Analyzer nao disponivel: {exc}")

        graph_json_path = codeatlas_dir / "graph.json"
        if not graph_json_path.exists():
            raise HTTPException(
                status_code=404,
                detail="graph.json nao encontrado. Execute 'codeatlas scan' primeiro.",
            )

        import json as _json

        raw = _json.loads(graph_json_path.read_text(encoding="utf-8"))

        # graph.json pode ter estrutura flat (nodes/edges) ou cytoscape (elements.nodes)
        if "nodes" in raw and isinstance(raw["nodes"], list):
            graph_dict = raw
        elif "elements" in raw:
            graph_dict = {
                "nodes": [n["data"] for n in raw["elements"].get("nodes", [])],
                "edges": [e["data"] for e in raw["elements"].get("edges", [])],
            }
        else:
            raise HTTPException(status_code=500, detail="Formato do graph.json nao reconhecido")

        project_name = raw.get("name") or codeatlas_dir.parent.name

        analyzer = CodeQualityAnalyzer(graph_dict)
        issues = analyzer.run()
        html = ReportRenderer(issues, project_name).render()
        return HTMLResponse(content=html)


def _register_context_route(
    app: FastAPI,
    nodes_by_id: dict,
    graph_data: dict,
) -> None:
    """Registra rota de contexto: /api/context/{node_id:path}."""

    @app.get("/api/context/{node_id:path}")
    async def get_context(node_id: str) -> JSONResponse:
        """Retorna ContextPackage do nó: callers, callees, depends_on, endpoints e nó pai."""
        node_id = urllib.parse.unquote(node_id)
        node = nodes_by_id.get(node_id)
        if not node:
            raise HTTPException(status_code=404, detail=f"No nao encontrado: {node_id}")

        all_edges = graph_data["elements"]["edges"]

        edges_out: dict[str, list] = {}
        edges_in: dict[str, list] = {}
        for e in all_edges:
            ed = e["data"]
            etype = ed.get("type") or (
                ed.get("id", "").split("--")[1] if "--" in ed.get("id", "") else "unknown"
            )
            if ed["source"] == node_id:
                edges_out.setdefault(etype, []).append(ed)
            if ed["target"] == node_id:
                edges_in.setdefault(etype, []).append(ed)

        def resolve(nid: str) -> dict:
            """Resolve um node ID para um dict resumido com label, tipo e localização."""
            n = nodes_by_id.get(nid, {})
            return {
                "id": nid,
                "label": n.get("label", nid),
                "type": n.get("type", "unknown"),
                "file_path": n.get("file_path"),
                "line_start": n.get("line_start"),
                "signature": n.get("signature"),
            }

        callers = [resolve(e["source"]) for e in edges_in.get("calls", [])]
        callees = [resolve(e["target"]) for e in edges_out.get("calls", [])]
        depends_on = [
            {**resolve(e["target"]), "field_name": e.get("field_name")}
            for e in edges_out.get("depends_on", [])
        ]
        used_by = [resolve(e["source"]) for e in edges_in.get("depends_on", [])]
        endpoints_defined = [
            resolve(e["target"])
            for e in edges_out.get("defines", [])
            if nodes_by_id.get(e["target"], {}).get("type") == "endpoint"
        ]
        parent_classes = [
            resolve(e["source"])
            for e in edges_in.get("defines", [])
            if nodes_by_id.get(e["source"], {}).get("type") in ("class", "file")
        ]

        return JSONResponse(
            content={
                "node": node,
                "structural_context": {
                    "callers": callers,
                    "callees": callees,
                    "depends_on": depends_on,
                    "used_by": used_by,
                    "endpoints_defined": endpoints_defined,
                    "parent": parent_classes[0] if parent_classes else None,
                },
                "raw_edges": {
                    "out": {
                        k: [{"target": e["target"], "type": k} for e in v]
                        for k, v in edges_out.items()
                    },
                    "in": {
                        k: [{"source": e["source"], "type": k} for e in v]
                        for k, v in edges_in.items()
                    },
                },
            }
        )
