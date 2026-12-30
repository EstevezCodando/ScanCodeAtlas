"""Exporta o grafo como JSON estruturado."""

from __future__ import annotations

import json
from pathlib import Path

from codeatlas.core.files import write_atomic
from codeatlas.core.models import Graph


class JsonExporter:
    """Exporta Graph para JSON legível e completo."""

    def export(self, graph: Graph, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)

        data = {
            "project_id": graph.project_id,
            "name": graph.name,
            "description": graph.description,
            "stats": graph.stats,
            "nodes": [
                {
                    "id": n.id,
                    "type": n.type.value,
                    "label": n.label,
                    "file_path": n.file_path,
                    "line_start": n.line_start,
                    "line_end": n.line_end,
                    "signature": n.signature,
                    "docstring": n.docstring,
                    "tags": n.tags,
                    "metadata": n.metadata,
                }
                for n in graph.nodes.values()
            ],
            "edges": [
                {
                    "id": e.id,
                    "source": e.source_id,
                    "target": e.target_id,
                    "type": e.type.value,
                    "weight": e.weight,
                    **({"metadata": e.metadata} if e.metadata else {}),
                }
                for e in graph.edges
            ],
        }

        write_atomic(output_path, json.dumps(data, indent=2, ensure_ascii=False))
        return output_path

    def export_symbols(self, graph: Graph, output_path: Path) -> Path:
        """Exporta apenas símbolos (funções, classes, métodos) — para índice rápido."""
        from codeatlas.core.models import NodeType

        symbol_types = {
            NodeType.FUNCTION,
            NodeType.METHOD,
            NodeType.CLASS,
            NodeType.MODULE,
            NodeType.VARIABLE,
        }

        symbols = [
            {
                "id": n.id,
                "type": n.type.value,
                "label": n.label,
                "file_path": n.file_path,
                "line_start": n.line_start,
                "signature": n.signature,
                "docstring": (n.docstring or "")[:200],
                "qualified_name": n.metadata.get("qualified_name", ""),
            }
            for n in graph.nodes.values()
            if n.type in symbol_types
        ]

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(symbols, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return output_path
