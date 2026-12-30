"""Projeto em análise e dados compartilhados pelas etapas de uma execução."""

from __future__ import annotations

import hashlib
from functools import cached_property
from pathlib import Path
from typing import Any

from codeatlas.core.models import Graph
from codeatlas.core.sqlite_backend import SQLiteBackend
from codeatlas.graph.incremental import AnalysisCache
from codeatlas.pipeline.contracts import load_graph, load_graph_dict
from codeatlas.scanner.file_scanner import FileIndex, FileScanner

DB_FILE = "atlas.db"
_DEFAULT_IGNORE = (
    "# Padroes de arquivos ignorados pelo scanner (sintaxe .gitignore)\n"
    "__pycache__/\n*.pyc\n.git/\n.venv/\nvenv/\nenv/\n"
    "node_modules/\ndist/\nbuild/\n.codeatlas/\n*.egg-info/\n"
)


def project_id_from_path(path: Path) -> str:
    """Identificador estável do projeto: nome da pasta e hash curto do caminho absoluto."""
    root = path.resolve()
    slug = root.name.lower().replace(" ", "-")
    return f"{slug}-{hashlib.sha1(str(root).encode()).hexdigest()[:8]}"


def prepare_atlas(atlas_dir: Path) -> None:
    """Cria a pasta do atlas e o arquivo de padrões ignorados, se faltarem."""
    atlas_dir.mkdir(parents=True, exist_ok=True)
    ignore_file = atlas_dir / ".codeatlas-ignore"
    if not ignore_file.exists():
        ignore_file.write_text(_DEFAULT_IGNORE, encoding="utf-8")


class Context:
    """Dados de uma execução, carregados só quando uma etapa precisa deles.

    Nome e descrição vêm do que foi informado em ``codeatlas init``.
    """

    def __init__(
        self,
        atlas_dir: Path,
        project_id: str | None = None,
        cache: AnalysisCache | None = None,
    ) -> None:
        self.atlas_dir = Path(atlas_dir)
        self.root = self.atlas_dir.parent
        self.project_id = project_id or project_id_from_path(self.root)
        self.name, self.description = self._project_info()
        if cache is not None:
            self.cache = cache

    def _project_info(self) -> tuple[str, str]:
        if (self.atlas_dir / DB_FILE).exists():
            with SQLiteBackend(self.atlas_dir / DB_FILE) as backend:
                info = backend.project_info(self.project_id)
            if info:
                return info
        return self.root.resolve().name, ""

    @cached_property
    def cache(self) -> AnalysisCache:
        return AnalysisCache.load(self.atlas_dir)

    @cached_property
    def index(self) -> FileIndex:
        return FileScanner(self.root, count_lines=False).scan()

    @cached_property
    def sources_digest(self) -> str:
        """Identifica o conteúdo atual dos arquivos do projeto."""
        return self.cache.digest(self.index)

    @cached_property
    def graph(self) -> Graph:
        return load_graph(self.atlas_dir)

    @cached_property
    def graph_dict(self) -> dict[str, Any]:
        return load_graph_dict(self.atlas_dir)

    def structure_changed(self, graph: Graph) -> None:
        """Passa a usar o grafo recém-gravado e os fontes como foram lidos para gerá-lo."""
        self.graph = graph
        self.__dict__.pop("graph_dict", None)
        self.sources_digest = self.cache.read_digest()
