"""Tipos de parâmetros e variáveis locais em cada escopo."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from codeatlas.graph.python_calls.model import (
    EXTERNAL,
    Function,
    Scope,
    Value,
    defines_members,
    own_nodes,
    tree_body,
)
from codeatlas.graph.python_calls.symbols import SymbolTable
from codeatlas.graph.python_calls.types import TypeInference


class ScopeBinder:
    """Preenche ``Scope.names``, do módulo para as funções."""

    def __init__(self, symbols: SymbolTable, types: TypeInference) -> None:
        self._symbols = symbols
        self._types = types

    def bind_all(self) -> None:
        """Preenche todos os escopos.

        Primeiro o que define atributos, depois os atributos, depois o resto: assim o
        resultado não depende de quais outras funções estão presentes.
        """
        functions = self._symbols.functions.values()
        for module in self._symbols.modules.values():
            self._bind_locals(module.tree, module.scope)
        for func in functions:  # variáveis locais dependem dos parâmetros
            self._bind_parameters(func)
        members = [f for f in functions if defines_members(f.node)]
        for func in members:
            self._bind_locals(func.node, func.scope)
        for cls in self._symbols.classes.values():
            self._types.attributes(cls)
        done = {id(f) for f in members}
        for func in functions:
            if id(func) not in done:
                self._bind_locals(func.node, func.scope)

    def _bind_parameters(self, func: Function) -> None:
        args = func.node.args
        positional = [*args.posonlyargs, *args.args]
        for arg in [*positional, *args.kwonlyargs]:
            value = self._types.annotation(arg.annotation, func.scope)
            fixture = self._fixture(arg.arg, func) if value is None else None
            func.scope.names[arg.arg] = self._types.return_type(fixture) if fixture else value
        for extra in (args.vararg, args.kwarg):
            if extra:
                func.scope.names[extra.arg] = EXTERNAL  # tuple e dict
        if func.scope.owner and positional and "staticmethod" not in func.decorators:
            kind = "class" if "classmethod" in func.decorators else "instance"
            func.scope.names[positional[0].arg] = Value(kind, func.scope.owner)

    def _fixture(self, name: str, func: Function) -> Function | None:
        """Fixture do pytest que preenche o parâmetro ``name`` de um teste ou de outra fixture."""
        if not (func.node.name.startswith("test") or "fixture" in func.decorators):
            return None
        module = func.scope.module.name
        places = [func.scope.owner, module]
        folders = module.split(".")[:-1]
        places += [".".join([*folders[:i], "conftest"]) for i in range(len(folders), -1, -1)]
        for place in places:
            found = self._symbols.functions.get(f"{place}.{name}")
            if found and found is not func and "fixture" in found.decorators:
                return found
        return None

    def fixtures_used(self, func: Function) -> Iterator[Function]:
        args = func.node.args
        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
            fixture = self._fixture(arg.arg, func)
            if fixture:
                yield fixture

    def _bind_locals(self, owner: ast.AST, scope: Scope) -> None:
        """Tipos das variáveis locais, na ordem em que aparecem no código."""
        for node in own_nodes(tree_body(owner)):
            if isinstance(node, ast.Assign):
                value = self._types.infer(node.value, scope)
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self._merge(scope, target.id, value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                scope.names[node.target.id] = self._types.annotation(node.annotation, scope)
            elif isinstance(node, ast.NamedExpr):
                self._merge(scope, node.target.id, self._types.infer(node.value, scope))
            elif isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name):
                self._merge(
                    scope, node.optional_vars.id, self._types.infer(node.context_expr, scope)
                )
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                scope.names.setdefault(node.id, None)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                scope.names[node.name] = None

    @staticmethod
    def _merge(scope: Scope, name: str, value: Value | None) -> None:
        known = scope.names.get(name)
        if known is None:
            scope.names[name] = value
        elif value is not None and value != known:
            scope.names[name] = None  # tipos diferentes: melhor não afirmar
