"""Executa o comando de teste do projeto e diz o que o resultado prova."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

_OUTPUT_CHARS = 2000  # o fim da saída é onde fica o motivo da falha
_FAILED = re.compile(r"^FAILED (\S.*)$", re.MULTILINE)
_ERROR = re.compile(r"^ERROR \S", re.MULTILINE)


@dataclass
class Outcome:
    """Resultado de uma execução.

    ``kind``: ``passed``, ``failed`` (testes rodaram e falharam), ``broken`` (o teste não
    chegou a rodar), ``empty`` (nenhum teste) ou ``timeout``.
    """

    kind: str
    exit_code: int | None
    output: str
    failed: list[str] = field(default_factory=list)
    recognized: bool = True  # False: executor desconhecido, só o código de saída conta


def run_command(command: list[str], root: Path, timeout: float) -> Outcome | None:
    """Executa sem shell, na raiz do projeto. None se o programa não existir."""
    program = shutil.which(command[0])
    if program is None:
        return None
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    # Duas edições no mesmo segundo podem reaproveitar um .pyc antigo e falsear a prova.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            [program, *command[1:]],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
        )
        try:
            exit_code: int | None = process.wait(timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            exit_code = None
        output.seek(0)
        text = output.read().decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    kind, recognized = _interpret(command, exit_code, text)
    return Outcome(kind, exit_code, text[-_OUTPUT_CHARS:], _FAILED.findall(text)[:20], recognized)


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    """Encerra o comando e os processos que ele abriu."""
    if sys.platform == "win32":  # forma que o mypy entende
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False
        )
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _interpret(command: list[str], exit_code: int | None, text: str) -> tuple[str, bool]:
    if exit_code is None:
        return "timeout", True
    if not any(Path(part).stem in ("pytest", "py.test") for part in command):
        return ("passed" if exit_code == 0 else "failed"), False
    if exit_code == 1 and _ERROR.search(text) and not _FAILED.search(text):
        return "broken", True  # falhou na preparação, não no teste
    return {0: "passed", 1: "failed", 5: "empty"}.get(exit_code, "broken"), True
