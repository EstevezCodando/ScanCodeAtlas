"""
Leitura do código de um nó direto do arquivo atual.

O mapa guarda números de linha, que envelhecem a cada edição. Por isso o trecho é
localizado pelo nome no arquivo como ele está agora; se não for encontrado, nada é
devolvido, para nunca mostrar o código errado.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from codeatlas.core.models import Node, NodeType

_CODE_TYPES = frozenset({NodeType.FUNCTION, NodeType.METHOD, NodeType.CLASS, NodeType.CONTRACT})
_Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_JAVA_SKIP_RE = re.compile(
    r'//[^\n]*|/\*.*?\*/|""".*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.DOTALL
)
_JAVA_SEARCH_LINES = 15  # anotações entre o início registrado e o nome


@dataclass
class CodeSlice:
    """Trecho de código de um nó, com as linhas atuais."""

    language: str
    start: int
    end: int
    lines: list[str]
    outline: str = ""  # só para classes: cabeçalho, atributos e assinaturas

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def has_code(node: Node) -> bool:
    """True se o nó representa código com corpo em um arquivo Python ou Java."""
    return node.type in _CODE_TYPES and (node.file_path or "").endswith((".py", ".pyi", ".java"))


def read_code(root: Path, node: Node) -> CodeSlice | None:
    """Código atual do nó, ou None se o arquivo ou o símbolo não existir mais."""
    if not has_code(node) or not node.file_path:
        return None
    base = root.resolve()
    path = (base / node.file_path).resolve()
    if not path.is_relative_to(base):
        return None
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return _read_java(source, node) if path.suffix == ".java" else _read_python(source, node)


# ── Python ───────────────────────────────────────────────────────────────────


def _read_python(source: str, node: Node) -> CodeSlice | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    from codeatlas.parsers.python_parser import _module_name_from_path

    module = _module_name_from_path(node.file_path or "")
    qualified = str(node.metadata.get("qualified_name") or node.id.split("::")[-1])
    path = qualified.removeprefix(f"{module}.").split(".")
    found_here = _definitions(tree)
    scopes: list[_Definition] = []
    for name in path:
        scopes = [d for d in found_here if d.name == name]
        found_here = [d for scope in scopes for d in _definitions(scope)]
    if not scopes:
        return None
    # Nomes repetidos (getter e setter, por exemplo): o mais próximo da linha registrada.
    found = min(scopes, key=lambda d: abs(d.lineno - (node.line_start or 0)))
    start = min([found.lineno, *(d.lineno for d in found.decorator_list)])
    end = found.end_lineno or found.lineno
    outline = _class_outline(found) if isinstance(found, ast.ClassDef) else ""
    return CodeSlice("python", start, end, source.splitlines()[start - 1 : end], outline)


def _definitions(scope: ast.AST) -> list[_Definition]:
    """Funções e classes declaradas em um escopo, inclusive dentro de if, try e with."""
    found: list[_Definition] = []
    for child in ast.iter_child_nodes(scope):
        if isinstance(child, _DEFINITIONS):
            found.append(child)
        else:
            found.extend(_definitions(child))
    return found


def _class_outline(cls: ast.ClassDef) -> str:
    """Classe sem os corpos dos métodos."""
    bases = ", ".join(ast.unparse(b) for b in [*cls.bases, *cls.keywords])
    lines = [f"@{ast.unparse(d)}" for d in cls.decorator_list]
    lines.append(f"class {cls.name}({bases}):" if bases else f"class {cls.name}:")
    doc = (ast.get_docstring(cls) or "").splitlines()
    if doc:
        lines.append(f'    """{doc[0]}"""')
    for item in cls.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines += [f"    @{ast.unparse(d)}" for d in item.decorator_list]
            prefix = "async def" if isinstance(item, ast.AsyncFunctionDef) else "def"
            returns = f" -> {ast.unparse(item.returns)}" if item.returns else ""
            lines.append(f"    {prefix} {item.name}({ast.unparse(item.args)}){returns}: ...")
        elif isinstance(item, (ast.Assign, ast.AnnAssign, ast.ClassDef)):
            text = ast.unparse(item).splitlines()
            lines.append(f"    {text[0]}" + (" ..." if len(text) > 1 else ""))
    return "\n".join(lines)


# ── Java ─────────────────────────────────────────────────────────────────────


def _read_java(source: str, node: Node) -> CodeSlice | None:
    # Textos e comentários viram espaços: chaves dentro deles não contam.
    clean = _JAVA_SKIP_RE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), source)
    lines = source.splitlines()
    first = max(1, node.line_start or 1)
    offset = sum(len(line) + 1 for line in clean.split("\n")[: first - 1])
    name = re.escape(node.label)
    if node.type == NodeType.METHOD or node.type == NodeType.FUNCTION:
        match = re.compile(rf"\b{name}\s*\(").search(clean, offset)
    else:
        match = re.compile(rf"\b(?:class|interface|enum|record)\s+{name}\b").search(clean, offset)
    if match is None or clean.count("\n", offset, match.start()) > _JAVA_SEARCH_LINES:
        return None

    depth, end = 0, len(clean)
    for pos in range(match.end(), len(clean)):
        char = clean[pos]
        if char == ";" and depth == 0:  # método sem corpo
            end = pos
            break
        depth += (char == "{") - (char == "}")
        if char == "}" and depth <= 0:
            end = pos
            break
    last = clean.count("\n", 0, end) + 1
    while first < last and not lines[first - 1].strip():
        first += 1
    return CodeSlice("java", first, last, lines[first - 1 : last])
