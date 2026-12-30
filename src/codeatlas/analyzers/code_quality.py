"""
CodeQualityAnalyzer — detecta problemas estruturais no grafo do CodeAtlas.

Cada regra retorna uma lista de Issue. Issues são agrupados por categoria e
severidade para geração do relatório HTML.

Regras implementadas:
  COMPLEXIDADE
    C001  Função muito longa (>75 linhas)
    C002  God class (≥20 métodos)
    C003  Arquivo de rota com lógica de negócio (>40 linhas)

  NOMENCLATURA
    N001  Nome genérico ou sem significado semântico
    N002  Convenção inconsistente (mix snake_case / camelCase no mesmo arquivo)
    N003  Prefixo redundante (get_get_, update_update_, etc.)

  DUPLICIDADE
    D001  Função com o mesmo corpo em arquivos diferentes (código duplicado)
    D002  Stem idêntico com prefixos diferentes (create_X e add_X, delete_X e remove_X)

  DOCUMENTAÇÃO
    DOC01  Função pública sem docstring

  ACOPLAMENTO
    A001  Dependência circular entre módulos
    A002  Função órfã (nunca chama nada E nunca é chamada — dead code provável)

  COESÃO
    CO001  Arquivo com responsabilidades mistas (endpoints + business logic + models)
    CO002  Classe sem métodos usada em arquivo de lógica (deveria estar em models/)

  SOLID
    SOL002 Função com muitos parâmetros (>5 = aviso, >8 = crítico)
    SOL003 Boolean flag em excesso (≥3 flags booleanas na assinatura)

  TIPAGEM
    TP001  Função pública sem type hints (parâmetros e retorno sem anotação)
    TP003  Uso excessivo de Any na assinatura (≥4 ocorrências)

  NOMENCLATURA (complementares)
    N003   Prefixo/stem redundante no nome (get_get_, data_data, etc.)
    N004   Nome de teste pouco descritivo (test_1, test_ok, sufixo curto)

  ANÁLISE
    X001   Uma regra falhou: o resultado dela está ausente
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from enum import Enum
from html import escape
from pathlib import Path
from typing import Any

from codeatlas.core.paths import node_file_path
from codeatlas.symbols.extractor import is_test_file

# ---------------------------------------------------------------------------
# Tipos base
# ---------------------------------------------------------------------------


class Severity(str, Enum):
    CRITICAL = "critical"  # bloqueia manutenção
    WARNING = "warning"  # impacta qualidade
    INFO = "info"  # melhoria recomendada


SEVERITY_LABEL = {
    Severity.CRITICAL: "Crítico",
    Severity.WARNING: "Aviso",
    Severity.INFO: "Info",
}

SEVERITY_COLOR = {
    Severity.CRITICAL: "#E74C3C",
    Severity.WARNING: "#E67E22",
    Severity.INFO: "#3498DB",
}

SEVERITY_ICON = {
    Severity.CRITICAL: "🔴",
    Severity.WARNING: "🟡",
    Severity.INFO: "🔵",
}


@dataclass
class Issue:
    rule_id: str
    category: str
    severity: Severity
    title: str
    description: str
    suggestion: str
    file_path: str = ""
    line_start: int = 0
    extra: dict = field(default_factory=dict)  # dados extras para o HTML

    @property
    def file_name(self) -> str:
        return Path(self.file_path).name if self.file_path else ""

    @property
    def location(self) -> str:
        if self.file_path and self.line_start:
            return f"{self.file_name}:{self.line_start}"
        if self.file_path:
            return self.file_name
        return ""


CATEGORIES = [
    ("Complexidade", "Funções longas, classes inchadas e routers com lógica de negócio"),
    ("Nomenclatura", "Nomes sem significado, genéricos ou com convenção inconsistente"),
    ("Duplicidade", "Código duplicado entre arquivos ou operações equivalentes renomeadas"),
    ("Documentação", "Funções públicas sem docstring"),
    ("Acoplamento", "Dependências circulares e dead code"),
    ("Coesão", "Arquivos e classes com responsabilidades misturadas"),
    ("SOLID", "Excesso de parâmetros e flags booleanas (SRP / Open-Closed)"),
    ("Tipagem", "Funções públicas sem type hints e uso excessivo de Any"),
]


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

_GENERIC_NAMES = frozenset(
    {
        "run",
        "go",
        "do",
        "main",
        "start",
        "stop",
        "init",
        "setup",
        "cleanup",
        "process",
        "handle",
        "execute",
        "perform",
        "apply",
        "get_data",
        "set_data",
        "do_stuff",
        "misc",
        "helper",
        "util",
        "temp",
        "tmp",
        "foo",
        "bar",
        "baz",
        "data",
        "result",
        "res",
        "val",
        "value",
        "obj",
        "item",
        "thing",
    }
)

_ROUTER_FILE_RE = re.compile(
    r"(routers?|pedidos|users|oms|janelas|operacoes|auth|transferencias|metricas)\.py$",
    re.IGNORECASE,
)
_MODEL_FILE_RE = re.compile(
    r"(models?|schemas?|entities|domain)[\\/]",
    re.IGNORECASE,
)

_CAMEL_RE = re.compile(r"[a-z][A-Z]")
_SNAKE_RE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)+$")
_PREFIX_RE = re.compile(r"^(get_|set_|create_|add_|delete_|remove_|update_|fetch_|load_|save_)")

# Nomes típicos de métodos de interface/abstract — aparecem em múltiplas
# implementações por design (polimorfismo), não por duplicação acidental.
_POLYMORPHIC_NAMES = frozenset(
    {
        "parse",
        "scan",
        "export",
        "close",
        "initialize",
        "init",
        "run",
        "start",
        "stop",
        "build",
        "render",
        "validate",
        "serialize",
        "deserialize",
        "to_dict",
        "from_dict",
        "to_json",
        "from_json",
        "process",
        "execute",
        "handle",
        "generate",
        "cleanup",
        "setup",
        "teardown",
        "reset",
        "clear",
        "load",
        "save",
        "convert",
        "transform",
        "visit",
        "accept",
        "reject",
        "apply",
        "encode",
        "decode",
        "to_mermaid",
        "to_cytoscape",
        "connect",
        "disconnect",
        "refresh",
        "read",
        "write",
        "flush",
        "open",
        "import_",
        "export_",
        # Storage backend / CRUD methods (abstract + implementation = polimorfismo legítimo)
        "get_node",
        "save_graph_meta",
        "load_graph",
        "list_projects",
        "delete_project",
        "upsert_node",
        "list_nodes",
        "delete_node",
        "upsert_edge",
        "get_edges",
        "delete_edges_for_node",
        "search_nodes",
        "get_graph",
        "remove_node",
        # Parser interface properties
        "supported_extensions",
        "language",
        # Graph / query helpers
        "total_affected",
        "search",
        "query",
        "stats",
    }
)

# Arquivos de entrypoint de frameworks — funções definidas aqui são invocadas
# via decoradores (@router.get, @app.command) e não aparecem no call graph.
_ENTRY_POINT_FILE_RE = re.compile(
    r"(routers?[/\\]|routes?[/\\]|handlers?[/\\]|controllers?[/\\]|views?[/\\]"
    r"|cli[/\\]|commands?[/\\]"
    r"|routers?\.py|routes?\.py|api\.py|views?\.py|handlers?\.py|main\.py|app\.py"
    r"|server\.py)$",
    re.IGNORECASE,
)

# Arquivos que definem classes base/abstratas, contratos de interface ou
# implementações de plugins — os métodos aqui são chamados via polimorfismo,
# por visitor callbacks, ou via propriedades Python (@property), não por
# referência direta rastreável no call graph.
_ABSTRACT_FILE_RE = re.compile(
    r"(storage\.py|base\.py|models?\.py|backends?[/\\]|abstract.*\.py"
    r"|.*_backend\.py|.*_base\.py|.*_interface\.py|.*_contract\.py"
    # Implementações de parsers, exporters e scanner: métodos são overrides de ABC
    r"|.*_parser\.py|.*_exporter\.py|.*_scanner\.py|file_scanner\.py"
    # Módulos de queries e analisadores: métodos são chamados via instâncias
    r"|queries\.py|code_quality\.py|extractor\.py)$",
    re.IGNORECASE,
)

# Nomes de métodos/funções que são convencionalmente usados como entrypoints
# de frameworks ou bibliotecas — não são "nomes ruins" mesmo sendo genéricos.
_CONVENTIONAL_ENTRY_NAMES = frozenset(
    {
        "run",
        "main",
        "init",
        "serve",
        "start",
        "stop",
        "setup",
        "teardown",
    }
)

# Nomes internos de helpers/closures que não aparecem no call graph por design.
# Inclui: helpers de teste (pytest), helpers internos e atributos de AtlasState.
_A002_SKIP_NAMES = frozenset(
    {
        "setup_method",
        "teardown_method",
        "setup_class",
        "teardown_class",
        "_ok",
        "_err",
        "_node_to_dict",
        # Atributos/closures de AtlasState usados internamente
        "search",
        "builder",
    }
)

# Classes que terminam com estes sufixos são bases abstratas por convenção —
# ter muitos métodos é o propósito delas, não uma God Class.
_BASE_CLASS_SUFFIX_RE = re.compile(r"(Backend|Base|Abstract|Mixin|Interface|Visitor|Handler|ABC)$")


def _fn(node: dict) -> str:
    return Path(node_file_path(node)).name if node_file_path(node) else ""


# ---------------------------------------------------------------------------
# Parsing de assinaturas (`def f(a: int, b: bool = False) -> str`)
# ---------------------------------------------------------------------------


@dataclass
class ParsedSignature:
    """Decomposição de uma assinatura Python para regras de SOLID/Tipagem."""

    params: list[str]  # nomes dos parâmetros (sem self/cls/*args)
    annotated: int  # quantos parâmetros têm anotação de tipo
    bool_flags: int  # parâmetros booleanos (`: bool` ou default True/False)
    any_count: int  # ocorrências de `Any` em toda a assinatura
    has_return: bool  # possui anotação de retorno (`-> X`)

    @property
    def n_params(self) -> int:
        return len(self.params)


def _parse_signature(signature: str | None) -> ParsedSignature | None:
    """Decompõe `def nome(params) -> retorno`. Retorna None se inválida."""
    if not signature:
        return None
    m = re.search(r"\((.*)\)", signature, re.S)
    if m is None:
        return None

    inner = m.group(1).strip()
    has_return = bool(re.search(r"\)\s*->\s*\S", signature, re.S))
    any_count = len(re.findall(r"\bAny\b", signature))

    # Split de parâmetros respeitando colchetes/parênteses aninhados (generics).
    parts: list[str] = []
    depth = 0
    cur = ""
    for ch in inner:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)

    params: list[str] = []
    annotated = 0
    bool_flags = 0
    for raw in parts:
        p = raw.strip()
        if not p or p in ("self", "cls", "*", "/"):
            continue
        if p.startswith("*"):  # *args / **kwargs não contam
            continue
        name = re.split(r"[:=]", p, maxsplit=1)[0].strip()
        if not name:
            continue
        params.append(name)
        annotation = p.split(":", 1)[1] if ":" in p else ""
        default = p.split("=", 1)[1].strip() if "=" in p else ""
        if ":" in p:
            annotated += 1
        if re.search(r"\bbool\b", annotation) or default in ("True", "False"):
            bool_flags += 1

    return ParsedSignature(
        params=params,
        annotated=annotated,
        bool_flags=bool_flags,
        any_count=any_count,
        has_return=has_return,
    )


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# A002 helpers — Issue factories extracted from _rule_a002_orphan_functions
# ---------------------------------------------------------------------------


def _a002_entry_issue(file_path: str, names: list) -> "Issue":
    """Cria Issue A002 INFO para funções órfãs em arquivos de entrypoint de framework."""
    fname = Path(file_path).name
    excerpt = ", ".join(f"`{n}`" for n in names[:6])
    ellipsis = "..." if len(names) > 6 else ""
    return Issue(
        rule_id="A002",
        category="Acoplamento",
        severity=Severity.INFO,
        title=f"`{fname}` — {len(names)} possíveis entrypoints de framework",
        description=(
            f"{len(names)} funções em `{fname}` não aparecem no grafo de chamadas: "
            f"{excerpt}{ellipsis}. "
            "Em arquivos de rota (FastAPI) ou CLI (Typer), isso é esperado — "
            "as funções são invocadas via decoradores, não por chamadas Python diretas."
        ),
        suggestion=(
            "Nenhuma ação necessária se forem rotas ou comandos CLI. "
            "Se alguma função não tem decorador, pode ser dead code real — remova-a."
        ),
        file_path=file_path,
        extra={"count": len(names), "names": names[:12], "framework_entry": True},
    )


def _a002_abstract_issue(file_path: str, names: list) -> "Issue":
    """Cria Issue A002 INFO para métodos em arquivos de interface/base (polimorfismo)."""
    fname = Path(file_path).name
    excerpt = ", ".join(f"`{n}`" for n in names[:6])
    ellipsis = "..." if len(names) > 6 else ""
    return Issue(
        rule_id="A002",
        category="Acoplamento",
        severity=Severity.INFO,
        title=f"`{fname}` — {len(names)} métodos de interface/base (polimorfismo)",
        description=(
            f"{len(names)} funções/métodos em `{fname}` não aparecem no grafo de chamadas: "
            f"{excerpt}{ellipsis}. "
            "Em arquivos de contrato base, os métodos são invocados via polimorfismo — "
            "isso é esperado e não configura dead code."
        ),
        suggestion=(
            "Nenhuma ação necessária. "
            "Se algum método não é implementado por nenhuma subclasse, remova-o do contrato."
        ),
        file_path=file_path,
        extra={"count": len(names), "names": names[:12], "abstract": True},
    )


def _a002_dead_issue(file_path: str, names: list) -> "Issue":
    """Cria Issue A002 WARNING para funções órfãs em arquivos de lógica de negócio."""
    fname = Path(file_path).name
    excerpt = ", ".join(f"`{n}`" for n in names[:6])
    ellipsis = "..." if len(names) > 6 else ""
    return Issue(
        rule_id="A002",
        category="Acoplamento",
        severity=Severity.WARNING,
        title=f"`{fname}` — {len(names)} funções órfãs (dead code provável)",
        description=(
            f"{len(names)} funções em `{fname}` não são chamadas nem chamam nada: "
            f"{excerpt}{ellipsis}. "
            "Podem ser dead code acumulado ao longo de refatorações."
        ),
        suggestion=(
            "Verifique cada função: se for dead code, remova. "
            "Se for ponto de entrada externo (webhook, importação dinâmica), "
            "documente com `# entry point: <como é invocado>`."
        ),
        file_path=file_path,
        extra={"count": len(names), "names": names[:12]},
    )


def _failed_rule(name: str, exc: Exception) -> Issue:
    """Falha de uma regra: sem isto, "nenhum problema" poderia ser "não verificado"."""
    return Issue(
        rule_id="X001",
        category="Análise",
        severity=Severity.WARNING,
        title=f"A regra `{name.removeprefix('_rule_')}` falhou",
        description=f"Os problemas dessa regra não foram verificados: {type(exc).__name__}: {exc}",
        suggestion="Informe o erro ao mantenedor do Code Atlas.",
    )


# ---------------------------------------------------------------------------
# Analisador principal
# ---------------------------------------------------------------------------


class CodeQualityAnalyzer:
    """
    Recebe os dados brutos do graph.json (dict com 'nodes' e 'edges')
    e executa todas as regras de qualidade de código.

    Uso:
        analyzer = CodeQualityAnalyzer(graph_dict)
        issues   = analyzer.run()
        html     = ReportRenderer(issues, project_name).render()
    """

    def __init__(self, graph: dict[str, Any]) -> None:
        self._nodes: list[dict] = graph.get("nodes", [])
        self._edges: list[dict] = graph.get("edges", [])
        self._nmap: dict[str, dict] = {n["id"]: n for n in self._nodes}

        # Apenas nós de código Python
        self._py_funcs = [
            n
            for n in self._nodes
            if n["type"] in ("function", "method") and node_file_path(n).endswith(".py")
        ]
        self._py_classes = [
            n for n in self._nodes if n["type"] == "class" and node_file_path(n).endswith(".py")
        ]

        # Edge maps
        self._calls_from: dict[str, list[str]] = defaultdict(list)
        self._calls_to: dict[str, list[str]] = defaultdict(list)
        self._contains_from: dict[str, list[str]] = defaultdict(list)

        for e in self._edges:
            if e["type"] == "calls":
                self._calls_from[e["source"]].append(e["target"])
                self._calls_to[e["target"]].append(e["source"])
            if e["type"] in ("contains", "defines"):
                self._contains_from[e["source"]].append(e["target"])

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def run(self) -> list[Issue]:
        issues: list[Issue] = []
        for rule in [
            self._rule_c001_long_functions,
            self._rule_c002_god_class,
            self._rule_c003_business_in_router,
            self._rule_n001_bad_names,
            self._rule_n002_mixed_convention,
            self._rule_d001_duplicate_functions,
            self._rule_d002_stem_conflict,
            self._rule_doc01_no_docstring,
            self._rule_a001_circular_deps,
            self._rule_a002_orphan_functions,
            self._rule_co001_mixed_responsibilities,
            self._rule_sol002_too_many_params,
            self._rule_sol003_boolean_flags,
            self._rule_tp001_no_type_hints,
            self._rule_tp003_any_overuse,
            self._rule_n003_redundant_prefix,
            self._rule_n004_weak_test_names,
        ]:
            try:
                issues.extend(rule())
            except Exception as exc:  # uma regra com defeito não esconde as demais
                issues.append(_failed_rule(rule.__name__, exc))

        return issues

    # ------------------------------------------------------------------
    # COMPLEXIDADE
    # ------------------------------------------------------------------

    def _rule_c001_long_functions(self) -> list[Issue]:
        """Detecta funções/métodos Python com mais de 75 linhas (WARNING) ou 150 (CRITICAL)."""
        issues = []
        for n in self._py_funcs:
            ls, le = n.get("line_start") or 0, n.get("line_end") or 0
            if not ls or not le:
                continue
            length = le - ls
            if length < 75:
                continue
            sev = Severity.CRITICAL if length > 150 else Severity.WARNING
            issues.append(
                Issue(
                    rule_id="C001",
                    category="Complexidade",
                    severity=sev,
                    title=f"`{n['label']}` — {length} linhas",
                    description=(
                        f"A função `{n['label']}` em `{_fn(n)}` tem {length} linhas. "
                        f"Funções longas violam o Princípio da Responsabilidade Única (SRP) "
                        f"e dificultam testes e revisão."
                    ),
                    suggestion=(
                        "Extraia blocos lógicos distintos em funções privadas menores "
                        "(ex.: `_build_...`, `_validate_...`, `_prepare_...`). "
                        "Cada função deve caber em uma tela (~30 linhas)."
                    ),
                    file_path=node_file_path(n),
                    line_start=ls,
                    extra={"lines": length, "label": n["label"]},
                )
            )
        return issues

    def _rule_c002_god_class(self) -> list[Issue]:
        """Detecta classes Python com 20 métodos ou mais (WARNING), ou mais de 25 (CRITICAL)."""
        issues = []
        for cls in self._py_classes:
            if cls["label"].startswith("Test"):
                continue
            # Ignora classes base/abstratas — ter muitos métodos é o propósito delas
            if _BASE_CLASS_SUFFIX_RE.search(cls["label"]):
                continue
            children = self._contains_from.get(cls["id"], [])
            methods = [
                self._nmap[c]["label"]
                for c in children
                if c in self._nmap and self._nmap[c]["type"] in ("method", "function")
            ]
            n = len(methods)
            if n < 20:
                continue  # ≥20 métodos = WARNING; ≥26 = CRITICAL
            sev = Severity.CRITICAL if n > 25 else Severity.WARNING
            issues.append(
                Issue(
                    rule_id="C002",
                    category="Complexidade",
                    severity=sev,
                    title=f"`{cls['label']}` — {n} métodos (God Class)",
                    description=(
                        f"A classe `{cls['label']}` em `{_fn(cls)}` tem {n} métodos. "
                        "Classes com muitas responsabilidades dificultam testes, "
                        "reutilização e entendimento."
                    ),
                    suggestion=(
                        "Aplique o SRP: divida a classe em classes menores por responsabilidade "
                        f"(ex.: `{cls['label']}Reader`, `{cls['label']}Writer`, `{cls['label']}Validator`). "
                        "Use composição em vez de herança para comportamentos opcionais."
                    ),
                    file_path=node_file_path(cls),
                    line_start=cls.get("line_start") or 0,
                    extra={"method_count": n, "methods": methods[:12]},
                )
            )
        return issues

    def _rule_c003_business_in_router(self) -> list[Issue]:
        """Detecta funções em arquivos de rota com mais de 40 linhas (lógica de negócio no controller)."""
        issues = []
        for n in self._py_funcs:
            if not _ROUTER_FILE_RE.search(node_file_path(n)):
                continue
            ls, le = n.get("line_start") or 0, n.get("line_end") or 0
            length = (le - ls) if ls and le else 0
            if length < 40:
                continue
            issues.append(
                Issue(
                    rule_id="C003",
                    category="Complexidade",
                    severity=Severity.WARNING,
                    title=f"`{n['label']}` em router com {length} linhas",
                    description=(
                        f"A função `{n['label']}` em `{_fn(n)}` (arquivo de rota) "
                        f"tem {length} linhas — indica lógica de negócio no controller. "
                        "Routers deveriam apenas validar entrada, delegar para um service e retornar a resposta."
                    ),
                    suggestion=(
                        f"Mova a lógica para `{_fn(n).replace('.py', '_service.py')}` ou um service dedicado. "
                        "O endpoint deve ter ≤ 15 linhas: validação de entrada + chamada ao service + resposta."
                    ),
                    file_path=node_file_path(n),
                    line_start=ls,
                    extra={"lines": length},
                )
            )
        return issues

    # ------------------------------------------------------------------
    # NOMENCLATURA
    # ------------------------------------------------------------------

    def _rule_n001_bad_names(self) -> list[Issue]:
        """Detecta funções públicas com nomes genéricos ou muito curtos (sem valor semântico)."""
        issues = []
        for n in self._py_funcs:
            lbl = n["label"]
            if lbl.startswith("_") or lbl.startswith("test_"):
                continue
            # Nomes convencionais de entrypoints são aceitáveis mesmo sendo genéricos
            if lbl in _CONVENTIONAL_ENTRY_NAMES:
                continue
            reasons = []
            if len(lbl) <= 2:
                reasons.append(
                    f"nome de apenas {len(lbl)} caractere(s) — sem significado semântico"
                )
            elif lbl.lower() in _GENERIC_NAMES:
                reasons.append(f"nome genérico `{lbl}` — não descreve o que a função faz")
            if not reasons:
                continue
            issues.append(
                Issue(
                    rule_id="N001",
                    category="Nomenclatura",
                    severity=Severity.WARNING,
                    title=f"Nome ruim: `{lbl}` em `{_fn(n)}`",
                    description=f"A função `{lbl}` em `{_fn(n)}`: {reasons[0]}.",
                    suggestion=(
                        "Use nomes descritivos no formato verbo_substantivo: "
                        "`calcular_preco_total`, `enviar_notificacao_pedido`, `validar_permissao_usuario`. "
                        "O nome deve responder: O que esta função faz? Para quem?"
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                )
            )
        return issues

    def _rule_n002_mixed_convention(self) -> list[Issue]:
        """Detecta arquivos que misturam camelCase e snake_case no mesmo conjunto de funções."""
        file_names: dict[str, list[str]] = defaultdict(list)
        for n in self._py_funcs:
            file_names[node_file_path(n)].append(n["label"])

        issues = []
        for fp, names in file_names.items():
            # Exclui AST visitor methods (visit_ClassName é convenção obrigatória do Python AST)
            public = [
                nm for nm in names if not nm.startswith("_") and not re.match(r"^visit_[A-Z]", nm)
            ]
            has_camel = any(_CAMEL_RE.search(nm) for nm in public)
            has_snake = any("_" in nm for nm in public)
            if not (has_camel and has_snake):
                continue
            camels = [nm for nm in public if _CAMEL_RE.search(nm)][:4]
            snakes = [nm for nm in public if "_" in nm][:4]
            issues.append(
                Issue(
                    rule_id="N002",
                    category="Nomenclatura",
                    severity=Severity.WARNING,
                    title=f"Convenção mista em `{Path(fp).name}`",
                    description=(
                        f"`{Path(fp).name}` mistura camelCase ({', '.join(camels)}) "
                        f"com snake_case ({', '.join(snakes)}). "
                        "Python usa snake_case para funções e métodos (PEP 8)."
                    ),
                    suggestion="Renomeie todas as funções camelCase para snake_case. Use `ruff` para detectar violações de PEP 8.",
                    file_path=fp,
                )
            )
        return issues

    def _rule_d001_duplicate_functions(self) -> list[Issue]:
        """Funções de corpo igual em arquivos diferentes; o nome igual, sozinho, não conta."""
        copies: dict[str, list[dict]] = defaultdict(list)
        for node in self._py_funcs:
            if body := node.get("metadata", {}).get("body_hash"):
                copies[body].append(node)
        issues = []
        for nodes in copies.values():
            paths = sorted({node_file_path(n) for n in nodes})
            if len(paths) < 2:
                continue
            names = sorted({n["label"] for n in nodes})
            shown = ", ".join(f"`{name}`" for name in names)
            in_tests = any(is_test_file(path) for path in paths)
            issues.append(
                Issue(
                    rule_id="D001",
                    category="Duplicidade",
                    severity=Severity.WARNING if in_tests else Severity.CRITICAL,
                    title=f"{shown} com o mesmo corpo em {len(paths)} arquivos",
                    description=f"O mesmo código está em: {', '.join(paths)}. "
                    "Cópias evoluem de forma divergente.",
                    suggestion="Mantenha uma só e importe-a nos demais arquivos.",
                    file_path=paths[0],
                    extra={
                        "files": [Path(path).name for path in paths],
                        "paths": paths,
                        "count": len(paths),
                    },
                )
            )
        return issues

    def _rule_d002_stem_conflict(self) -> list[Issue]:
        """Detecta operações sinônimas sobre o mesmo substantivo (create_X e add_X, delete_X e remove_X)."""
        # Detecta pares como (create_pedido, add_pedido) ou (delete_item, remove_item)
        SYNONYM_PREFIXES = [
            {"create", "add", "insert", "new"},
            {"delete", "remove", "destroy", "drop"},
            {"get", "fetch", "load", "read", "retrieve"},
            {"update", "modify", "edit", "patch", "set"},
        ]

        stem_map: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for n in self._py_funcs:
            lbl = n["label"]
            if lbl.startswith("_") or lbl.startswith("test_"):
                continue
            m = _PREFIX_RE.match(lbl)
            if not m:
                continue
            prefix = m.group(1).rstrip("_")
            stem = lbl[len(m.group(1)) :]
            if len(stem) >= 3:
                stem_map[stem][prefix].append(_fn(n))

        issues = []
        for stem, prefixes in stem_map.items():
            for synonym_group in SYNONYM_PREFIXES:
                found = {p: prefixes[p] for p in synonym_group if p in prefixes}
                if len(found) < 2:
                    continue
                # Ignora se todos os nomes completos já estão em _POLYMORPHIC_NAMES
                # (ex: delete_node/remove_node são operações legítimas em camadas distintas)
                full_names = [f"{p}_{stem}" for p in found]
                if all(n in _POLYMORPHIC_NAMES for n in full_names):
                    continue
                examples = [f"`{p}_{stem}`" for p in sorted(found)]
                issues.append(
                    Issue(
                        rule_id="D002",
                        category="Duplicidade",
                        severity=Severity.WARNING,
                        title=f"Operações sinônimas para `{stem}`: {', '.join(examples)}",
                        description=(
                            f"Existem múltiplos prefixos para a mesma operação sobre `{stem}`: "
                            f"{', '.join(examples)}. "
                            "Isso indica falta de vocabulário ubíquo no projeto."
                        ),
                        suggestion=(
                            f"Defina um padrão único para o projeto. "
                            f"Ex.: adote sempre `create_{stem}` e elimine os sinônimos. "
                            "Documente a convenção no CLAUDE.md ou ADR."
                        ),
                    )
                )
        return issues

    # ------------------------------------------------------------------
    # DOCUMENTAÇÃO
    # ------------------------------------------------------------------

    def _rule_doc01_no_docstring(self) -> list[Issue]:
        """Detecta funções públicas top-level sem docstring, agrupadas por arquivo."""
        missing = [
            n
            for n in self._py_funcs
            if not n.get("docstring")
            and not n["label"].startswith("_")
            and not n["label"].startswith("test_")
            and not n.get("metadata", {}).get("is_test")
            and n.get("type") == "function"  # só funções top-level, não métodos internos
        ]
        if not missing:
            return []

        pct = int(100 * len(missing) / max(len(self._py_funcs), 1))

        # Agrupa por arquivo
        by_file: dict[str, list[str]] = defaultdict(list)
        for n in missing:
            by_file[node_file_path(n)].append(n["label"])

        issues = []
        # Uma issue por arquivo (mais legível do que uma por função)
        for file_path, names in sorted(by_file.items(), key=lambda x: -len(x[1])):
            fname = Path(file_path).name
            if len(names) < 2:
                continue  # ignora arquivos com apenas 1 ausência
            issues.append(
                Issue(
                    rule_id="DOC01",
                    category="Documentação",
                    severity=Severity.INFO,
                    title=f"`{fname}` — {len(names)} funções sem docstring",
                    description=(
                        f"{len(names)} funções públicas em `{fname}` não têm docstring: "
                        f"{', '.join(f'`{n}`' for n in names[:6])}"
                        f"{'...' if len(names) > 6 else ''}. "
                        f"No total, {pct}% das funções do projeto carecem de documentação."
                    ),
                    suggestion=(
                        "Adicione docstrings curtas no formato Google Style:\n"
                        "```python\ndef minha_funcao(param):\n"
                        '    """Faz X para Y.\n\n'
                        "    Args:\n        param: descrição.\n"
                        '    Returns:\n        descrição.\n    """\n```'
                    ),
                    file_path=file_path,
                    extra={"count": len(names), "names": names[:12]},
                )
            )
        return issues

    # ------------------------------------------------------------------
    # ACOPLAMENTO
    # ------------------------------------------------------------------

    def _rule_a001_circular_deps(self) -> list[Issue]:
        """Detecta dependências circulares diretas entre módulos Python via grafo de importações."""
        # Constrói grafo de importações entre arquivos
        import_map: dict[str, set[str]] = defaultdict(set)
        for e in self._edges:
            if e["type"] != "imports":
                continue
            src = self._nmap.get(e["source"])
            tgt = self._nmap.get(e["target"])
            if not src or not tgt:
                continue
            sf = Path(node_file_path(src)).stem
            tf = Path(node_file_path(tgt)).stem
            if sf and tf and sf != tf:
                import_map[sf].add(tf)

        circulars: list[tuple[str, str]] = []
        seen: set[frozenset[str]] = set()
        for a, deps in import_map.items():
            for b in deps:
                if a in import_map.get(b, set()):
                    key = frozenset([a, b])
                    if key not in seen:
                        seen.add(key)
                        circulars.append((a, b))

        issues = []
        for a, b in circulars:
            issues.append(
                Issue(
                    rule_id="A001",
                    category="Acoplamento",
                    severity=Severity.CRITICAL,
                    title=f"Dependência circular: `{a}` ↔ `{b}`",
                    description=(
                        f"`{a}.py` importa `{b}.py` e vice-versa. "
                        "Dependências circulares causam ImportError em certos contextos, "
                        "dificultam testes unitários e indicam responsabilidades mal definidas."
                    ),
                    suggestion=(
                        f"Quebre o ciclo extraindo a parte compartilhada para um terceiro módulo "
                        f"(ex.: `{a}_{b}_shared.py` ou um módulo de domínio comum). "
                        "Ou inverta a dependência via injeção/interface."
                    ),
                    extra={"modules": [a, b]},
                )
            )
        return issues

    def _rule_a002_orphan_functions(self) -> list[Issue]:
        """Detecta funções sem callers nem callees; classifica em entrypoints, bases e dead code."""
        all_callers = set(self._calls_from.keys())
        all_callees = set(self._calls_to.keys())

        orphans = [
            n
            for n in self._py_funcs
            if n["id"] not in all_callers
            and n["id"] not in all_callees
            and not (n.get("metadata") or {}).get("possible_callers")
            and not n["label"].startswith("test_")
            and not n["label"].startswith("__")
            and n["label"] not in _A002_SKIP_NAMES
            and n["label"] not in _POLYMORPHIC_NAMES
        ]
        if not orphans:
            return []

        entry_by_file: dict[str, list[str]] = defaultdict(list)
        abstract_by_file: dict[str, list[str]] = defaultdict(list)
        dead_by_file: dict[str, list[str]] = defaultdict(list)

        for n in orphans:
            fp = node_file_path(n)
            if _ENTRY_POINT_FILE_RE.search(fp):
                entry_by_file[fp].append(n["label"])
            elif _ABSTRACT_FILE_RE.search(fp):
                abstract_by_file[fp].append(n["label"])
            else:
                dead_by_file[fp].append(n["label"])

        issues: list[Issue] = []
        for file_path, names in sorted(entry_by_file.items(), key=lambda x: -len(x[1])):
            if len(names) >= 2:
                issues.append(_a002_entry_issue(file_path, names))
        for file_path, names in sorted(abstract_by_file.items(), key=lambda x: -len(x[1])):
            if len(names) >= 2:
                issues.append(_a002_abstract_issue(file_path, names))
        for file_path, names in sorted(dead_by_file.items(), key=lambda x: -len(x[1])):
            if len(names) >= 2:
                issues.append(_a002_dead_issue(file_path, names))
        return issues

    # ------------------------------------------------------------------
    # SOLID
    # ------------------------------------------------------------------

    def _rule_sol002_too_many_params(self) -> list[Issue]:
        """Detecta funções/métodos com mais de 5 parâmetros (>8 = crítico)."""
        issues = []
        for n in self._py_funcs:
            sig = _parse_signature(n.get("signature"))
            if sig is None or sig.n_params <= 5:
                continue
            sev = Severity.CRITICAL if sig.n_params > 8 else Severity.WARNING
            issues.append(
                Issue(
                    rule_id="SOL002",
                    category="SOLID",
                    severity=sev,
                    title=f"`{n['label']}` — {sig.n_params} parâmetros",
                    description=(
                        f"A função `{n['label']}` em `{_fn(n)}` recebe {sig.n_params} parâmetros: "
                        f"{', '.join(f'`{p}`' for p in sig.params[:8])}"
                        f"{'...' if sig.n_params > 8 else ''}. "
                        "Listas longas de parâmetros indicam que dados relacionados deveriam "
                        "ser agrupados em um objeto, violando coesão (SRP)."
                    ),
                    suggestion=(
                        "Agrupe parâmetros relacionados em um dataclass / Pydantic model "
                        "(ex.: `RequestParams`, `RenderOptions`). "
                        "Ou use o padrão Parameter Object para reduzir a aridade."
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                    extra={"param_count": sig.n_params, "params": sig.params[:12]},
                )
            )
        return issues

    def _rule_sol003_boolean_flags(self) -> list[Issue]:
        """Detecta funções com 3+ parâmetros booleanos (flag arguments / control coupling)."""
        issues = []
        for n in self._py_funcs:
            sig = _parse_signature(n.get("signature"))
            if sig is None or sig.bool_flags < 3:
                continue
            issues.append(
                Issue(
                    rule_id="SOL003",
                    category="SOLID",
                    severity=Severity.WARNING,
                    title=f"`{n['label']}` — {sig.bool_flags} flags booleanas",
                    description=(
                        f"A função `{n['label']}` em `{_fn(n)}` tem {sig.bool_flags} parâmetros "
                        "booleanos. Flag arguments escondem múltiplos comportamentos numa só função "
                        "e multiplicam os caminhos de teste (control coupling)."
                    ),
                    suggestion=(
                        "Divida a função em variantes explícitas por comportamento, "
                        "ou substitua as flags por um Enum de modo/estratégia. "
                        "Cada função deve fazer uma coisa só."
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                    extra={"bool_flags": sig.bool_flags},
                )
            )
        return issues

    # ------------------------------------------------------------------
    # TIPAGEM
    # ------------------------------------------------------------------

    def _rule_tp001_no_type_hints(self) -> list[Issue]:
        """Detecta funções públicas top-level sem nenhuma anotação de tipo (params + retorno)."""
        issues = []
        for n in self._py_funcs:
            lbl = n["label"]
            if lbl.startswith("_") or lbl.startswith("test_"):
                continue
            if n.get("type") != "function":  # só funções top-level (métodos costumam ter self)
                continue
            sig = _parse_signature(n.get("signature"))
            if sig is None:
                continue
            # Só flaga quando NÃO há retorno anotado E nenhum parâmetro anotado.
            # (funções sem parâmetros mas com `-> X` ficam de fora)
            if sig.has_return or sig.annotated > 0:
                continue
            if sig.n_params == 0:
                continue  # função sem args e sem retorno: ruído desnecessário
            issues.append(
                Issue(
                    rule_id="TP001",
                    category="Tipagem",
                    severity=Severity.INFO,
                    title=f"`{lbl}` sem type hints em `{_fn(n)}`",
                    description=(
                        f"A função pública `{lbl}` em `{_fn(n)}` não tem anotações de tipo "
                        f"nos {sig.n_params} parâmetros nem no retorno. "
                        "Type hints documentam o contrato e habilitam checagem estática (mypy/pyright)."
                    ),
                    suggestion=(
                        "Adicione anotações: `def calcular(valor: Decimal, taxa: float) -> Decimal:`. "
                        "Rode `mypy` ou `pyright` para validar a tipagem."
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                )
            )
        return issues

    def _rule_tp003_any_overuse(self) -> list[Issue]:
        """Detecta assinaturas com uso excessivo de Any (≥4 ocorrências) — tipagem que não protege."""
        issues = []
        for n in self._py_funcs:
            if n["label"].startswith("test_"):
                continue
            sig = _parse_signature(n.get("signature"))
            if sig is None or sig.any_count < 4:
                continue
            issues.append(
                Issue(
                    rule_id="TP003",
                    category="Tipagem",
                    severity=Severity.INFO,
                    title=f"`{n['label']}` — {sig.any_count}× `Any`",
                    description=(
                        f"A assinatura de `{n['label']}` em `{_fn(n)}` usa `Any` {sig.any_count} vezes. "
                        "`Any` desliga a verificação de tipos — equivale a não tipar, "
                        "mas dá falsa sensação de segurança."
                    ),
                    suggestion=(
                        "Troque `Any` por tipos concretos, `TypeVar`, `Protocol` ou unions específicas. "
                        "Reserve `Any` apenas para fronteiras com bibliotecas sem stubs."
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                    extra={"any_count": sig.any_count},
                )
            )
        return issues

    # ------------------------------------------------------------------
    # NOMENCLATURA (complementares)
    # ------------------------------------------------------------------

    def _rule_n003_redundant_prefix(self) -> list[Issue]:
        """Detecta stutter no nome (palavra repetida): get_get_x, data_data, user_user_id."""
        issues = []
        for n in self._py_funcs:
            lbl = n["label"]
            if lbl.startswith("__"):
                continue
            m = re.search(r"(?:^|_)(\w{2,}?)_\1(?=_|$)", lbl)
            if not m:
                continue
            issues.append(
                Issue(
                    rule_id="N003",
                    category="Nomenclatura",
                    severity=Severity.INFO,
                    title=f"Prefixo redundante: `{lbl}`",
                    description=(
                        f"O nome `{lbl}` em `{_fn(n)}` repete o termo `{m.group(1)}` "
                        "consecutivamente — ruído sem valor semântico."
                    ),
                    suggestion=(
                        f"Remova a repetição (ex.: `{lbl.replace(m.group(0), m.group(1))}`). "
                        "Nomes devem ser concisos e descritivos."
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                )
            )
        return issues

    def _rule_n004_weak_test_names(self) -> list[Issue]:
        """Detecta testes com nomes pouco descritivos: test_1, test_ok, test_x, test_func."""
        weak_suffixes = frozenset(
            {
                "ok",
                "it",
                "func",
                "fn",
                "case",
                "works",
                "run",
                "thing",
                "stuff",
                "foo",
                "bar",
                "x",
                "a",
                "b",
            }
        )
        issues = []
        for n in self._py_funcs:
            lbl = n["label"]
            if not lbl.startswith("test_"):
                continue
            suffix = lbl[len("test_") :]
            weak = (
                len(suffix) <= 3
                or suffix.isdigit()
                or re.fullmatch(r"\d+", suffix) is not None
                or suffix.lower() in weak_suffixes
            )
            if not weak:
                continue
            issues.append(
                Issue(
                    rule_id="N004",
                    category="Nomenclatura",
                    severity=Severity.INFO,
                    title=f"Teste pouco descritivo: `{lbl}`",
                    description=(
                        f"O teste `{lbl}` em `{_fn(n)}` não descreve o cenário verificado. "
                        "Nomes de teste devem documentar comportamento e expectativa."
                    ),
                    suggestion=(
                        "Use o padrão `test_<unidade>_<cenario>_<resultado_esperado>` "
                        "(ex.: `test_login_com_senha_invalida_retorna_401`)."
                    ),
                    file_path=node_file_path(n),
                    line_start=n.get("line_start") or 0,
                )
            )
        return issues

    # ------------------------------------------------------------------
    # COESÃO
    # ------------------------------------------------------------------

    def _rule_co001_mixed_responsibilities(self) -> list[Issue]:
        """Arquivo de rota que também define modelos Pydantic (schemas devem estar em models/)."""
        file_types: dict[str, Counter] = defaultdict(Counter)
        for n in self._nodes:
            if not node_file_path(n).endswith(".py"):
                continue
            file_types[node_file_path(n)][n["type"]] += 1

        issues = []
        for fp, tc in file_types.items():
            fname = Path(fp).name
            is_router = _ROUTER_FILE_RE.search(fp)
            n_classes = tc.get("class", 0)
            n_endpoints = tc.get("endpoint", 0)

            # Router com classes (schemas misturados com endpoints)
            if is_router and n_classes >= 3 and n_endpoints >= 3:
                issues.append(
                    Issue(
                        rule_id="CO001",
                        category="Coesão",
                        severity=Severity.WARNING,
                        title=f"`{fname}` mistura endpoints e schemas ({n_classes} classes, {n_endpoints} endpoints)",
                        description=(
                            f"`{fname}` é um arquivo de rotas mas contém {n_classes} classes "
                            f"(schemas/requests/responses) além de {n_endpoints} endpoints. "
                            "Isso viola o SRP e torna o arquivo difícil de navegar."
                        ),
                        suggestion=(
                            f"Mova as classes Pydantic para `schemas/{fname.replace('.py', '_schemas.py')}` "
                            f"ou `models/{fname.replace('.py', '_models.py')}`. "
                            "O arquivo de rotas deve conter apenas as funções de endpoint."
                        ),
                        file_path=fp,
                        extra={"classes": n_classes, "endpoints": n_endpoints},
                    )
                )
        return issues


# ---------------------------------------------------------------------------
# Renderer HTML
# ---------------------------------------------------------------------------


def _escaped_issue(iss: Issue) -> Issue:
    """Escape project-derived text before embedding it in the HTML report."""
    extra = dict(iss.extra)
    for key in ("methods", "names", "files"):
        if key in extra:
            extra[key] = [escape(str(value)) for value in extra[key]]
    return replace(
        iss,
        title=escape(iss.title),
        description=escape(iss.description),
        suggestion=escape(iss.suggestion),
        file_path=escape(iss.file_path),
        rule_id=escape(iss.rule_id),
        extra=extra,
    )


def _render_issue_card(iss: "Issue") -> str:
    """Gera o HTML de um card individual de issue com localização, extra e sugestão."""
    iss = _escaped_issue(iss)
    loc_html = f'<span class="issue-loc">{iss.location}</span>' if iss.location else ""

    extra_html = ""
    if "method_count" in iss.extra:
        ms = iss.extra.get("methods", [])
        extra_html = (
            f'<div class="extra-block">'
            f"Métodos: {', '.join(f'<code>{m}</code>' for m in ms[:10])}"
            f"{'...' if len(ms) >= 10 else ''}"
            f"</div>"
        )
    if "names" in iss.extra:
        ns = iss.extra["names"]
        extra_html = (
            f'<div class="extra-block">'
            f"{', '.join(f'<code>{n}</code>' for n in ns[:10])}"
            f"{'...' if len(ns) >= 10 else ''}"
            f"</div>"
        )
    if "files" in iss.extra:
        extra_html = (
            f'<div class="extra-block">'
            f"Arquivos: {', '.join(f'<code>{f}</code>' for f in iss.extra['files'])}"
            f"</div>"
        )

    sug_html = (
        iss.suggestion.replace("\n", "<br>")
        .replace("```python", '<pre class="code-block">')
        .replace("```", "</pre>")
    )

    return f"""
<div class="issue issue-{iss.severity.value}">
  <div class="issue-header">
    <span class="issue-icon">{SEVERITY_ICON[iss.severity]}</span>
    <span class="issue-id">{iss.rule_id}</span>
    <span class="issue-title">{iss.title}</span>
    {loc_html}
  </div>
  <div class="issue-body">
    <p class="issue-desc">{iss.description}</p>
    {extra_html}
    <div class="issue-suggest"><strong>Sugestão:</strong> {sug_html}</div>
  </div>
</div>"""


def _render_category_section(cat_name: str, cat_desc: str, cat_issues: list) -> str:
    """Gera o HTML de uma seção de categoria com badges, cards e cabeçalho."""
    cat_critical = sum(1 for i in cat_issues if i.severity == Severity.CRITICAL)
    cat_warning = sum(1 for i in cat_issues if i.severity == Severity.WARNING)
    cat_info = sum(1 for i in cat_issues if i.severity == Severity.INFO)

    badge_parts = []
    if cat_critical:
        badge_parts.append(f'<span class="sev-badge sev-critical">{cat_critical} crítico(s)</span>')
    if cat_warning:
        badge_parts.append(f'<span class="sev-badge sev-warning">{cat_warning} aviso(s)</span>')
    if cat_info:
        badge_parts.append(f'<span class="sev-badge sev-info">{cat_info} info</span>')

    issues_html = "".join(
        _render_issue_card(iss) for iss in sorted(cat_issues, key=lambda x: x.severity.value)
    )
    return f"""
<section class="category" id="cat-{cat_name.lower()}">
  <div class="cat-header">
    <h2>{cat_name}</h2>
    <div class="cat-badges">{" ".join(badge_parts)}</div>
    <p class="cat-desc">{cat_desc}</p>
  </div>
  {issues_html}
</section>"""


class ReportRenderer:
    """
    Gera o HTML do relatório de qualidade a partir da lista de Issues.
    """

    def __init__(
        self,
        issues: list[Issue],
        project_name: str = "Projeto",
        metrics: dict | None = None,
    ) -> None:
        """Inicializa o renderer com a lista de issues, o projeto e métricas opcionais.

        ``metrics`` aceita as chaves ``token_reduction_pct``, ``ai_readiness`` e
        ``tech_debt`` para renderizar o cartão de indicadores no topo do relatório.
        """
        self.issues = issues
        self.project_name = project_name
        self.metrics = metrics or {}

    def render(self) -> str:
        """Gera o HTML completo do relatório de qualidade a partir da lista de issues."""
        by_cat: dict[str, list[Issue]] = defaultdict(list)
        for iss in self.issues:
            by_cat[iss.category].append(iss)

        counts = Counter(iss.severity for iss in self.issues)
        critical = counts[Severity.CRITICAL]
        warning = counts[Severity.WARNING]
        info = counts[Severity.INFO]
        total = len(self.issues)

        category_html = "".join(
            _render_category_section(cat_name, cat_desc, by_cat[cat_name])
            for cat_name, cat_desc in CATEGORIES
            if by_cat.get(cat_name)
        )

        toc_items = ""
        for cat_name, _ in CATEGORIES:
            cat_issues = by_cat.get(cat_name, [])
            if cat_issues:
                c = sum(1 for i in cat_issues if i.severity == Severity.CRITICAL)
                toc_items += f'<li><a href="#cat-{cat_name.lower()}">{cat_name} <span class="toc-count">{len(cat_issues)}</span>'
                if c:
                    toc_items += f' <span class="toc-crit">{c}🔴</span>'
                toc_items += "</a></li>"

        return _REPORT_HTML_TEMPLATE.format(
            project_name=escape(self.project_name),
            total=total,
            critical=critical,
            warning=warning,
            info=info,
            metrics_card=self._render_metrics_card(),
            toc_items=toc_items,
            categories=category_html,
        )

    def _render_metrics_card(self) -> str:
        """Gera o cartão de indicadores (redução de tokens, AI Readiness, Tech-Debt)."""
        if not self.metrics:
            return ""
        red = self.metrics.get("token_reduction_pct")
        ai = self.metrics.get("ai_readiness")
        debt = self.metrics.get("tech_debt")
        cards = []
        if red is not None:
            cards.append(
                f'<div class="metric metric-good"><div class="metric-val">{red:.0f}%</div>'
                f'<div class="metric-lbl">Reducao de tokens</div></div>'
            )
        if ai is not None:
            cls = "metric-good" if ai >= 70 else "metric-warn" if ai >= 40 else "metric-bad"
            cards.append(
                f'<div class="metric {cls}"><div class="metric-val">{ai}<span>/100</span></div>'
                f'<div class="metric-lbl">AI Readiness</div></div>'
            )
        if debt is not None:
            cls = "metric-good" if debt <= 20 else "metric-warn" if debt <= 50 else "metric-bad"
            cards.append(
                f'<div class="metric {cls}"><div class="metric-val">{debt}<span>/100</span></div>'
                f'<div class="metric-lbl">Tech-Debt</div></div>'
            )
        if not cards:
            return ""
        return f'<div class="metrics-row">{"".join(cards)}</div>'


# ---------------------------------------------------------------------------
# Template HTML do relatório
# ---------------------------------------------------------------------------

_REPORT_HTML_TEMPLATE = (Path(__file__).parent / "templates/report.html").read_text(
    encoding="utf-8"
)
