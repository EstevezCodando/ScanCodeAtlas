"""Mantém o grafo do servidor MCP em dia com os arquivos do projeto."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from codeatlas.graph.incremental import CACHE_FILE, AnalysisCache

if TYPE_CHECKING:
    from codeatlas.mcp.tools import AtlasState


def refresh(state: AtlasState) -> None:
    """Atualiza ``state`` se o código ou o graph.json mudou desde a última consulta.

    Relê só os arquivos alterados. Sem cache utilizável (atlas de outra versão, ou
    copiado sem o código), continua com o grafo que está em disco.
    """
    now = time.monotonic()
    if state.checked_at is not None and now - state.checked_at < state.refresh_interval:
        return
    state.checked_at = now

    stamp = _disk_stamp(state)
    if stamp != state.disk_stamp:
        if state.disk_stamp is not None:  # outro processo reanalisou o projeto
            _reload(state)
        state.cache = AnalysisCache.load(state.atlas_dir)
        state.disk_stamp = stamp
    if state.cache is None or state.cache.is_empty:
        return

    from codeatlas.pipeline import Context, check, run

    ctx = Context(state.atlas_dir, state.graph.project_id, state.cache)
    if not ctx.index.parseable:
        return
    results = run(ctx, ["structure"])
    check(results)
    if results[0].status == "done":
        _reload(state)
        state.disk_stamp = _disk_stamp(state)


def _reload(state: AtlasState) -> None:
    from codeatlas.mcp.server import _load_state

    fresh = _load_state(state.atlas_dir)
    state.graph, state.queries = fresh.graph, fresh.queries
    state._builder = None


def _disk_stamp(state: AtlasState) -> tuple:
    stamps: list[tuple[int, int] | None] = []
    for name in ("graph.json", CACHE_FILE):
        try:
            stat = (state.atlas_dir / name).stat()
            stamps.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            stamps.append(None)
    return tuple(stamps)
