"""
Extractor de símbolos: converte ParseResult → Nodes com IDs canônicos.

O ID canônico segue o padrão:
    {type}:{file_path}::{qualified_name}

Exemplos:
    function:src/auth.py::auth.authenticate
    class:src/auth.py::auth.AuthService
    method:src/auth.py::auth.AuthService.login
    variable:src/auth.py::auth.SECRET_KEY
    import:src/auth.py::os
    module:src/auth.py::auth
    note:docs/decisions.md::note:docs/decisions.md
"""

from __future__ import annotations

import re

from codeatlas.core.models import Node, NodeType
from codeatlas.parsers.base import ImportInfo, ParseResult, SymbolInfo

# Reconhece arquivos de teste: test_*.py, *_test.py ou qualquer arquivo sob tests/ ou test/.
_TEST_FILE_RE = re.compile(r"(^|/)(tests?)/|(^|/)test_[^/]*$|_test\.[^/.]+$", re.IGNORECASE)


def is_test_file(file_path: str | None) -> bool:
    """True se o caminho aparenta ser um arquivo de teste (pytest/unittest)."""
    if not file_path:
        return False
    return bool(_TEST_FILE_RE.search(file_path.replace("\\", "/")))


def is_test_symbol(file_path: str | None, name: str | None) -> bool:
    """True se o símbolo é um teste: arquivo de teste OU função/método ``test_*``."""
    if is_test_file(file_path):
        return True
    return name is not None and name.startswith("test_")


_KIND_TO_NODE_TYPE: dict[str, NodeType] = {
    "module": NodeType.MODULE,
    "class": NodeType.CLASS,
    "contract": NodeType.CONTRACT,
    "endpoint": NodeType.ENDPOINT,
    "function": NodeType.FUNCTION,
    "method": NodeType.METHOD,
    "variable": NodeType.VARIABLE,
    "import": NodeType.IMPORT,
    "note": NodeType.NOTE,
    "concept": NodeType.CONCEPT,
}


def make_node_id(kind: str, file_path: str, qualified_name: str) -> str:
    """
    Gera ID canônico estável.

    Para imports usamos: import:{file_path}::{module_name}
    Para notas: note:{file_path}
    Para código: {kind}:{file_path}::{qualified_name}
    """
    node_type = _KIND_TO_NODE_TYPE.get(kind, NodeType.FILE)
    return f"{node_type.value}:{file_path}::{qualified_name}"


def make_file_node_id(file_path: str) -> str:
    return f"file:{file_path}"


def make_import_node_id(file_path: str, module_name: str) -> str:
    return f"import:{file_path}::{module_name}"


class SymbolExtractor:
    """
    Converte resultados de parse em listas de Node prontos para o grafo.

    Uso:
        extractor = SymbolExtractor()
        file_node, symbol_nodes, import_nodes = extractor.extract(parse_result)
    """

    def extract(self, result: ParseResult) -> tuple[Node, list[Node], list[Node]]:
        """
        Retorna:
            (file_node, symbol_nodes, import_nodes)

        file_node    — nó do tipo FILE representando o arquivo
        symbol_nodes — nós de módulo, classe, função, método, variável, nota
        import_nodes — nós de import
        """
        file_node = self._make_file_node(result)
        symbol_nodes = self._extract_symbols(result)
        import_nodes = self._extract_imports(result)
        return file_node, symbol_nodes, import_nodes

    # ── File node ─────────────────────────────────────────────────────────────

    def _make_file_node(self, result: ParseResult) -> Node:
        label = result.file_path.split("/")[-1]
        is_test = is_test_file(result.file_path)
        return Node(
            id=make_file_node_id(result.file_path),
            type=NodeType.FILE,
            label=label,
            file_path=result.file_path,
            line_start=1,
            tags=["test"] if is_test else [],
            metadata={"language": result.language, "is_test": is_test},
        )

    # ── Symbol nodes ──────────────────────────────────────────────────────────

    def _extract_symbols(self, result: ParseResult) -> list[Node]:
        nodes = []
        for sym in result.symbols:
            node = self._symbol_to_node(sym)
            if node:
                nodes.append(node)
        return nodes

    def _symbol_to_node(self, sym: SymbolInfo) -> Node | None:
        node_type = _KIND_TO_NODE_TYPE.get(sym.kind)
        if node_type is None:
            return None

        node_id = make_node_id(sym.kind, sym.file_path, sym.qualified_name)

        is_test = is_test_symbol(sym.file_path, sym.name)
        tags = list(sym.tags)
        if is_test and "test" not in tags:
            tags.append("test")

        return Node(
            id=node_id,
            type=node_type,
            label=sym.name,
            file_path=sym.file_path,
            line_start=sym.line_start,
            line_end=sym.line_end,
            signature=sym.signature or None,
            docstring=sym.docstring[:500] if sym.docstring else None,
            tags=tags,
            metadata={
                **sym.metadata,
                "qualified_name": sym.qualified_name,
                "parent": sym.parent,
                "decorators": sym.decorators,
                "is_async": sym.is_async,
                "is_property": sym.is_property,
                "is_test": is_test,
            },
        )

    # ── Import nodes ──────────────────────────────────────────────────────────

    def _extract_imports(self, result: ParseResult) -> list[Node]:
        seen: set[str] = set()
        nodes = []
        for imp in result.imports:
            node = self._import_to_node(imp)
            if node and node.id not in seen:
                seen.add(node.id)
                nodes.append(node)
        return nodes

    def _import_to_node(self, imp: ImportInfo) -> Node | None:
        if not imp.module_name:
            return None

        node_id = make_import_node_id(imp.file_path, imp.module_name)
        label = imp.alias if imp.alias else imp.module_name

        return Node(
            id=node_id,
            type=NodeType.IMPORT,
            label=label,
            file_path=imp.file_path,
            line_start=imp.line,
            metadata={
                "module_name": imp.module_name,
                "alias": imp.alias,
                "names": imp.names,
                "is_relative": imp.is_relative,
                "level": imp.level,
            },
        )
