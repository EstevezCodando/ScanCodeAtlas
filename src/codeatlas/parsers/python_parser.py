"""
Parser AST para Python.

Extrai de qualquer arquivo .py:
  - Módulo (nó raiz do arquivo)
  - Classes (com herança)
  - Funções e métodos (com assinatura completa, decorators, async)
  - Variáveis de módulo e de classe (assignments no topo)
  - Imports (import X, from X import Y, import relativo)
  - Docstrings

Usa o módulo `ast` da stdlib — sem dependências externas.
"""

from __future__ import annotations

import ast
import hashlib

from codeatlas.parsers.base import AbstractParser, ImportInfo, ParseResult, SymbolInfo


class PythonParser(AbstractParser):
    """Parser AST para arquivos Python (.py, .pyi)."""

    @property
    def supported_extensions(self) -> list[str]:
        return [".py", ".pyi"]

    @property
    def language(self) -> str:
        return "python"

    def parse(self, file_path: str, source: str) -> ParseResult:
        result = ParseResult(file_path=file_path, language="python")

        try:
            tree = ast.parse(source, filename=file_path)
        except SyntaxError as e:
            result.errors.append(f"SyntaxError: {e}")
            return result

        visitor = _ASTVisitor(file_path, source)
        visitor.visit(tree)

        result.symbols = visitor.symbols
        result.imports = visitor.imports
        return result


# ---------------------------------------------------------------------------
# Visitor interno
# ---------------------------------------------------------------------------


