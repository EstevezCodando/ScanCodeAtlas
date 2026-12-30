"""O que a revisão lê do projeto: arquivos, símbolos, relações e decisões registradas."""

from __future__ import annotations

from collections import defaultdict
from functools import cached_property
from pathlib import Path
from typing import Any

from codeatlas.agents.evidence import find_quote
from codeatlas.core.paths import node_file_path
from codeatlas.memory.notes import NOTES_FILE, Note, NoteStore
from codeatlas.pipeline import Context

_SYMBOLS = ("function", "method", "class", "contract")


def _shown(store: NoteStore, notes: list[Note]) -> list[dict[str, Any]]:
    """O essencial de cada nota, para caber no material dos agentes."""
    return [
        {"content": note.content[:400], "status": store.status(note), "about": item["target"]}
        for note in notes
        for item in note.about[:1]
    ]


class ProjectView:
    """Leitura do mapa, do código e das notas de um projeto já analisado."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self._sources: dict[str, str] = {}

    # ── Código e grafo ───────────────────────────────────────────────────────

    @cached_property
    def files(self) -> list[str]:
        """Arquivos do projeto que estão no mapa."""
        nodes = self.ctx.graph_dict["nodes"]
        return sorted({node_file_path(n) for n in nodes if n["type"] == "file"} - {""})

    @cached_property
    def symbols(self) -> dict[str, dict[str, Any]]:
        """Funções, métodos e classes, por ID."""
        return {n["id"]: n for n in self.ctx.graph_dict["nodes"] if n["type"] in _SYMBOLS}

    @cached_property
    def _symbols_by_file(self) -> dict[str, list[dict[str, Any]]]:
        by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for node in self.symbols.values():
            by_file[node_file_path(node)].append(node)
        return by_file

    def sources_of(self, edge_type: str, node_id: str) -> list[str]:
        """Quem aponta para o símbolo: ``calls`` dá os chamadores, ``tests`` dá os testes."""
        return self._incoming[edge_type].get(node_id, [])

    @cached_property
    def _incoming(self) -> dict[str, dict[str, list[str]]]:
        incoming: dict[str, dict[str, set[str]]] = {"calls": {}, "tests": {}}
        for edge in self.ctx.graph_dict["edges"]:
            if edge["type"] in incoming:
                incoming[edge["type"]].setdefault(edge["target"], set()).add(edge["source"])
        return {k: {t: sorted(s) for t, s in v.items()} for k, v in incoming.items()}

    def source(self, file: str) -> str:
        """Texto atual de um arquivo do mapa. Vazio se não puder ser lido."""
        if file not in self._sources:
            root = self.ctx.root.resolve()
            path: Path = (root / file).resolve()
            text = ""
            if file in self.files and path.is_relative_to(root):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
            self._sources[file] = text
        return self._sources[file]

    def locate(self, evidence: dict[str, Any]) -> tuple[int, int] | None:
        """Linhas do trecho citado no código atual."""
        source = self.source(evidence["file"])
        return find_quote(source, evidence["quote"], evidence.get("line"))

    def symbol_at(self, file: str, line: int) -> dict[str, Any] | None:
        """Menor símbolo que contém a linha."""
        around = [
            n
            for n in self._symbols_by_file.get(file, [])
            if (n.get("line_start") or 0) <= line <= (n.get("line_end") or 0)
        ]
        return min(around, key=lambda n: n["line_end"] - n["line_start"], default=None)

    # ── Memória ──────────────────────────────────────────────────────────────

    @cached_property
    def _notes(self) -> NoteStore | None:
        if not (self.ctx.atlas_dir / NOTES_FILE).exists():
            return None  # evita carregar o grafo à toa
        return NoteStore(self.ctx.atlas_dir, self.ctx.graph.nodes)

    def decisions_about(self, target: str) -> list[dict[str, Any]]:
        """Decisões e notas sobre um símbolo, a classe e o arquivo dele."""
        return _shown(self._notes, self._notes.for_code(target)) if self._notes else []

    def decisions_in(self, files: list[str]) -> list[dict[str, Any]]:
        """Decisões e notas ligadas a algum destes arquivos."""
        if self._notes is None:
            return []
        wanted = set(files)
        found = [n for n in self._notes.active() if wanted & {i["file"] for i in n.about}]
        return _shown(self._notes, found)
