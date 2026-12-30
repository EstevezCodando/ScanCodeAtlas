"""Instala as definições dos agentes no projeto, no formato do Claude Code."""

from __future__ import annotations

import hashlib
import re
from importlib import resources
from pathlib import Path

from codeatlas.agents.contracts import ROLES
from codeatlas.core.files import write_atomic

_SIGNATURE = re.compile(r"\n<!-- codeatlas:([0-9a-f]{12}) -->\n\Z")


def _targets() -> dict[str, str]:
    """Arquivo no projeto → modelo empacotado."""
    agents = {f".claude/agents/codeatlas-{role}.md": f"{role}.md" for role in ROLES}
    commands = {
        f".claude/commands/codeatlas-{name}.md": f"{name}.md" for name in ("revisar", "tdd")
    }
    return {**agents, **commands}


def signed(text: str) -> str:
    """Texto com assinatura, que permite saber depois se alguém o editou."""
    return f"{text}\n<!-- codeatlas:{_digest(text)} -->\n"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _is_untouched(text: str) -> bool:
    match = _SIGNATURE.search(text)
    return match is not None and match[1] == _digest(text[: match.start()])


def install(root: Path, force: bool = False) -> dict[str, str]:
    """Cria ou atualiza os arquivos. Devolve o que houve com cada um.

    ``preserved``: o usuário editou o arquivo, que só é trocado com ``force``.
    """
    templates = resources.files("codeatlas.agents") / "prompts"
    actions = {}
    for target, template in _targets().items():
        path = Path(root) / target
        text = signed((templates / template).read_text(encoding="utf-8"))
        if not path.exists():
            action = "created"
        else:
            current = path.read_text(encoding="utf-8", errors="replace")
            if current == text:
                action = "unchanged"
            else:
                action = "updated" if force or _is_untouched(current) else "preserved"
        if action in ("created", "updated"):
            path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(path, text)
        actions[target] = action
    return actions
