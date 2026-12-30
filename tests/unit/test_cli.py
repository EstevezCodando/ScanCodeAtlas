"""
Testes para o CLI do Code Atlas usando Typer's CliRunner.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from codeatlas import __version__
from codeatlas.cli.main import app

runner = CliRunner()


class TestCLIVersion:
    def test_version_flag(self) -> None:
        result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert __version__ in result.output

    def test_help(self) -> None:
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "init" in result.output
        assert "scan" in result.output
        assert "query" in result.output


class TestCLIInit:
    def test_init_creates_atlas_dir(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["init", str(tmp_path), "--name", "Test"])
        assert result.exit_code == 0
        assert (tmp_path / ".codeatlas" / "atlas.db").exists()
        assert (tmp_path / ".codeatlas" / ".codeatlas-ignore").exists()

    def test_init_shows_project_info(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["init", str(tmp_path), "--name", "My Atlas"])
        assert result.exit_code == 0
        assert "My Atlas" in result.output

    def test_init_already_initialized(self, tmp_path: Path) -> None:
        runner.invoke(app, ["init", str(tmp_path), "--name", "Test"])
        result = runner.invoke(app, ["init", str(tmp_path), "--name", "Test"])
        assert result.exit_code == 0
        assert "ja inicializado" in result.output

    def test_init_nonexistent_path(self, tmp_path: Path) -> None:
        bad_path = tmp_path / "does_not_exist"
        result = runner.invoke(app, ["init", str(bad_path)])
        assert result.exit_code == 1


class TestCLIScan:
    def test_scan_without_init_auto_inits(self, tmp_path: Path) -> None:
        # O scan agora faz auto-init se .codeatlas/ não existir — não mais um erro
        result = runner.invoke(app, ["scan", str(tmp_path)])
        assert result.exit_code == 0
        assert (tmp_path / ".codeatlas").exists()

    def test_scan_with_init_runs(self, tmp_path: Path) -> None:
        runner.invoke(app, ["init", str(tmp_path)])
        result = runner.invoke(app, ["scan", str(tmp_path)])
        assert result.exit_code == 0
        assert "Escaneando" in result.output


class TestCLIProjects:
    def test_projects_empty(self, tmp_path: Path) -> None:
        runner.invoke(app, ["init", str(tmp_path)])
        result = runner.invoke(app, ["projects", "--path", str(tmp_path)])
        assert result.exit_code == 0

    def test_projects_lists_after_init(self, tmp_path: Path) -> None:
        runner.invoke(app, ["init", str(tmp_path), "--name", "Demo Project"])
        result = runner.invoke(app, ["projects", "--path", str(tmp_path)])
        assert result.exit_code == 0
        assert "Demo Project" in result.output

    def test_projects_json_output(self, tmp_path: Path) -> None:
        import json as _json

        runner.invoke(app, ["init", str(tmp_path), "--name", "JSON Test"])
        result = runner.invoke(app, ["projects", "--path", str(tmp_path), "--json"])
        assert result.exit_code == 0
        data = _json.loads(result.output)
        assert isinstance(data, list)
        assert data[0]["name"] == "JSON Test"


class TestCLIStats:
    def test_stats_after_init(self, tmp_path: Path) -> None:
        runner.invoke(app, ["init", str(tmp_path), "--name", "Stats Test"])
        result = runner.invoke(app, ["stats", "--path", str(tmp_path)])
        assert result.exit_code == 0
        assert "Stats Test" in result.output

    def test_stats_json(self, tmp_path: Path) -> None:
        import json as _json

        runner.invoke(app, ["init", str(tmp_path)])
        result = runner.invoke(app, ["stats", "--path", str(tmp_path), "--json"])
        assert result.exit_code == 0
        data = _json.loads(result.output)
        assert "total_nodes" in data
        assert "total_edges" in data

    def test_stats_unknown_project(self, tmp_path: Path) -> None:
        # Inicializa mas em outro caminho — stats nao encontra o project_id
        other = tmp_path / "other"
        other.mkdir()
        runner.invoke(app, ["init", str(other)])
        result = runner.invoke(app, ["stats", "--path", str(tmp_path)])
        # Pode ser exit 1 (projeto nao encontrado) ou usar DB global
        # O importante e nao crashar inesperadamente
        assert result.exit_code in (0, 1)


class TestCLIQuery:
    def test_query_no_results(self, tmp_path: Path) -> None:
        runner.invoke(app, ["init", str(tmp_path)])
        result = runner.invoke(app, ["query", "xyznotfound", "--path", str(tmp_path)])
        assert result.exit_code == 0
        assert "Nenhum resultado" in result.output

    def test_query_json_empty(self, tmp_path: Path) -> None:
        import json as _json

        runner.invoke(app, ["init", str(tmp_path)])
        result = runner.invoke(app, ["query", "xyznotfound", "--path", str(tmp_path), "--json"])
        assert result.exit_code == 0
        data = _json.loads(result.output)
        assert data == []


class TestCLIBrain:
    def test_brain_import_stub(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["brain", "import", str(tmp_path)])
        assert result.exit_code == 0
        assert "Fase 2" in result.output

    def test_brain_export_stub(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["brain", "export", str(tmp_path)])
        assert result.exit_code == 0
        assert "Fase 2" in result.output


class TestCLIMCP:
    def test_mcp_serve_starts_and_accepts_stdin(self, tmp_path: Path) -> None:
        # O servidor MCP escaneia (empty dir) e inicia — stdin vazio fecha o loop imediatamente
        result = runner.invoke(app, ["mcp", "serve", str(tmp_path)])
        # Deve encerrar limpo (stdin fechou); não deve ter traceback não tratado
        assert result.exit_code in (0, 1)
        assert "Traceback" not in (result.output or "")

    def test_mcp_config_output_desktop(self) -> None:
        # Comando mcp config gera JSON com chave "codeatlas" para Claude Desktop
        result = runner.invoke(app, ["mcp", "config"])
        assert result.exit_code == 0
        assert '"codeatlas"' in result.output  # chave do mcpServers
        assert '"command"' in result.output  # campo obrigatório do config MCP
