"""Nomes declarados no projeto: módulos, funções, classes e imports."""

from __future__ import annotations

import ast
import builtins
import sys
from collections import defaultdict
from collections.abc import Iterable

from codeatlas.graph.python_calls.model import (
    EXTERNAL,
    Class,
    FuncDef,
    Function,
    Module,
    Scope,
    Value,
    own_nodes,
    tree_body,
)
from codeatlas.parsers.python_parser import _module_name_from_path

_MAX_HOPS = 8  # reexports encadeados


class SymbolTable:
    """Tudo o que os arquivos declaram e o significado de um nome em cada escopo."""

    def __init__(self, sources: Iterable[tuple[str, str]]) -> None:
        self.modules: dict[str, Module] = {}
        self.functions: dict[str, Function] = {}
        self.classes: dict[str, Class] = {}
        self.methods: dict[str, list[Function]] = defaultdict(list)
        self._module_cache: dict[str, str | None] = {}

        for file_path, source in sources:
            try:
                tree = ast.parse(source)
            except (SyntaxError, ValueError):
                continue
            module = Module(_module_name_from_path(file_path), file_path, tree)
            self.modules[module.name] = module
        for module in self.modules.values():
            self._declare(tree_body(module.tree), module.scope, module.name, in_class=False)

    def _declare(self, body: Iterable[ast.AST], scope: Scope, prefix: str, in_class: bool) -> None:
        """Registra funções, classes e imports de um escopo, incluindo os aninhados."""
        for node in own_nodes(body):
            if isinstance(node, FuncDef):
                qname = f"{prefix}.{node.name}"
                inner = Scope(scope.module, qname, scope, prefix if in_class else "")
                func = Function(qname, node, inner, "method" if in_class else "function")
                known = self.functions.get(qname)
                if known is None or not known.is_property:  # o getter vale mais que o setter
                    self.functions[qname] = func
                    if in_class:
                        self.methods[node.name].append(func)
                self._declare(tree_body(node), inner, qname, in_class=False)
            elif isinstance(node, ast.ClassDef):
                qname = f"{prefix}.{node.name}"
                self.classes[qname] = Class(qname, node, scope)
                self._declare(tree_body(node), scope, qname, in_class=True)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                self._declare_import(node, scope)

    def _declare_import(self, node: ast.Import | ast.ImportFrom, scope: Scope) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    scope.imports[alias.asname] = (alias.name, "")
                else:
                    top = alias.name.split(".")[0]
                    scope.imports[top] = (top, "")
            return
        source = node.module or ""
        if node.level:
            package = scope.module.name.split(".")[: -node.level]
            source = ".".join([*package, *([source] if source else [])])
        for alias in node.names:
            if alias.name == "*":
                scope.module.stars.append(source)
            else:
                scope.imports[alias.asname or alias.name] = (source, alias.name)

    def _find_module(self, dotted: str) -> str | None:
        """Nome interno do módulo importado como ``dotted``, ou None se for externo."""
        if dotted not in self._module_cache:
            self._module_cache[dotted] = self._search_module(dotted)
        return self._module_cache[dotted]

    def _search_module(self, dotted: str) -> str | None:
        if not dotted:
            return None
        names = (dotted, f"{dotted}.__init__")
        for name in names:
            if name in self.modules:
                return name
        if dotted.split(".")[0] in sys.stdlib_module_names:
            return None
        # Raiz de fontes em subpasta (ex.: backend/app.py importado como "app").
        found = [
            module
            for module in self.modules
            for name in names
            if module.endswith("." + name)
            and f"{module[: -len(name) - 1]}.__init__" not in self.modules
        ]
        return found[0] if len(found) == 1 else None

    def _is_namespace(self, dotted: str) -> bool:
        return bool(dotted) and any(m.startswith(dotted + ".") for m in self.modules)

    def _module_value(self, dotted: str) -> Value | None:
        if self._find_module(dotted) or self._is_namespace(dotted):
            return Value("module", dotted)
        return None

    def module_member(self, dotted: str, name: str, hops: int = 0) -> Value | None:
        """Símbolo ``name`` de um módulo do projeto, seguindo reexports."""
        module = self.modules.get(self._find_module(dotted) or "")
        if module is None or hops > _MAX_HOPS:
            return self._module_value(f"{dotted}.{name}")
        found = self.symbol(f"{module.name}.{name}")
        if found is None and name in module.scope.imports:
            found = self._imported(module.scope.imports[name], hops + 1)
        if found is None:
            found = module.scope.names.get(name)
        for star in module.stars if found is None else ():
            if self._find_module(star):
                found = found or self.module_member(star, name, hops + 1)
        return found or self._module_value(f"{dotted}.{name}")

    def _imported(self, binding: tuple[str, str], hops: int = 0) -> Value | None:
        source, name = binding
        if self._module_value(source) is None:
            return EXTERNAL
        return self.module_member(source, name, hops) if name else Value("module", source)

    def symbol(self, qname: str) -> Value | None:
        if qname in self.functions:
            return Value("func", qname)
        return Value("class", qname) if qname in self.classes else None

    def lookup(self, name: str, scope: Scope) -> Value | None:
        """Significado de um nome simples, do escopo mais interno para o mais externo."""
        current: Scope | None = scope
        while current is not None:
            found = self.symbol(f"{current.qname}.{name}")
            if found:
                return found
            if name in current.imports:
                return self._imported(current.imports[name])
            if name in current.names:
                return current.names[name]
            current = current.parent
        for star in scope.module.stars:
            if self._find_module(star):
                found = self.module_member(star, name)
                if found:
                    return found
        return EXTERNAL if hasattr(builtins, name) else None
