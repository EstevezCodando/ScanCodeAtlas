"""Exporta o grafo no formato Cytoscape.js JSON (para visualização web)."""

from __future__ import annotations

import json
from pathlib import Path

from codeatlas.core.models import Graph, NodeType

# Cores por tipo de nó (Cytoscape stylesheet)
NODE_COLORS = {
    NodeType.PROJECT: "#2C3E50",
    NodeType.FILE: "#95A5A6",
    NodeType.MODULE: "#9B59B6",
    NodeType.CLASS: "#2980B9",
    NodeType.FUNCTION: "#27AE60",
    NodeType.METHOD: "#52BE80",
    NodeType.VARIABLE: "#AAB7B8",
    NodeType.IMPORT: "#E67E22",
    NodeType.CONTRACT: "#1ABC9C",
    NodeType.ENDPOINT: "#F39C12",
    NodeType.TEST: "#E74C3C",
    NodeType.NOTE: "#F1C40F",
    NodeType.CONCEPT: "#F0A500",
    NodeType.DECISION: "#C0392B",
    NodeType.INTERACTION: "#8E44AD",
    NodeType.STUDY: "#2471A3",
    NodeType.PRACTICE: "#148F77",
    NodeType.USE_CASE: "#1A5276",
    NodeType.TAG: "#717D7E",
}


class CytoscapeExporter:
    """
    Exporta Graph para Cytoscape.js JSON.

    O formato é compatível com Cytoscape.js e pode ser carregado
    diretamente pelo frontend (Fase 4).

    Formato:
    {
      "elements": {
        "nodes": [{ "data": { "id": ..., "label": ..., ... } }],
        "edges": [{ "data": { "id": ..., "source": ..., "target": ..., ... } }]
      },
      "style": [...]
    }
    """

    def export(self, graph: Graph, output_path: Path) -> Path:
        nodes = []
        for node in graph.nodes.values():
            nodes.append(
                {
                    "data": {
                        "id": node.id,
                        "label": node.label,
                        "type": node.type.value,
                        "file_path": node.file_path or "",
                        "line_start": node.line_start or 0,
                        "signature": node.signature or "",
                        "docstring": (node.docstring or "")[:200],
                        "tags": node.tags,
                        "color": NODE_COLORS.get(node.type, "#BDC3C7"),
                        "is_test": bool(node.metadata.get("is_test")),
                    },
                    "classes": node.type.value,
                }
            )

        edges = []
        for edge in graph.edges:
            edges.append(
                {
                    "data": {
                        "id": edge.id,
                        "source": edge.source_id,
                        "target": edge.target_id,
                        "type": edge.type.value,
                        "weight": edge.weight,
                    },
                    "classes": edge.type.value,
                }
            )

        stylesheet = self._build_stylesheet()

        data = {
            "project_id": graph.project_id,
            "name": graph.name,
            "stats": graph.stats,
            "elements": {
                "nodes": nodes,
                "edges": edges,
            },
            "style": stylesheet,
        }

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return output_path

    def _build_stylesheet(self) -> list[dict]:
        """Gera stylesheet Cytoscape.js por tipo de nó."""
        base: list[dict] = [
            {
                "selector": "node",
                "style": {
                    "label": "data(label)",
                    "background-color": "data(color)",
                    "color": "#fff",
                    "font-size": "12px",
                    "text-valign": "center",
                    "text-halign": "center",
                    "width": 40,
                    "height": 40,
                    "border-width": 2,
                    "border-color": "#2C3E50",
                },
            },
            {
                "selector": "edge",
                "style": {
                    "label": "data(type)",
                    "curve-style": "bezier",
                    "target-arrow-shape": "triangle",
                    "line-color": "#95A5A6",
                    "target-arrow-color": "#95A5A6",
                    "font-size": "9px",
                    "width": 1.5,
                    "opacity": 0.7,
                },
            },
        ]

        # Estilos específicos por tipo
        type_styles = [
            (
                "node.class",
                {"background-color": "#2980B9", "shape": "rectangle", "width": 60, "height": 40},
            ),
            ("node.function", {"background-color": "#27AE60", "shape": "ellipse"}),
            (
                "node.method",
                {"background-color": "#52BE80", "shape": "ellipse", "width": 35, "height": 35},
            ),
            (
                "node.module",
                {"background-color": "#9B59B6", "shape": "hexagon", "width": 50, "height": 50},
            ),
            ("node.note", {"background-color": "#F1C40F", "shape": "diamond", "color": "#000"}),
            ("node.decision", {"background-color": "#C0392B", "shape": "pentagon"}),
            ("node.test", {"background-color": "#E74C3C", "shape": "triangle"}),
            ("edge.calls", {"line-color": "#27AE60", "target-arrow-color": "#27AE60"}),
            (
                "edge.imports",
                {"line-color": "#E67E22", "target-arrow-color": "#E67E22", "line-style": "dashed"},
            ),
            ("edge.defines", {"line-color": "#9B59B6", "target-arrow-color": "#9B59B6"}),
            (
                "edge.links_to",
                {"line-color": "#F1C40F", "target-arrow-color": "#F1C40F", "line-style": "dotted"},
            ),
        ]

        for selector, style in type_styles:
            base.append({"selector": selector, "style": style})

        return base
