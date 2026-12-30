"""A documentação acompanha o código: comandos, ferramentas, etapas e links."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
import typer.main

from codeatlas.cli.main import app
from codeatlas.mcp.tools import TOOLS
from codeatlas.pipeline.stages import STAGES

ROOT = Path(__file__).parents[2]
DOCS = [*sorted(ROOT.glob("*.md")), *sorted((ROOT / "docs").glob("*.md"))]
GUIDE = (ROOT / "docs" / "GUIA.md").read_text(encoding="utf-8")


def _commands(command: object, prefix: str = "codeatlas") -> Iterator[str]:
    children = getattr(command, "commands", None)
    if children is None:
        yield prefix
        return
    for name, child in children.items():
        yield from _commands(child, f"{prefix} {name}")


COMMANDS = sorted(_commands(typer.main.get_command(app)))


def test_guide_lists_every_command() -> None:
    assert [c for c in COMMANDS if not re.search(rf"`{re.escape(c)}[ `]", GUIDE)] == []


def test_guide_lists_every_mcp_tool() -> None:
    assert [name for name in TOOLS if f"`{name}`" not in GUIDE] == []


def test_architecture_lists_every_stage() -> None:
    text = (ROOT / "docs" / "ARQUITETURA.md").read_text(encoding="utf-8")
    names = [s.name for s in (STAGES.values() if isinstance(STAGES, dict) else STAGES)]
    assert [name for name in names if f"| `{name}` |" not in text] == []


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_examples_use_commands_that_exist(path: Path) -> None:
    blocks = "\n".join(re.findall(r"```\w*\n(.*?)```", path.read_text(encoding="utf-8"), re.S))
    used = re.findall(r"^codeatlas ([a-z][\w -]*)", blocks, re.M)
    known = [c.removeprefix("codeatlas ") for c in COMMANDS]
    assert [u for u in used if not any(f"{u} ".startswith(f"{k} ") for k in known)] == []


def _anchors(path: Path) -> set[str]:
    titles = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[^\w -]", "", t.lower()).strip().replace(" ", "-") for t in titles}


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_local_links_work(path: Path) -> None:
    broken = []
    for link in re.findall(r"\]\((?!https?:)([^)\s]+)\)", path.read_text(encoding="utf-8")):
        name, _, anchor = link.partition("#")
        target = (path.parent / name).resolve() if name else path
        if not target.exists() or (anchor and anchor not in _anchors(target)):
            broken.append(link)
    assert broken == []
