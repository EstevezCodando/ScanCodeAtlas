"""Dados trocados entre as partes da resolução de chamadas e leitura básica da AST."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import NamedTuple

FuncDef = ast.FunctionDef | ast.AsyncFunctionDef


class Value(NamedTuple):
    """O que uma expressão representa: classe, instância, função, módulo ou algo externo."""

    kind: str  # class | instance | super | func | module | external
    name: str = ""


EXTERNAL = Value("external")


@dataclass
class ResolvedCall:
    """Uma chamada com alvo encontrado."""

    caller: tuple[str, str, str]  # (tipo, arquivo, nome qualificado)
    target: tuple[str, str, str]
    line: int
    resolution: str  # "static" | "name" | "fixture"


@dataclass
class FileCalls:
    """Chamadas feitas por um arquivo e métodos que ele talvez chame, sem confirmação."""

    calls: list[ResolvedCall] = field(default_factory=list)
    possible_targets: set[tuple[str, str, str]] = field(default_factory=set)


@dataclass
class Scope:
    """Nomes visíveis em um módulo, função ou lambda."""

    module: "Module"
    qname: str
    parent: "Scope | None" = None
    owner: str = ""  # classe dona, quando é método
    names: dict[str, Value | None] = field(default_factory=dict)
    imports: dict[str, tuple[str, str]] = field(default_factory=dict)


@dataclass
class Module:
    name: str
    file_path: str
    tree: ast.Module
    stars: list[str] = field(default_factory=list)
    scope: Scope = field(init=False)

    def __post_init__(self) -> None:
        self.scope = Scope(self, self.name)


@dataclass
class Function:
    qname: str
    node: FuncDef
    scope: Scope
    kind: str

    @property
    def decorators(self) -> set[str]:
        names = set()
        for dec in self.node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            names.add(target.attr if isinstance(target, ast.Attribute) else name_of(target))
        return names

    @property
    def is_property(self) -> bool:
        return bool(self.decorators & {"property", "cached_property"})


@dataclass
class Class:
    qname: str
    node: ast.ClassDef
    scope: Scope  # escopo em que a classe foi declarada
    attributes: dict[str, Value | None] | None = None


# ---------------------------------------------------------------------------
# Helpers de AST
# ---------------------------------------------------------------------------


def defines_members(func: FuncDef) -> bool:
    """True se o corpo atribui a atributos (``self.x = ...``) ou declara classes."""
    return any(
        isinstance(node, ast.ClassDef)
        or (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store))
        for node in ast.walk(func)
    )


def tree_body(node: ast.AST) -> list[ast.AST]:
    """Corpo de um módulo, classe, função ou lambda."""
    body = getattr(node, "body", [])
    return list(body) if isinstance(body, list) else [body]


def own_nodes(body: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Nós de um escopo em ordem, sem entrar em funções, classes e lambdas internas.

    Decoradores e valores padrão são avaliados fora da função, então pertencem a este escopo.
    """
    for node in body:
        yield node
        if isinstance(node, (FuncDef, ast.ClassDef, ast.Lambda)):
            outside: list[ast.AST] = list(getattr(node, "decorator_list", []))
            if not isinstance(node, ast.ClassDef):
                outside += [*node.args.defaults, *(d for d in node.args.kw_defaults if d)]
            yield from own_nodes(outside)
        else:
            yield from own_nodes(ast.iter_child_nodes(node))


def name_of(node: ast.AST) -> str:
    return node.id if isinstance(node, ast.Name) else ""


def last_name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else name_of(node)
