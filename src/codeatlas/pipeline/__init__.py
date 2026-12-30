"""
Análise em etapas independentes, ligadas por arquivos em ``.codeatlas/``.

Cada etapa declara o que lê e o que grava; quem quiser trabalhar sobre um resultado
(outra etapa, a CLI ou um agente) depende do arquivo, não do código que o gerou.

    contracts.py  formato das etapas, dos resultados e dos arquivos trocados
    context.py    projeto em análise e dados compartilhados por uma execução
    stages.py     as etapas
    runner.py     ordem, reaproveitamento e falhas
"""

from codeatlas.pipeline.context import Context
from codeatlas.pipeline.contracts import SOURCES, ContractError, Stage, StageResult
from codeatlas.pipeline.runner import PipelineError, check, run
from codeatlas.pipeline.stages import SCAN_STAGES, STAGES

__all__ = [
    "SCAN_STAGES",
    "SOURCES",
    "STAGES",
    "Context",
    "ContractError",
    "PipelineError",
    "Stage",
    "StageResult",
    "check",
    "run",
]
