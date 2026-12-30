"""Gravação de arquivos de saída."""

from __future__ import annotations

import os
from pathlib import Path


def write_atomic(path: Path, text: str) -> None:
    """Grava sem deixar arquivo pela metade para quem estiver lendo."""
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        try:
            os.replace(temporary, path)
        except PermissionError:  # Windows: alguém está com o arquivo aberto
            path.write_text(text, encoding="utf-8")
    finally:
        temporary.unlink(missing_ok=True)
