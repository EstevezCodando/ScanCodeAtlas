"""Executa etapas: resolve dependências, pula o que está em dia e isola falhas."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable
from typing import Any

from codeatlas.core.files import write_atomic
from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.graph.incremental import code_version
from codeatlas.pipeline.context import DB_FILE, Context, prepare_atlas
from codeatlas.pipeline.contracts import SOURCES, Stage, StageResult
from codeatlas.pipeline.stages import STAGES

# Um arquivo por etapa: processos que rodam etapas diferentes não se atropelam.
MARKS_DIR = "stages"


class PipelineError(RuntimeError):
    """Uma etapa obrigatória não foi concluída."""


def run(
    ctx: Context,
    names: Iterable[str],
    *,
    force: bool = False,
    snapshot: bool = False,
    on_start: Callable[[Stage], None] | None = None,
    on_done: Callable[[StageResult], None] | None = None,
) -> list[StageResult]:
    """Executa as etapas pedidas e as de que elas dependem.

    ``force`` refaz as pedidas mesmo em dia; ``snapshot`` usa o graph.json como está, sem
    reler o código. Falha em uma etapa vai para o resultado e não impede as que não
    dependem dela.
    """
    asked = set(names)
    plan = _plan(asked)
    prepare_atlas(ctx.atlas_dir)
    results: dict[str, StageResult] = {}
    for stage in plan:
        if on_start:
            on_start(stage)
        broken = [name for name in stage.requires if not results[name].ok]
        if broken:
            result = StageResult(stage.name, "skipped", error=f"depende de {', '.join(broken)}")
        elif snapshot and stage.name == "structure":
            result = _keep(ctx, stage)
        else:
            result = _execute(ctx, stage, force=force and stage.name in asked)
        results[stage.name] = result
        if on_done:
            on_done(result)
    return list(results.values())


def check(results: Iterable[StageResult], optional: bool = True) -> None:
    """Levanta PipelineError se algo falhou. ``optional=True`` tolera as etapas opcionais."""
    for result in results:
        if not result.ok and not (optional and STAGES[result.stage].optional):
            raise PipelineError(f"Etapa {result.stage}: {result.error}")


def _plan(names: set[str]) -> list[Stage]:
    unknown = sorted(names - set(STAGES))
    if unknown:
        raise ValueError(f"Etapa desconhecida: {', '.join(unknown)}. Etapas: {', '.join(STAGES)}")
    needed: set[str] = set()
    pending = list(names)
    while pending:
        name = pending.pop()
        if name not in needed:
            needed.add(name)
            pending.extend(STAGES[name].requires)
    return [stage for name, stage in STAGES.items() if name in needed]


def _keep(ctx: Context, stage: Stage) -> StageResult:
    outputs = _paths(ctx, stage)
    if all((ctx.atlas_dir / name).exists() for name in stage.outputs):
        return StageResult(stage.name, "kept", outputs)
    return StageResult(stage.name, "failed", error="ainda não há graph.json; rode sem snapshot")


def _execute(ctx: Context, stage: Stage, force: bool) -> StageResult:
    started = time.perf_counter()
    try:
        inputs = _inputs_digest(ctx, stage)
        mark = _read_mark(ctx, stage)
        if not force and mark.get("inputs") == inputs and _outputs_match(ctx, stage, mark):
            return StageResult(stage.name, "cached", _paths(ctx, stage), mark["details"])
        details = stage.action(ctx)
        if SOURCES in stage.inputs:  # vale o conteúdo lido, que pode ter mudado no caminho
            inputs = _inputs_digest(ctx, stage)
        _write_mark(ctx, stage, inputs, details)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        return StageResult(
            stage.name, "failed", seconds=_since(started), error=error.splitlines()[0]
        )
    return StageResult(stage.name, "done", _paths(ctx, stage), details, _since(started))


def _since(started: float) -> float:
    return round(time.perf_counter() - started, 3)


def _paths(ctx: Context, stage: Stage) -> list[str]:
    return [str(ctx.atlas_dir / name) for name in stage.outputs]


# ---------------------------------------------------------------------------
# Reaproveitamento: uma etapa está em dia se entradas e saídas são as da última vez
# ---------------------------------------------------------------------------


def _inputs_digest(ctx: Context, stage: Stage) -> str:
    parts: list[Any] = [code_version(), ctx.project_id, ctx.name, ctx.description]
    for name in stage.inputs:
        parts.append(ctx.sources_digest if name == SOURCES else _file_digest(ctx, name))
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _outputs_match(ctx: Context, stage: Stage, mark: dict[str, Any]) -> bool:
    # O usuário pode editar os arquivos da raiz; só a falta de um deles refaz a etapa.
    if not all((ctx.root / name).exists() for name in stage.side_effects):
        return False
    current = {name: _file_digest(ctx, name) for name in stage.outputs}
    return None not in current.values() and mark.get("outputs") == current


def _file_digest(ctx: Context, name: str) -> str | None:
    path = ctx.atlas_dir / name
    try:
        if name != DB_FILE:
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
    if not path.exists():
        return None
    # Os bytes do banco mudam até em leituras; o que importa é o grafo deste projeto.
    with SQLiteBackend(path) as backend:
        return backend.signature(ctx.project_id)


def _read_mark(ctx: Context, stage: Stage) -> dict[str, Any]:
    try:
        path = ctx.atlas_dir / MARKS_DIR / f"{stage.name}.json"
        mark = json.loads(path.read_text(encoding="utf-8"))
        return mark if isinstance(mark, dict) and isinstance(mark["details"], dict) else {}
    except (OSError, ValueError, KeyError):
        return {}


def _write_mark(ctx: Context, stage: Stage, inputs: str, details: dict[str, Any]) -> None:
    outputs = {name: _file_digest(ctx, name) for name in stage.outputs}
    missing = [name for name, digest in outputs.items() if digest is None]
    if missing:
        raise RuntimeError(f"a etapa não gerou {', '.join(missing)}")
    mark = {"inputs": inputs, "outputs": outputs, "details": details}
    try:
        folder = ctx.atlas_dir / MARKS_DIR
        folder.mkdir(exist_ok=True)
        write_atomic(folder / f"{stage.name}.json", json.dumps(mark, ensure_ascii=False))
    except OSError:
        pass  # só faz a próxima execução repetir a etapa
