"""Tipos das expressões, a partir de anotações, atribuições e herança."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterator

from codeatlas.graph.python_calls.model import (
    EXTERNAL,
    Class,
    Function,
    Scope,
    Value,
    last_name,
    name_of,
    own_nodes,
)
from codeatlas.graph.python_calls.symbols import SymbolTable

# Funções nativas que devolvem um dos argumentos: o resultado pode ser do projeto.
_PASS_THROUGH = frozenset({"next", "max", "min", "getattr", "iter", "vars"})
_UNTYPED = frozenset({"Any", "object", "Self", "TypeVar"})
_UNWRAP = frozenset({"Optional", "Union", "Annotated", "Final", "ClassVar"})
_YIELDS = frozenset({"Iterator", "Generator", "AsyncIterator", "AsyncGenerator", "Iterable"})


class TypeInference:
    """Descobre o que uma expressão representa. Não afirma o que não dá para saber."""

    def __init__(self, symbols: SymbolTable) -> None:
        self._symbols = symbols
        self.subclasses: dict[str, set[str]] = defaultdict(set)
        for cls in symbols.classes.values():
            for base in self._bases(cls):
                self.subclasses[base].add(cls.qname)

    def _bases(self, cls: Class) -> Iterator[str]:
        for base in cls.node.bases:
            target = base.value if isinstance(base, ast.Subscript) else base
            value = self.infer(target, cls.scope)
            if value and value.kind == "class" and value.name != cls.qname:
                yield value.name

    def _lineage(self, qname: str) -> list[str]:
        """A classe e suas ascendentes no projeto, das mais próximas às mais distantes."""
        order, queue = [], [qname]
        while queue:
            current = queue.pop(0)
            if current in order or current not in self._symbols.classes:
                continue
            order.append(current)
            queue.extend(self._bases(self._symbols.classes[current]))
        return order

    def find_method(self, value: Value, name: str) -> Function | None:
        lineage = self._lineage(value.name)
        for owner in lineage[1:] if value.kind == "super" else lineage:
            if f"{owner}.{name}" in self._symbols.functions:
                return self._symbols.functions[f"{owner}.{name}"]
        return None

    def _member(self, value: Value, name: str) -> Value | None:
        method = self.find_method(value, name)
        if method:
            if method.is_property and value.kind != "class":
                return self.annotation(method.node.returns, method.scope)
            return Value("func", method.qname)
        for owner in self._lineage(value.name):
            nested = self._symbols.symbol(f"{owner}.{name}")
            if nested:
                return nested
            attributes = self.attributes(self._symbols.classes[owner])
            if name in attributes:
                return attributes[name]
        return EXTERNAL  # herdado de biblioteca ou criado dinamicamente

    def attributes(self, cls: Class) -> dict[str, Value | None]:
        """Tipos dos atributos declarados na classe ou atribuídos em ``self``."""
        if cls.attributes is not None:
            return cls.attributes
        cls.attributes = found = {}  # preenchido já, para cortar ciclos
        annotated = set()
        for node in cls.node.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                found[node.target.id] = self.annotation(node.annotation, cls.scope)
                annotated.add(node.target.id)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        found[target.id] = self.infer(node.value, cls.scope)
        for method in [f for f in self._symbols.functions.values() if f.scope.owner == cls.qname]:
            self._collect_self_attributes(method, found, annotated)
        return found

    def _collect_self_attributes(
        self, method: Function, found: dict[str, Value | None], annotated: set[str]
    ) -> None:
        args = [*method.node.args.posonlyargs, *method.node.args.args]
        if not args:
            return
        for node in own_nodes(method.node.body):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if not (isinstance(target, ast.Attribute) and name_of(target.value) == args[0].arg):
                    continue
                if isinstance(node, ast.AnnAssign):
                    found[target.attr] = self.annotation(node.annotation, method.scope)
                    annotated.add(target.attr)
                elif target.attr not in annotated and found.get(target.attr) is None:
                    found[target.attr] = self.infer(node.value, method.scope)

    def annotation(self, node: ast.expr | None, scope: Scope) -> Value | None:
        """Tipo descrito por uma anotação; None quando ela não diz nada útil."""
        if node is None:
            return None
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, str):
                return None
            try:
                return self.annotation(ast.parse(node.value, mode="eval").body, scope)
            except SyntaxError:
                return None
        if isinstance(node, ast.BinOp):
            return self._one_of([node.left, node.right], scope)
        if isinstance(node, ast.Subscript):
            return self._generic_annotation(node, scope)
        if last_name(node) in _UNTYPED:
            return None
        value = self.infer(node, scope)
        return Value("instance", value.name) if value and value.kind == "class" else value

    def _generic_annotation(self, node: ast.Subscript, scope: Scope) -> Value | None:
        inner = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
        name = last_name(node.value)
        if name in _UNWRAP:
            return self._one_of(inner[:1] if name == "Annotated" else inner, scope)
        if name in ("type", "Type"):
            value = self.annotation(inner[0], scope)
            return Value("class", value.name) if value and value.kind == "instance" else None
        value = self.infer(node.value, scope)
        return Value("instance", value.name) if value and value.kind == "class" else value

    def _one_of(self, nodes: list[ast.expr], scope: Scope) -> Value | None:
        """União de tipos: só vale quando sobra um único tipo do projeto."""
        concrete = [n for n in nodes if not (isinstance(n, ast.Constant) and n.value is None)]
        values = {self.annotation(n, scope) for n in concrete}
        return values.pop() if len(values) == 1 else None

    def infer(self, node: ast.expr, scope: Scope) -> Value | None:
        """O que a expressão representa; None quando não dá para saber."""
        if isinstance(node, ast.Name):
            return self._symbols.lookup(node.id, scope)
        if isinstance(node, ast.Attribute):
            return self._infer_attribute(node, scope)
        if isinstance(node, ast.Call):
            return self._infer_call(node, scope)
        if isinstance(node, (ast.Await, ast.NamedExpr)):
            return self.infer(node.value, scope)
        if isinstance(node, (ast.BoolOp, ast.IfExp)):
            options = node.values if isinstance(node, ast.BoolOp) else [node.body, node.orelse]
            values = {self.infer(o, scope) for o in options} - {None}
            return values.pop() if len(values) == 1 else None
        if isinstance(node, ast.BinOp):
            return EXTERNAL if self.infer(node.left, scope) == EXTERNAL else None
        if isinstance(node, ast.Constant):
            return None if node.value is None else EXTERNAL
        if isinstance(node, (ast.Subscript, ast.Lambda, ast.Starred, ast.Yield, ast.YieldFrom)):
            return None
        return EXTERNAL  # literais, comparações e compreensões são tipos nativos

    def _infer_attribute(self, node: ast.Attribute, scope: Scope) -> Value | None:
        base = self.infer(node.value, scope)
        if base is None or base.kind == "external":
            return base
        if base.kind == "module":
            return self._symbols.module_member(base.name, node.attr)
        if base.kind == "func":
            return EXTERNAL
        return self._member(base, node.attr)

    def _infer_call(self, node: ast.Call, scope: Scope) -> Value | None:
        name = name_of(node.func)
        if name == "super" and not node.args:
            owner = self._enclosing_class(scope)
            return Value("super", owner) if owner else None
        target = self.infer(node.func, scope)
        if target is None or (target == EXTERNAL and name in _PASS_THROUGH):
            return None
        if target.kind == "class":
            return Value("instance", target.name)
        if target.kind == "func":
            return self.return_type(self._symbols.functions[target.name])
        return EXTERNAL if target.kind == "external" else None

    def return_type(self, func: Function) -> Value | None:
        returns = func.node.returns
        if func.decorators & {"contextmanager", "asynccontextmanager", "fixture"}:
            if isinstance(returns, ast.Subscript) and last_name(returns.value) in _YIELDS:
                inner = returns.slice
                returns = inner.elts[0] if isinstance(inner, ast.Tuple) else inner
        return self.annotation(returns, func.scope)

    @staticmethod
    def _enclosing_class(scope: Scope | None) -> str:
        while scope is not None:
            if scope.owner:
                return scope.owner
            scope = scope.parent
        return ""
