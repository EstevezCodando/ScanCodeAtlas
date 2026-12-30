"""Índice de classes e métodos Java, para resolver tipos pelo nome simples."""

from __future__ import annotations

from collections import defaultdict

from codeatlas.core.models import Graph, Node, NodeType
from codeatlas.parsers.base import ParseResult


class JavaIndex:
    """Com nomes simples repetidos, decide pelo import ou pelo pacote; senão, não adivinha."""

    def __init__(self, graph: Graph) -> None:
        self._types: dict[str, dict[str, Node]] = defaultdict(dict)
        self._methods: dict[tuple[str, str], Node] = {}
        for node in graph.nodes.values():
            if not (node.file_path or "").endswith(".java"):
                continue
            if node.type in (NodeType.CLASS, NodeType.CONTRACT):
                self._types[node.label][str(node.metadata.get("qualified_name", ""))] = node
            elif node.type in (NodeType.METHOD, NodeType.FUNCTION):
                parent = str(node.metadata.get("parent", ""))
                self._methods.setdefault((parent, node.label), node)

    def type_named(self, source: ParseResult, name: str) -> Node | None:
        """Classe ou contrato que ``name`` indica no arquivo ``source``."""
        candidates = self._types.get(name, {})
        if len(candidates) < 2:
            return next(iter(candidates.values()), None)
        imports = {item.module_name for item in source.imports}
        packages = {s.parent or s.qualified_name.rpartition(".")[0] for s in source.symbols
                    if s.kind in ("class", "contract")}  # fmt: skip
        for scope in (
            lambda q: q in imports,
            lambda q: q.rpartition(".")[0] in packages,
            lambda q: f"{q.rpartition('.')[0]}.*" in imports,
        ):
            if len(chosen := [node for q, node in candidates.items() if scope(q)]) == 1:
                return chosen[0]
        return None

    def method(self, source: ParseResult, type_name: str, method: str) -> Node | None:
        owner = self.type_named(source, type_name)
        if owner is None:
            return None
        return self._methods.get((str(owner.metadata.get("qualified_name", "")), method))
