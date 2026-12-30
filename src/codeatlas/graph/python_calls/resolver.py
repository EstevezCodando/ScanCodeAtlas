"""Alvo de cada chamada feita no projeto."""

from __future__ import annotations

import ast
import datetime
import io
import logging
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

from codeatlas.graph.python_calls.bindings import ScopeBinder
from codeatlas.graph.python_calls.model import (
    FileCalls,
    Function,
    Module,
    ResolvedCall,
    Scope,
    own_nodes,
    tree_body,
)
from codeatlas.graph.python_calls.symbols import SymbolTable
from codeatlas.graph.python_calls.types import TypeInference
from codeatlas.symbols.extractor import is_test_file

# Métodos de tipos nativos: o nome sozinho não indica um método do projeto.
_NATIVE_METHODS = frozenset(
    name
    for native in (
        *(str, bytes, int, float, list, dict, set, tuple, BaseException, Path),
        *(io.TextIOWrapper, io.BytesIO, datetime.datetime, datetime.timedelta),
        *(re.Pattern, re.Match, sqlite3.Connection, sqlite3.Cursor, logging.Logger),
    )
    for name in dir(native)
)


class PythonCallResolver:
    """Resolve as chamadas de um conjunto de arquivos Python.

    Uso:
        resolver = PythonCallResolver([("src/a.py", codigo), ...])
        for file_path, found in resolver.resolve().items(): ...
    """

    def __init__(self, sources: Iterable[tuple[str, str]]) -> None:
        self._possible: set[tuple[str, str, str]] = set()  # do arquivo em resolução
        self._symbols = SymbolTable(sources)
        self._types = TypeInference(self._symbols)
        self._binder = ScopeBinder(self._symbols, self._types)
        self._binder.bind_all()

    def resolve(self, files: set[str] | None = None) -> dict[str, FileCalls]:
        """Chamadas feitas dentro de funções e métodos, por arquivo e sem repetir alvo.

        Com ``files``, resolve só esses; os demais entram apenas como contexto.
        """
        found: dict[str, FileCalls] = defaultdict(FileCalls)
        for func in self._symbols.functions.values():
            file_path = func.scope.module.file_path
            if files is None or file_path in files:
                self._possible = found[file_path].possible_targets
                found[file_path].calls.extend(self._calls_of(func))
        return dict(found)

    def _calls_of(self, func: Function) -> Iterable[ResolvedCall]:
        caller = self._func_key(func)
        calls: dict[tuple[str, str, str], ResolvedCall] = {}
        for target, line, how in self._calls_in(func.node, func.scope):
            known = calls.get(target)
            if target == caller or (known and (known.resolution == "static" or how != "static")):
                continue
            calls[target] = ResolvedCall(caller, target, line, how)
        for fixture in self._binder.fixtures_used(func):
            target = self._func_key(fixture)
            calls.setdefault(target, ResolvedCall(caller, target, func.node.lineno, "fixture"))
        return calls.values()

    def _calls_in(
        self, owner: ast.AST, scope: Scope
    ) -> Iterator[tuple[tuple[str, str, str], int, str]]:
        for node in own_nodes(tree_body(owner)):
            if isinstance(node, ast.Lambda):
                inner = Scope(scope.module, scope.qname, scope)
                inner.names = {a.arg: None for a in ast.walk(node.args) if isinstance(a, ast.arg)}
                yield from self._calls_in(node, inner)
            elif isinstance(node, ast.Call):
                for target, how in self._targets(node, scope):
                    yield target, node.lineno, how
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                base = self._types.infer(node.value, scope)
                if base and base.kind in ("instance", "super"):
                    method = self._types.find_method(base, node.attr)
                    if method and method.is_property:
                        yield self._func_key(method), node.lineno, "static"

    def _targets(self, call: ast.Call, scope: Scope) -> Iterator[tuple[tuple[str, str, str], str]]:
        value = self._types.infer(call.func, scope)
        if value is None:
            if isinstance(call.func, ast.Attribute):
                yield from self._targets_by_name(call.func.attr, scope.module)
        elif value.kind == "func":
            func = self._symbols.functions[value.name]
            yield self._func_key(func), "static"
            self._mark_overrides(func)
        elif value.kind == "class":
            cls = self._symbols.classes[value.name]
            yield ("class", cls.scope.module.file_path, cls.qname), "static"
            init = self._types.find_method(value, "__init__")
            if init:
                yield self._func_key(init), "static"
        elif value.kind == "instance":
            method = self._types.find_method(value, "__call__")
            if method:
                yield self._func_key(method), "static"

    def _targets_by_name(
        self, name: str, module: Module
    ) -> Iterator[tuple[tuple[str, str, str], str]]:
        """Receptor de tipo desconhecido: só liga se o nome for único no projeto."""
        if name in _NATIVE_METHODS:
            return
        candidates = [f for f in self._symbols.methods.get(name, []) if self._visible(f, module)]
        if len(candidates) == 1:
            yield self._func_key(candidates[0]), "name"
        else:
            self._possible.update(self._func_key(f) for f in candidates)

    @staticmethod
    def _visible(func: Function, module: Module) -> bool:
        """Código de produção não chama métodos definidos em testes."""
        return is_test_file(module.file_path) or not is_test_file(func.scope.module.file_path)

    def _mark_overrides(self, func: Function) -> None:
        """Chamar um método da base pode executar a versão de qualquer subclasse."""
        queue = list(self._types.subclasses.get(func.scope.owner, ())) if func.scope.owner else []
        seen: set[str] = set()
        while queue:
            cls = queue.pop()
            if cls in seen:
                continue
            seen.add(cls)
            override = self._symbols.functions.get(f"{cls}.{func.node.name}")
            if override:
                self._possible.add(self._func_key(override))
            queue.extend(self._types.subclasses.get(cls, ()))

    @staticmethod
    def _func_key(func: Function) -> tuple[str, str, str]:
        return func.kind, func.scope.module.file_path, func.qname