class _ASTVisitor(ast.NodeVisitor):
    """
    Percorre a AST e coleta símbolos e imports.

    Mantém uma pilha de contexto (módulo → classe → método)
    para gerar qualified_names corretos.
    """

    # Nomes de método HTTP reconhecidos como decoradores de rota FastAPI/Flask
    _HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})

    def __init__(self, file_path: str, source: str) -> None:
        self.file_path = file_path
        self._source_lines = source.splitlines()
        self.symbols: list[SymbolInfo] = []
        self.imports: list[ImportInfo] = []
        self._scope_stack: list[str] = []  # qualified names dos escopos ativos
        # Mapa: nome_var_router → prefixo (ex: "router" → "/pedidos")
        self._router_prefixes: dict[str, str] = {}

    # ── Módulo ───────────────────────────────────────────────────────────────

    def visit_Module(self, node: ast.Module) -> None:
        """Cria nó de módulo e coleta variáveis de módulo."""
        module_name = _module_name_from_path(self.file_path)
        docstring = ast.get_docstring(node) or ""

        self.symbols.append(
            SymbolInfo(
                kind="module",
                name=module_name,
                qualified_name=module_name,
                file_path=self.file_path,
                line_start=1,
                line_end=len(self._source_lines),
                docstring=docstring,
            )
        )

        self._scope_stack.append(module_name)
        self._collect_module_vars(node)
        self.generic_visit(node)
        self._scope_stack.pop()

    # ── Classes ──────────────────────────────────────────────────────────────

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        parent_scope = self._current_scope()
        qualified = f"{parent_scope}.{node.name}" if parent_scope else node.name
        docstring = ast.get_docstring(node) or ""
        bases = [_unparse_expr(b) for b in node.bases]

        self.symbols.append(
            SymbolInfo(
                kind="class",
                name=node.name,
                qualified_name=qualified,
                file_path=self.file_path,
                line_start=node.lineno,
                line_end=node.end_lineno or node.lineno,
                docstring=docstring,
                parent=parent_scope,
                decorators=[_unparse_expr(d) for d in node.decorator_list],
                metadata={"bases": bases},
            )
        )

        self._scope_stack.append(qualified)
        self._collect_class_vars(node, qualified)
        self.generic_visit(node)
        self._scope_stack.pop()

    # ── Funções e Métodos ────────────────────────────────────────────────────

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node, is_async=True)

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool) -> None:
        parent_scope = self._current_scope()
        qualified = f"{parent_scope}.{node.name}" if parent_scope else node.name
        docstring = ast.get_docstring(node) or ""
        decorators = [_unparse_expr(d) for d in node.decorator_list]
        is_property = "property" in decorators
        is_method = any(
            s.kind == "class" and s.qualified_name == parent_scope for s in self.symbols
        )

        signature = _build_signature(node, is_async)
        kind = "method" if is_method else "function"

        # Detecta decoradores de rota FastAPI/Flask
        route_info = self._extract_route_decorator(node)

        self.symbols.append(
            SymbolInfo(
                kind=kind,
                name=node.name,
                qualified_name=qualified,
                file_path=self.file_path,
                line_start=node.lineno,
                line_end=node.end_lineno or node.lineno,
                signature=signature,
                docstring=docstring,
                parent=parent_scope,
                decorators=decorators,
                is_async=is_async,
                is_property=is_property,
                metadata=_function_metadata(node, route_info),
            )
        )

        # Cria nó ENDPOINT se for uma rota FastAPI/Flask
        if route_info:
            http_method = route_info["method"].upper()
            path = route_info["path"]
            full_path = route_info.get("full_path", path)
            ep_label = f"{http_method} {full_path}"
            ep_qualified = f"endpoint:{qualified}"
            self.symbols.append(
                SymbolInfo(
                    kind="endpoint",
                    name=ep_label,
                    qualified_name=ep_qualified,
                    file_path=self.file_path,
                    line_start=node.lineno,
                    line_end=node.lineno,
                    parent=qualified,  # função que implementa
                    metadata={
                        "http_method": http_method,
                        "path": path,
                        "router_prefix": route_info.get("router_prefix", ""),
                        "full_path": route_info.get("full_path", path),
                        "response_model": route_info.get("response_model", ""),
                        "tags": route_info.get("tags", []),
                    },
                )
            )

        # Entra no escopo para capturar funções aninhadas
        self._scope_stack.append(qualified)
        self.generic_visit(node)
        self._scope_stack.pop()

    def _extract_route_decorator(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict | None:
        """
        Analisa os decoradores do nó função buscando padrões de rota FastAPI/Flask.

        Padrões suportados:
          @router.get("/path")
          @app.post("/path", response_model=...)
          @router.get("/path", tags=["X"])
        """
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            if not isinstance(dec.func, ast.Attribute):
                continue

            method_name = dec.func.attr.lower()
            if method_name not in self._HTTP_METHODS:
                continue

            # Nome do objeto: router, app, etc.
            router_var = ""
            if isinstance(dec.func.value, ast.Name):
                router_var = dec.func.value.id

            # Extrai o primeiro argumento posicional (o path)
            path = "/"
            if dec.args and isinstance(dec.args[0], ast.Constant):
                path = str(dec.args[0].value)

            # Prefixo do router registrado
            router_prefix = self._router_prefixes.get(router_var, "")
            full_path = (router_prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") or "/"

            # response_model
            response_model = ""
            tags: list[str] = []
            for kw in dec.keywords:
                if kw.arg == "response_model":
                    response_model = _unparse_expr(kw.value)
                elif kw.arg == "tags" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    values = [
                        item.value for item in kw.value.elts if isinstance(item, ast.Constant)
                    ]
                    tags = [value for value in values if isinstance(value, str)]

            return {
                "method": method_name,
                "path": path,
                "router_prefix": router_prefix,
                "full_path": full_path,
                "response_model": response_model,
                "router_var": router_var,
                "tags": tags,
            }
        return None

    # ── Imports ──────────────────────────────────────────────────────────────

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                ImportInfo(
                    file_path=self.file_path,
                    module_name=alias.name,
                    alias=alias.asname or "",
                    line=node.lineno,
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        names = [a.name for a in node.names]
        self.imports.append(
            ImportInfo(
                file_path=self.file_path,
                module_name=module,
                names=names,
                line=node.lineno,
                is_relative=node.level > 0,
                level=node.level or 0,
            )
        )

    # ── Helpers de coleta de variáveis ────────────────────────────────────────

    def _collect_module_vars(self, node: ast.Module) -> None:
        """Coleta assignments de topo de módulo (não dentro de funções/classes)."""
        for stmt in node.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                # Detecta: router = APIRouter(prefix="/xyz")
                self._detect_router_assignment(stmt)
                for sym in _extract_assignment_symbols(stmt, self.file_path, self._current_scope()):
                    self.symbols.append(sym)

    def _detect_router_assignment(self, stmt: ast.Assign | ast.AnnAssign) -> None:
        """
        Detecta `varname = APIRouter(prefix="/xyz")` e registra o prefixo.
        Também detecta `varname = FastAPI()` como app root (prefixo "").
        """
        value = stmt.value if isinstance(stmt, (ast.AnnAssign, ast.Assign)) else None
        if isinstance(stmt, ast.Assign):
            value = stmt.value
            targets = stmt.targets
        elif isinstance(stmt, ast.AnnAssign):
            value = stmt.value
            targets = [stmt.target] if stmt.value else []
        else:
            return

        if not isinstance(value, ast.Call):
            return

        # Nome da função chamada: APIRouter, FastAPI, Blueprint, etc.
        func_name = ""
        if isinstance(value.func, ast.Name):
            func_name = value.func.id
        elif isinstance(value.func, ast.Attribute):
            func_name = value.func.attr

        if func_name not in ("APIRouter", "FastAPI", "Blueprint", "Router"):
            return

        # Extrai prefix= keyword
        prefix = ""
        for kw in value.keywords:
            if kw.arg == "prefix" and isinstance(kw.value, ast.Constant):
                prefix = str(kw.value.value)
                break

        # Registra para cada variável alvo
        for target in targets:
            if isinstance(target, ast.Name):
                self._router_prefixes[target.id] = prefix

    def _collect_class_vars(self, node: ast.ClassDef, class_scope: str) -> None:
        """Coleta atributos de classe definidos no corpo da classe."""
        for stmt in node.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                for sym in _extract_assignment_symbols(stmt, self.file_path, class_scope):
                    sym.kind = "variable"
                    self.symbols.append(sym)

    # ── Contexto ─────────────────────────────────────────────────────────────

    def _current_scope(self) -> str:
        return self._scope_stack[-1] if self._scope_stack else ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _module_name_from_path(file_path: str) -> str:
    """Converte 'src/codeatlas/core/models.py' → 'codeatlas.core.models'."""
    p = file_path.replace("\\", "/")
    # Remove extensão
    if p.endswith(".py") or p.endswith(".pyi"):
        p = p.rsplit(".", 1)[0]
    # Remove prefixos comuns de src layout
    for prefix in ("src/", "lib/"):
        if p.startswith(prefix):
            p = p[len(prefix) :]
    return p.replace("/", ".")


# Corpos menores que isto coincidem por acaso (uma atribuição e um return, por exemplo).
_MIN_STATEMENTS = 4


def _function_metadata(
    node: ast.FunctionDef | ast.AsyncFunctionDef, route: dict | None
) -> dict[str, object]:
    metadata: dict[str, object] = {"route": route} if route else {}
    if body := _body_hash(node):
        metadata["body_hash"] = body
    return metadata


def _body_hash(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Impressão de parâmetros e corpo, sem nome, docstring, comentários e formatação."""
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    if sum(isinstance(n, ast.stmt) for item in body for n in ast.walk(item)) < _MIN_STATEMENTS:
        return ""
    names = [arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg)]
    text = "\n".join([*names, *(ast.dump(item) for item in body)])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _unparse_expr(node: ast.expr) -> str:
    """Converte um nó de expressão em string legível."""
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def _build_signature(node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool) -> str:
    """Reconstrói a assinatura completa da função/método."""
    try:
        prefix = "async def" if is_async else "def"
        args_str = ast.unparse(node.args)
        ret = ""
        if node.returns:
            ret = f" -> {ast.unparse(node.returns)}"
        return f"{prefix} {node.name}({args_str}){ret}"
    except Exception:
        return f"def {node.name}(...)"


def _extract_assignment_symbols(
    stmt: ast.Assign | ast.AnnAssign,
    file_path: str,
    parent_scope: str,
) -> list[SymbolInfo]:
    """Extrai variáveis de um nó de assignment."""
    symbols = []

    if isinstance(stmt, ast.AnnAssign):
        # x: int = 5
        if isinstance(stmt.target, ast.Name):
            name = stmt.target.id
            qualified = f"{parent_scope}.{name}" if parent_scope else name
            annotation = _unparse_expr(stmt.annotation)
            symbols.append(
                SymbolInfo(
                    kind="variable",
                    name=name,
                    qualified_name=qualified,
                    file_path=file_path,
                    line_start=stmt.lineno,
                    line_end=getattr(stmt, "end_lineno", stmt.lineno),
                    parent=parent_scope,
                    metadata={"annotation": annotation},
                )
            )
    elif isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            if isinstance(target, ast.Name):
                name = target.id
                # Ignora variáveis privadas como __all__, __version__ a nível de módulo
                # (mas ainda as adiciona ao grafo)
                qualified = f"{parent_scope}.{name}" if parent_scope else name
                symbols.append(
                    SymbolInfo(
                        kind="variable",
                        name=name,
                        qualified_name=qualified,
                        file_path=file_path,
                        line_start=stmt.lineno,
                        line_end=getattr(stmt, "end_lineno", stmt.lineno),
                        parent=parent_scope,
                    )
                )

    return symbols
