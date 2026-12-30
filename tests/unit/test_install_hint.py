"""Mensagens de dependência ausente: o comando sugerido precisa servir à instalação atual."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.cli.main import app
from codeatlas.core import install
from codeatlas.memory.embedder import AtlasEmbedder

ROOT = Path(__file__).parents[2]


@pytest.fixture
def extras(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Extras que parecem instalados no ambiente."""
    found: set[str] = set()
    monkeypatch.setattr(install, "_has", lambda module: module in found)
    return found


def test_development_environment_installs_into_the_venv(extras: set[str]) -> None:
    assert install.install_hint("semantic") == f'uv pip install -e "{ROOT}[semantic]"'


def test_uv_tool_keeps_the_extras_already_installed(
    extras: set[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "uv-receipt.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setitem(install._MODULES, "outro", "modulo")
    extras.add("modulo")
    expected = f'uv tool install --editable "{ROOT}[outro,semantic]"'
    assert install.install_hint("semantic") == expected


def test_installed_copy_does_not_invent_the_folder(
    extras: set[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "uv-receipt.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(install, "_repository", lambda: None)
    assert install.install_hint("semantic") == 'uv tool install "<pasta do repositorio>[semantic]"'


def test_missing_chromadb_shows_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AtlasEmbedder, "_is_available", lambda self: False)
    with pytest.raises(RuntimeError, match=r"uv pip install .*semantic"):
        AtlasEmbedder(tmp_path)._get_client()
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    runner = CliRunner()
    assert runner.invoke(app, ["scan", str(tmp_path)]).exit_code == 0
    output = "".join(runner.invoke(app, ["embed", str(tmp_path)]).output.split())
    assert "uvpipinstall-e" in output and "semantic]" in output  # o rich não pode engolir [...]
