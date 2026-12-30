"""Ordena problemas pela gravidade e pela centralidade do código em que estão."""

from __future__ import annotations

from collections import Counter
from typing import Any

from codeatlas.analyzers.code_quality import Issue
from codeatlas.core.paths import node_file_path

# Arestas que contam como "grau" (proxy de centralidade de um nó).
_DEGREE_EDGES = frozenset({"calls", "contains", "defines", "imports", "depends_on"})
_SEVERITY_RANK = {"critical": 3, "warning": 2, "info": 1}


def rank_issues(issues: list[Issue], graph: dict[str, Any]) -> list[Issue]:
    """Problemas do mais para o menos importante (severidade × grau do nó no grafo)."""
    node_degree: Counter[str] = Counter()
    for edge in graph.get("edges", []):
        if edge.get("type") in _DEGREE_EDGES:
            node_degree.update(edge[end] for end in ("source", "target") if edge.get(end))
    degree = {
        (node_file_path(node), int(node["line_start"])): node_degree[node.get("id")]
        for node in graph.get("nodes", [])
        if node.get("line_start")
    }

    def score(issue: Issue) -> float:
        place = ((issue.file_path or "").replace("\\", "/"), issue.line_start or 0)
        return _SEVERITY_RANK.get(issue.severity.value, 1) * (1.0 + degree.get(place, 0) / 5.0)

    return sorted(issues, key=score, reverse=True)
