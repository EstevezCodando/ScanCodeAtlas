"""
ContextBuilder — monta ContextPackages estruturados para consumo por agentes de IA.

Usa GraphQueries para contexto estrutural (callers, callees, imports, testes)
e heurísticas de nomeação para contexto semântico (sem precisar de LLM).

O ContextPackage resultante é compatível com to_prompt_text() — pode ser
injetado diretamente num prompt de Claude, GPT ou qualquer outro LLM.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from codeatlas.core.models import (
    ChangeGuidance,
    ContextPackage,
    EdgeType,
    Graph,
    Node,
    NodeType,
    SemanticContext,
    StructuralContext,
)
from codeatlas.graph.queries import GraphQueries
from codeatlas.memory.semantic_search import SemanticSearch


class ContextBuilder:
    """
    Constrói ContextPackages ricos para consumo por agentes de IA.

    Uso:
        builder = ContextBuilder(graph, atlas_dir)
        pkg = builder.build("function:src/auth.py::authenticate")
        print(pkg.to_prompt_text())   # injeta no prompt
    """

    def __init__(self, graph: Graph, atlas_dir: Path) -> None:
        self.graph = graph
        self.atlas_dir = atlas_dir
        self._queries = GraphQueries(graph)
        self._search: Optional[SemanticSearch] = None

    def _get_search(self) -> SemanticSearch:
        if self._search is None:
            self._search = SemanticSearch(self.atlas_dir)
        return self._search

    # ── API principal ─────────────────────────────────────────────────────────

    def build(self, node_id: str, related: bool = True) -> Optional[ContextPackage]:
        """
        Constrói o ContextPackage completo para um nó.
        Retorna None se o nó não existir no grafo. ``related=False`` pula a busca de
        nós parecidos, que percorre o projeto inteiro.
        """
        node = self.graph.get_node(node_id)
        if not node:
            return None

        structural = self._build_structural(node)
        semantic = self._build_semantic(node, structural)
        change = self._build_change_guidance(node, structural)
        similar = self._find_related_nodes(node) if related else []

        return ContextPackage(
            target=node,
            structural_context=structural,
            semantic_context=semantic,
            change_guidance=change,
            related_notes=similar,
        )

    # ── Contexto estrutural ───────────────────────────────────────────────────

    def _build_structural(self, node: Node) -> StructuralContext:
        """Relações verificadas no grafo: callers, callees, imports, testes, pai."""
        callers = self._queries.find_callers(node.id, depth=1)
        callees = self._queries.find_callees(node.id, depth=1)
        imports = self._queries.find_imports(node.id)
        imported_by = self._queries.find_dependents(node.id)
        tests = self._queries.find_tests_for(node.id)

        # Nó pai (arquivo ou classe que contém este nó)
        parent_id: Optional[str] = None
        for edge in self.graph.edges_to(node.id):
            if edge.type in (EdgeType.CONTAINS, EdgeType.DEFINES):
                parent_id = edge.source_id
                break

        return StructuralContext(
            callers=[n.id for n in callers[:30]],
            callees=[n.id for n in callees[:30]],
            imports=[n.id for n in imports[:20]],
            imported_by=[n.id for n in imported_by[:20]],
            tests=[n.id for n in tests[:10]],
            parent=parent_id,
        )

    # ── Contexto semântico (heurístico, sem LLM) ──────────────────────────────

    def _build_semantic(self, node: Node, sc: StructuralContext) -> SemanticContext:
        """Contexto semântico inferido por heurísticas de nomeação e estrutura."""
        summary = _infer_summary(node)
        responsibility = _infer_responsibility(node)
        risks = _infer_risks(node, len(sc.callers), len(sc.callees))
        patterns = _infer_patterns(node)

        return SemanticContext(
            summary=summary,
            responsibility=responsibility,
            risks=risks,
            patterns_used=patterns,
        )

    # ── Orientações de mudança ────────────────────────────────────────────────

    def _build_change_guidance(self, node: Node, sc: StructuralContext) -> ChangeGuidance:
        """Analisa segurança de modificação e impactos potenciais."""
        report = self._queries.impact_analysis(node.id)

        impacts = []
        if report.direct_callers:
            impacts.append(
                f"{len(report.direct_callers)} chamador(es) direto(s): "
                + ", ".join(n.label for n in report.direct_callers[:5])
            )
        if report.indirect_callers:
            impacts.append(f"{len(report.indirect_callers)} chamador(es) indireto(s)")
        if report.dependent_files:
            impacts.append(f"Usado em {len(report.dependent_files)} arquivo(s)")

        safe = None  # Static analysis alone cannot establish change safety.
        notes_parts = []
        if report.risk_level == "low":
            notes_parts.append(
                "Nenhum impacto detectado; chamadas dinamicas podem nao estar no grafo."
            )
        else:
            notes_parts.append(
                f"Risco {report.risk_level.upper()}: {report.total_affected} ponto(s) afetado(s)."
            )
        notes_parts.append("Seguranca da mudanca nao verificada; revise o codigo e execute testes.")
        if not sc.tests:
            notes_parts.append("Sem cobertura de testes detectada.")

        return ChangeGuidance(
            safe_to_modify=safe,
            potential_impacts=impacts,
            recommended_tests=[n.id for n in report.covering_tests[:5]],
            notes=" ".join(notes_parts),
        )

    # ── Nós relacionados (semântica) ──────────────────────────────────────────

    def _find_related_nodes(self, node: Node, n: int = 5) -> list[Node]:
        """Encontra nós semanticamente similares via ChromaDB ou BM25."""
        try:
            similar = self._get_search().find_similar(node.id, n_results=n)
            return [found for r in similar if (found := self.graph.get_node(r.node_id)) is not None]
        except Exception:
            return []

    # ── Bulk build ────────────────────────────────────────────────────────────

    def build_all(
        self,
        node_types: Optional[list[NodeType]] = None,
        limit: int = 100,
    ) -> list[ContextPackage]:
        """
        Constrói ContextPackages para múltiplos nós.
        Útil para pré-computar contexto antes de servir via MCP.
        """
        nodes = list(self.graph.nodes.values())
        if node_types:
            nodes = [n for n in nodes if n.type in node_types]
        nodes = nodes[:limit]

        packages = []
        for node in nodes:
            pkg = self.build(node.id)
            if pkg:
                packages.append(pkg)
        return packages


# ---------------------------------------------------------------------------
# Heurísticas semânticas (sem LLM)
# ---------------------------------------------------------------------------


def _infer_summary(node: Node) -> str:
    """Resume o nó a partir de docstring ou assinatura."""
    if node.docstring:
        first = node.docstring.strip().splitlines()[0].strip()
        return first[:300] if first else f"{node.type.value}: {node.label}"
    if node.signature:
        return f"{node.type.value.capitalize()} {node.label} — {node.signature}"
    return f"{node.type.value.capitalize()} `{node.label}`"


_RESPONSIBILITY_HINTS: list[tuple[tuple[str, ...], str]] = [
    (
        ("auth", "login", "logout", "token", "jwt", "password", "crypt", "hash", "session"),
        "Autenticacao / Seguranca",
    ),
    (
        ("route", "endpoint", "handler", "view", "controller", "router", "api"),
        "Camada de Rotas / API",
    ),
    (
        ("model", "schema", "entity", "table", "orm", "serializ", "pydantic"),
        "Modelagem / Contratos de Dados",
    ),
    (
        ("service", "business", "logic", "process", "workflow", "usecase", "application"),
        "Logica de Negocio",
    ),
    (
        ("repo", "repository", "dao", "store", "persist", "database", "query", "crud"),
        "Acesso a Dados / Persistencia",
    ),
    (("test", "spec", "assert", "mock", "fixture", "pytest", "unittest"), "Testes / Verificacao"),
    (("util", "helper", "common", "shared", "lib", "tool", "mixin"), "Utilitarios"),
    (("config", "setting", "env", "const", "config"), "Configuracao / Constantes"),
    (
        ("import", "export", "convert", "transform", "parse", "serial", "marshal"),
        "Conversao / Transformacao",
    ),
    (
        ("send", "mail", "email", "notify", "push", "webhook", "message"),
        "Notificacao / Comunicacao",
    ),
    (("cache", "redis", "memcache", "ttl"), "Cache / Performance"),
    (("upload", "download", "file", "storage", "s3", "blob", "media"), "Armazenamento de Arquivos"),
    (("log", "audit", "trace", "monitor", "metric", "observ"), "Observabilidade / Logs"),
]


def _infer_responsibility(node: Node) -> str:
    """Infere a responsabilidade do nó por palavras-chave no label e file_path."""
    label = node.label.lower()
    fp = (node.file_path or "").lower().replace("\\", "/")

    for keywords, category in _RESPONSIBILITY_HINTS:
        if any(k in label or k in fp for k in keywords):
            return category

    # Fallback por tipo
    type_map = {
        NodeType.ENDPOINT: "Endpoint de API",
        NodeType.CLASS: "Classe de Dominio",
        NodeType.FUNCTION: "Funcao de Negocio",
        NodeType.METHOD: "Metodo de Classe",
        NodeType.MODULE: "Modulo",
        NodeType.FILE: "Arquivo",
        NodeType.TEST: "Teste",
        NodeType.NOTE: "Nota",
        NodeType.DECISION: "Decisao Arquitetural",
    }
    return type_map.get(node.type, f"Componente ({node.type.value})")


def _infer_risks(node: Node, n_callers: int, n_callees: int) -> list[str]:
    """Lista riscos potenciais identificados por heurísticas."""
    risks: list[str] = []
    label = node.label.lower()
    sig = (node.signature or "").lower()
    fp = (node.file_path or "").lower()

    if not node.docstring and node.type in (NodeType.FUNCTION, NodeType.METHOD, NodeType.CLASS):
        risks.append("Sem docstring — comportamento implicito")

    if n_callers > 15:
        risks.append(f"Alto acoplamento aferente: {n_callers} chamadores")
    elif n_callers > 5:
        risks.append(f"Acoplamento moderado: {n_callers} chamadores")

    if n_callees > 20:
        risks.append(f"Alta complexidade eferente: chama {n_callees} funcoes")

    if any(k in label for k in ("delete", "remove", "drop", "purge", "destroy", "truncate")):
        risks.append("Operacao destrutiva — verificar idempotencia e rollback")

    if any(k in label or k in sig for k in ("admin", "root", "sudo", "privilege", "superuser")):
        risks.append("Requer privilegios elevados — verificar autorizacao")

    if any(k in label for k in ("password", "secret", "token", "key", "credential", "private")):
        risks.append("Manipula dado sensivel — verificar logs e endpoints")

    if any(k in label or k in fp for k in ("migration", "migrate", "alter", "schema_change")):
        risks.append("Mudanca de schema — requer revisao de retrocompatibilidade")

    return risks


def _infer_patterns(node: Node) -> list[str]:
    """Detecta padrões de design pela estrutura do nó."""
    patterns: list[str] = []
    label = node.label.lower()
    sig = (node.signature or "").lower()

    if node.type == NodeType.ENDPOINT:
        patterns.append("REST Endpoint")
    if "factory" in label:
        patterns.append("Factory")
    if "singleton" in label or "instance" in label:
        patterns.append("Singleton")
    if "decorator" in label or sig.startswith("@"):
        patterns.append("Decorator")
    if "observer" in label or "listener" in label or "handler" in label:
        patterns.append("Observer / Event Handler")
    if "repository" in label or "repo" in label:
        patterns.append("Repository")
    if "service" in label:
        patterns.append("Service Layer")
    if node.type == NodeType.TEST:
        patterns.append("Test Case")

    return patterns
