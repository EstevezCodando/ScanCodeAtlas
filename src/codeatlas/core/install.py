"""Comando que instala um extra na instalação em uso, para as mensagens de erro."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_MODULES = {"semantic": "chromadb"}


def install_hint(extra: str) -> str:
    """Comando do uv que acrescenta ``extra`` sem perder os já instalados.

    ``uv tool install`` deixa só os extras do comando; por isso ele repete os atuais.
    """
    root = _repository()
    folder = root or "<pasta do repositorio>"
    if not (Path(sys.prefix) / "uv-receipt.toml").exists():  # não é um ambiente de uv tool
        return f'uv pip install -e "{folder}[{extra}]"'
    extras = sorted({extra} | {name for name, module in _MODULES.items() if _has(module)})
    editable = "--editable " if root else ""
    return f'uv tool install {editable}"{folder}[{",".join(extras)}]"'


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _repository() -> Path | None:
    """Pasta do repositório, se o pacote estiver instalado a partir dela."""
    root = Path(__file__).resolve().parents[3]
    return root if (root / "pyproject.toml").exists() else None
