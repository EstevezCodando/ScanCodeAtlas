"""Exporta o grafo como diagrama Mermaid (.mmd)."""

from __future__ import annotations

import re
from pathlib import Path

from codeatlas.core.models import EdgeType, Graph, Node, NodeType

# Tipos de nós que aparecem no diagrama (evita poluir com imports)
DIAGRAM_NODE_TYPES = {
    NodeType.MODULE,
    NodeType.CLASS,
    NodeType.FUNCTION,
    NodeType.METHOD,
    NodeType.NOTE,
    NodeType.CONCEPT,
    NodeType.DECISION,
}

EDGE_LABELS = {
    EdgeType.CALLS: "calls",
    EdgeType.IMPORTS: "imports",
    EdgeType.DEFINES: "defines",
    EdgeType.CONTAINS: "contains",
    EdgeType.IMPLEMENTS: "implements",
    EdgeType.EXTENDS: "extends",
    EdgeType.TESTS: "tests",
    EdgeType.LINKS_TO: "links",
    EdgeType.DOCUMENTS: "docs",
}

# Estilos por tipo de nó
NODE_STYLES = {
    NodeType.CLASS: ":::classNode",
    NodeType.FUNCTION: ":::funcNode",
    NodeType.METHOD: ":::methodNode",
    NodeType.MODULE: ":::moduleNode",
    NodeType.NOTE: ":::noteNode",
    NodeType.CONCEPT: ":::conceptNode",
    NodeType.DECISION: ":::decisionNode",
}


def _safe_id(node_id: str) -> str:
    """Converte node_id para ID válido em Mermaid (sem chars especiais)."""
    return re.sub(r"[^a-zA-Z0-9_]", "_", node_id)[:60]


def _safe_label(label: str) -> str:
    """Escapa aspas no label Mermaid."""
    return label.replace('"', "'")[:50]


class MermaidExporter:
    """Exporta Graph como diagrama Mermaid flowchart."""

    def export(
        self,
        graph: Graph,
        output_path: Path,
        max_nodes: int = 80,
        include_types: set[NodeType] | None = None,
    ) -> Path:
        """
        Exporta diagrama Mermaid.

        Args:
            max_nodes: limita o número de nós (grafos grandes ficam ilegíveis)
            include_types: filtra tipos de nós (padrão: classes + funções + notas)
        """
        include = include_types or DIAGRAM_NODE_TYPES

        # Filtra nós relevantes
        nodes = [n for n in graph.nodes.values() if n.type in include]

        # Se houver muitos nós, prioriza por tipo
        if len(nodes) > max_nodes:
            priority = [NodeType.CLASS, NodeType.MODULE, NodeType.NOTE, NodeType.DECISION]
            nodes_by_priority = []
            for nt in priority:
                nodes_by_priority.extend([n for n in nodes if n.type == nt])
            remaining = [n for n in nodes if n not in nodes_by_priority]
            nodes = (nodes_by_priority + remaining)[:max_nodes]

        node_ids = {n.id for n in nodes}

        # Filtra arestas entre nós selecionados
        edges = [
            e
            for e in graph.edges
            if e.source_id in node_ids and e.target_id in node_ids and e.type in EDGE_LABELS
        ]

        lines = [
            "```mermaid",
            "flowchart TD",
            "",
            "    %% Estilos",
            "    classDef classNode fill:#4A90D9,stroke:#2c6fad,color:#fff",
            "    classDef funcNode fill:#50C878,stroke:#2d8a50,color:#fff",
            "    classDef methodNode fill:#90EE90,stroke:#4a8f4a,color:#000",
            "    classDef moduleNode fill:#9B59B6,stroke:#6c3483,color:#fff",
            "    classDef noteNode fill:#F4D03F,stroke:#b7950b,color:#000",
            "    classDef conceptNode fill:#F0A500,stroke:#b07a00,color:#000",
            "    classDef decisionNode fill:#E74C3C,stroke:#a93226,color:#fff",
            "",
            "    %% Nos",
        ]

        for node in nodes:
            nid = _safe_id(node.id)
            label = _safe_label(node.label)
            style = NODE_STYLES.get(node.type, "")
            shape = self._node_shape(node, nid, label)
            lines.append(f"    {shape}{style}")

        lines.append("")
        lines.append("    %% Arestas")

        for edge in edges:
            src = _safe_id(edge.source_id)
            tgt = _safe_id(edge.target_id)
            label = EDGE_LABELS.get(edge.type, edge.type.value)
            lines.append(f"    {src} -->|{label}| {tgt}")

        lines.append("```")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text("\n".join(lines), encoding="utf-8")
        return output_path

    def _node_shape(self, node: Node, nid: str, label: str) -> str:
        """Escolhe formato de nó Mermaid por tipo."""
        if node.type == NodeType.CLASS:
            return f'{nid}["{label}"]'
        elif node.type in (NodeType.FUNCTION, NodeType.METHOD):
            return f'{nid}("{label}")'
        elif node.type == NodeType.MODULE:
            return f'{nid}[/"{label}"\\]'
        elif node.type in (NodeType.NOTE, NodeType.CONCEPT):
            return f'{nid}{{"{label}"}}'
        elif node.type == NodeType.DECISION:
            return f'{nid}>"{label}"]'
        else:
            return f'{nid}["{label}"]'
