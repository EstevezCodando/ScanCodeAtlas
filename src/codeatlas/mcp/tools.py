"""
Ferramentas MCP do Code Atlas — expostas a agentes de IA via protocolo MCP.

Ferramentas de código divididas em 5 categorias:
  LEITURA       atlas_status, atlas_list_nodes, atlas_get_node, atlas_get_file
  BUSCA         atlas_search, atlas_find_similar
  CONTEXTO      atlas_get_context, atlas_find_callers, atlas_find_callees,
                atlas_find_dependents, atlas_get_subgraph, atlas_context_pack
  ANÁLISE       atlas_impact_analysis, atlas_quality_issues, atlas_get_clusters,
                atlas_token_savings, atlas_readiness
  ESCRITA       atlas_memory_store, atlas_memory_update
  UTILITÁRIOS   atlas_get_wiki

Cada handler recebe (state: AtlasState, params: dict) → dict.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from codeatlas.analyzers.token_index import estimate_tokens
from codeatlas.core.models import Graph, Node, NodeType
from codeatlas.graph.queries import GraphQueries
from codeatlas.mcp.agent_tools import AGENT_TOOLS
from codeatlas.mcp.limits import DEFAULT_MAX_TOKENS, limit_response, parse_max_tokens
from codeatlas.mcp.refresh import refresh
from codeatlas.memory.notes import NoteError, NoteStore, read_notes

__all__ = ["DEFAULT_MAX_TOKENS", "TOOLS", "AtlasState", "call_tool", "get_tools_list"]

if TYPE_CHECKING:
    from codeatlas.memory.context_builder import ContextBuilder
    from codeatlas.memory.semantic_search import SemanticSearch


# ---------------------------------------------------------------------------
# Estado compartilhado do servidor MCP
# ---------------------------------------------------------------------------


@dataclass
class AtlasState:
    """Contexto do servidor MCP; ``refresh`` o mantém em dia com o código."""

    atlas_dir: Path
    graph: Graph
    queries: GraphQueries
    _search: Optional[Any] = field(default=None, repr=False)
    _builder: Optional[Any] = field(default=None, repr=False)
    _docs: Optional[Any] = field(default=None, repr=False)
    refresh_interval: float = 2.0  # segundos entre verificações de mudança no código
    checked_at: Optional[float] = field(default=None, repr=False)
    disk_stamp: Optional[tuple] = field(default=None, repr=False)
    cache: Optional[Any] = field(default=None, repr=False)

    @property
    def search(self) -> "SemanticSearch":
        if self._search is None:
            from codeatlas.memory.semantic_search import SemanticSearch

            self._search = SemanticSearch(self.atlas_dir)
        return self._search

    @property
    def builder(self) -> "ContextBuilder":
        if self._builder is None:
            from codeatlas.memory.context_builder import ContextBuilder

            self._builder = ContextBuilder(self.graph, self.atlas_dir)
        return self._builder


# ---------------------------------------------------------------------------
# Helpers de serialização
# ---------------------------------------------------------------------------


def _node_to_dict(node: Node, full: bool = False) -> dict:
    """Serializa um Node para dict compatível com respostas MCP.

    Args:
        node: O nó a serializar.
        full: Se True, inclui line_end, signature, docstring, tags e metadata.

    Returns:
        Dict com campos do nó prontos para serialização JSON.
    """
    d: dict[str, Any] = {
        "id": node.id,
        "type": node.type.value,
        "label": node.label,
        "file_path": node.file_path,
        "line_start": node.line_start,
    }
    if full:
        d["line_end"] = node.line_end
        d["signature"] = node.signature
        d["docstring"] = node.docstring
        d["tags"] = node.tags
        d["metadata"] = node.metadata
    else:
        d["signature"] = node.signature
        d["has_docstring"] = bool(node.docstring)
    return d


def _ok(data: Any) -> dict:
    """Envolve um resultado em envelope ok=True para respostas bem-sucedidas."""
    return {"ok": True, **data} if isinstance(data, dict) else {"ok": True, "data": data}


def _err(msg: str) -> dict:
    """Cria uma resposta de erro padronizada com ok=False."""
    return {"ok": False, "error": msg}


# ---------------------------------------------------------------------------
# Handlers por ferramenta
# ---------------------------------------------------------------------------


def _tool_atlas_status(state: AtlasState, params: dict) -> dict:
    """Retorna visão geral do projeto: nome, contagem de nós/arestas, clusters e guia de uso."""
    s = state.graph.stats
    clusters_file = state.atlas_dir / "clusters.json"
    n_clusters = 0
    if clusters_file.exists():
        try:
            n_clusters = json.loads(clusters_file.read_text(encoding="utf-8")).get("total", 0)
        except Exception:
            pass

    report_file = state.atlas_dir / "report.html"
    embeddings_count = state.search._embedder.count()

    return {
        "project": state.graph.name,
        "project_id": state.graph.project_id,
        "atlas_dir": str(state.atlas_dir),
        "nodes": s["total_nodes"],
        "edges": s["total_edges"],
        "clusters": n_clusters,
        "embeddings": embeddings_count,
        "has_report": report_file.exists(),
        "nodes_by_type": s["nodes_by_type"],
        "protocol": {
            "version": "codeatlas-mcp/1.0",
            "tools": len(TOOLS),
            "guide": (
                "1. Comece com atlas_status para entender o projeto.\n"
                "2. Use atlas_search para encontrar nós por semantica.\n"
                "3. Use atlas_get_context para contexto completo de um no.\n"
                "4. Use atlas_impact_analysis antes de sugerir mudancas.\n"
                "5. Use atlas_memory_store com about para registrar decisoes sobre o codigo.\n"
                "6. Respostas param em 4000 tokens; response_limit mostra o que foi cortado "
                "e max_tokens muda o teto."
            ),
        },
    }


def _tool_atlas_list_nodes(state: AtlasState, params: dict) -> dict:
    """Lista nós do grafo com filtros opcionais por tipo, arquivo ou tag. Suporta paginação."""
    node_type = params.get("node_type")
    file_path = params.get("file_path")
    limit = min(int(params.get("limit", 50)), 500)
    offset = int(params.get("offset", 0))
    tag = params.get("tag")

    nodes = list(state.graph.nodes.values())

    if node_type:
        try:
            nt = NodeType(node_type)
            nodes = [n for n in nodes if n.type == nt]
        except ValueError:
            return _err(
                f"Tipo de no invalido: {node_type!r}. Validos: {[t.value for t in NodeType]}"
            )

    if file_path:
        nodes = [n for n in nodes if n.file_path == file_path]

    if tag:
        nodes = [n for n in nodes if tag in n.tags]

    # Ordenar: arquivo → linha
    nodes.sort(key=lambda n: (n.file_path or "", n.line_start or 0))

    total = len(nodes)
    page = nodes[offset : offset + limit]

    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "nodes": [_node_to_dict(n) for n in page],
    }


def _tool_atlas_get_node(state: AtlasState, params: dict) -> dict:
    """Retorna detalhes completos de um nó pelo ID, incluindo assinatura, docstring e arestas."""
    node_id = params.get("node_id", "")
    node = state.graph.get_node(node_id)
    if not node:
        # Tenta busca fuzzy pelo label
        q = node_id.lower()
        candidates = [
            n for n in state.graph.nodes.values() if q in n.label.lower() or q in (n.id.lower())
        ]
        if candidates:
            return {
                "found": False,
                "message": f"No nao encontrado. Candidatos com '{node_id}':",
                "candidates": [_node_to_dict(n) for n in candidates[:5]],
            }
        return _err(f"No nao encontrado: {node_id!r}")

    # Arestas de saída e entrada
    edges_out = [
        {"target": e.target_id, "type": e.type.value, "weight": e.weight}
        for e in state.graph.edges_from(node_id)
    ]
    edges_in = [
        {"source": e.source_id, "type": e.type.value, "weight": e.weight}
        for e in state.graph.edges_to(node_id)
    ]

    return {
        "node": _node_to_dict(node, full=True),
        "edges_out": edges_out[:50],
        "edges_in": edges_in[:50],
        "out_count": len(edges_out),
        "in_count": len(edges_in),
    }


def _tool_atlas_get_file(state: AtlasState, params: dict) -> dict:
    """Retorna todos os nós definidos em um arquivo específico, ordenados por linha."""
    file_path = params.get("file_path", "")
    if not file_path:
        return _err("file_path e obrigatorio")

    results = state.search.search_by_file(file_path)
    if not results:
        # Tenta busca parcial
        partial = [
            r
            for r in state.search.search_by_file("")
            if file_path.lower() in (r.file_path or "").lower()
        ]
        if partial:
            return {
                "found": False,
                "message": f"Arquivo '{file_path}' nao encontrado exatamente. Similares:",
                "candidates": list({r.file_path for r in partial})[:10],
            }
        return _err(f"Nenhum no encontrado para o arquivo: {file_path!r}")

    return {
        "file_path": file_path,
        "total": len(results),
        "nodes": [r.to_dict() for r in results],
    }


def _tool_atlas_search(state: AtlasState, params: dict) -> dict:
    """Busca híbrida (vetor + BM25) sobre todos os nós. Aceita linguagem natural ou nomes exatos."""
    query = params.get("query", "").strip()
    n_results = min(int(params.get("n_results", 10)), 50)
    node_types = params.get("node_types")  # lista opcional de strings

    if not query:
        return _err("query e obrigatorio")

    results = state.search.search(query, n_results=n_results, node_types=node_types)
    found = [r.to_dict() for r in results]
    if any(r.snippet for r in results):
        store = _notes(state)
        status = {note.id: store.status(note) for note in store.active()}
        for item in found:
            if item["node_id"] in status:
                item["status"] = status[item["node_id"]]

    return {
        "query": query,
        "total": len(results),
        "has_vector": state.search._embedder.count() > 0,
        "results": found,
    }


def _tool_atlas_find_similar(state: AtlasState, params: dict) -> dict:
    """Encontra nós semanticamente similares a um nó dado pelo ID via embeddings ChromaDB."""
    node_id = params.get("node_id", "").strip()
    n_results = min(int(params.get("n_results", 5)), 20)

    if not node_id:
        return _err("node_id e obrigatorio")

    results = state.search.find_similar(node_id, n_results=n_results)
    return {
        "node_id": node_id,
        "similar": [r.to_dict() for r in results],
        "total": len(results),
    }


def _tool_atlas_get_context(state: AtlasState, params: dict) -> dict:
    """Constrói ContextPackage completo: contexto estrutural, semântico e orientações de mudança."""
    node_id = params.get("node_id", "").strip()
    if not node_id:
        return _err("node_id e obrigatorio")

    pkg = state.builder.build(node_id)
    if not pkg:
        return _err(f"No nao encontrado: {node_id!r}")

    return {
        "node_id": node_id,
        "target": _node_to_dict(pkg.target, full=True),
        "structural": {
            "callers": pkg.structural_context.callers[:20],
            "callees": pkg.structural_context.callees[:20],
            "imports": pkg.structural_context.imports[:15],
            "imported_by": pkg.structural_context.imported_by[:15],
            "tests": pkg.structural_context.tests[:10],
            "parent": pkg.structural_context.parent,
        },
        "semantic": {
            "summary": pkg.semantic_context.summary,
            "responsibility": pkg.semantic_context.responsibility,
            "risks": pkg.semantic_context.risks,
            "patterns_used": pkg.semantic_context.patterns_used,
        },
        "change_guidance": {
            "safe_to_modify": pkg.change_guidance.safe_to_modify,
            "potential_impacts": pkg.change_guidance.potential_impacts,
            "recommended_tests": pkg.change_guidance.recommended_tests,
            "notes": pkg.change_guidance.notes,
        },
        "related_nodes": [_node_to_dict(n) for n in pkg.related_notes[:5]],
        "prompt_text": pkg.to_prompt_text(),
    }


def _tool_atlas_find_callers(state: AtlasState, params: dict) -> dict:
    """Encontra todos os nós que chamam o nó dado, até a profundidade especificada."""
    node_id = params.get("node_id", "")
    depth = min(int(params.get("depth", 1)), 5)

    if not node_id:
        return _err("node_id e obrigatorio")
    if not state.graph.get_node(node_id):
        return _err(f"No nao encontrado: {node_id!r}")

    callers = state.queries.find_callers(node_id, depth=depth)
    return {
        "node_id": node_id,
        "depth": depth,
        "total": len(callers),
        "callers": [_node_to_dict(n) for n in callers],
    }


def _tool_atlas_find_callees(state: AtlasState, params: dict) -> dict:
    """Encontra todos os nós chamados pelo nó dado, até a profundidade especificada."""
    node_id = params.get("node_id", "")
    depth = min(int(params.get("depth", 1)), 5)

    if not node_id:
        return _err("node_id e obrigatorio")
    if not state.graph.get_node(node_id):
        return _err(f"No nao encontrado: {node_id!r}")

    callees = state.queries.find_callees(node_id, depth=depth)
    return {
        "node_id": node_id,
        "depth": depth,
        "total": len(callees),
        "callees": [_node_to_dict(n) for n in callees],
    }


def _tool_atlas_find_dependents(state: AtlasState, params: dict) -> dict:
    """Retorna módulos que importam ou dependem do nó dado (dependentes e imports)."""
    node_id = params.get("node_id", "")
    if not node_id:
        return _err("node_id e obrigatorio")

    dependents = state.queries.find_dependents(node_id)
    imports_of = state.queries.find_imports(node_id)
    return {
        "node_id": node_id,
        "dependents": [_node_to_dict(n) for n in dependents],
        "imports": [_node_to_dict(n) for n in imports_of],
    }


def _tool_atlas_get_subgraph(state: AtlasState, params: dict) -> dict:
    """Extrai o subgrafo k-hop em torno de um nó: todos os nós e arestas no raio de depth."""
    node_id = params.get("node_id", "")
    depth = min(int(params.get("depth", 2)), 4)

    if not node_id:
        return _err("node_id e obrigatorio")

    subgraph = state.queries.subgraph_for(node_id, depth=depth)
    nodes = [_node_to_dict(n) for n in subgraph.nodes.values()]
    edges = [
        {"source": e.source_id, "target": e.target_id, "type": e.type.value} for e in subgraph.edges
    ]
    return {
        "center": node_id,
        "depth": depth,
        "nodes": nodes,
        "edges": edges,
        "n_nodes": len(nodes),
        "n_edges": len(edges),
    }


def _tool_atlas_impact_analysis(state: AtlasState, params: dict) -> dict:
    """Analisa o impacto de modificar um nó: chamadores diretos/indiretos, nível de risco."""
    node_id = params.get("node_id", "")
    if not node_id:
        return _err("node_id e obrigatorio")

    try:
        report = state.queries.impact_analysis(node_id)
    except ValueError as e:
        return _err(str(e))

    return {
        "node_id": node_id,
        "risk_level": report.risk_level,
        "total_affected": report.total_affected,
        "direct_callers": [_node_to_dict(n) for n in report.direct_callers],
        "indirect_callers": [_node_to_dict(n) for n in report.indirect_callers[:10]],
        "dependent_files": [_node_to_dict(n) for n in report.dependent_files],
        "covering_tests": [_node_to_dict(n) for n in report.covering_tests],
        "recommendation": (
            "Mudanca de ALTO RISCO — revisar todos os chamadores e executar suite de testes."
            if report.risk_level == "high"
            else "Mudanca de risco MEDIO — validar chamadores diretos antes de deploiar."
            if report.risk_level == "medium"
            else "Mudanca de baixo risco — sem chamadores diretos conhecidos."
        ),
    }


def _tool_atlas_quality_issues(state: AtlasState, params: dict) -> dict:
    """Executa análise de qualidade de código e retorna issues detectados com sugestões de correção."""
    severity = params.get("severity")  # "critical" | "warning" | "info"
    file_path = params.get("file_path")
    limit = min(int(params.get("limit", 20)), 200)

    graph_json = state.atlas_dir / "graph.json"
    if not graph_json.exists():
        return _err("graph.json nao encontrado. Execute codeatlas scan primeiro.")

    try:
        from codeatlas.analyzers.code_quality import CodeQualityAnalyzer, Severity

        raw = json.loads(graph_json.read_text(encoding="utf-8"))
        graph_dict = raw if "nodes" in raw else {"nodes": [], "edges": []}
        issues = CodeQualityAnalyzer(graph_dict).run()
    except Exception as e:
        return _err(f"Erro ao analisar qualidade: {e}")

    # Filtros
    if severity:
        try:
            sev = Severity(severity)
            issues = [i for i in issues if i.severity == sev]
        except ValueError:
            pass

    if file_path:
        issues = [i for i in issues if file_path in (i.file_path or "")]

    from codeatlas.analyzers.code_quality import Severity as Sev

    rank = {Sev.CRITICAL: 0, Sev.WARNING: 1, Sev.INFO: 2}
    issues.sort(key=lambda i: rank[i.severity])
    shown = issues[:limit]

    return {
        "total": len(issues),
        "returned": len(shown),
        "critical": sum(1 for i in issues if i.severity == Sev.CRITICAL),
        "warning": sum(1 for i in issues if i.severity == Sev.WARNING),
        "info": sum(1 for i in issues if i.severity == Sev.INFO),
        "issues": [
            {
                "rule": i.rule_id,
                "severity": i.severity.value,
                "category": i.category,
                "title": i.title,
                "description": i.description,
                "suggestion": i.suggestion,
                "file_path": i.file_path,
                "line": i.line_start,
            }
            for i in shown
        ],
    }


_CLUSTER_SAMPLE = 20  # nós mostrados por cluster


def _tool_atlas_get_clusters(state: AtlasState, params: dict) -> dict:
    """Retorna os clusters Louvain detectados no projeto, com métricas por comunidade."""
    clusters_file = state.atlas_dir / "clusters.json"
    if not clusters_file.exists():
        return _err("clusters.json nao encontrado. Execute codeatlas scan para gerar clusters.")

    data = json.loads(clusters_file.read_text(encoding="utf-8"))
    cluster_id = params.get("cluster_id")
    fields = ["id", "label", "count", "dominant_type"]
    if params.get("include_nodes", False):
        fields.append("nodes")
    # Posição, cor e filiação completa servem só ao visualizador.
    clusters = [
        {k: c[k][:_CLUSTER_SAMPLE] if k == "nodes" else c[k] for k in fields if k in c}
        for c in data.get("clusters", [])
        if not cluster_id or c.get("id") == cluster_id
    ]

    return {
        "total": data.get("total", 0),
        "clusters": clusters,
    }


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)


def _wiki_sections(text: str) -> list[tuple[int, str, str]]:
    """Seções do documento: (nível, título, conteúdo até o próximo título igual ou maior)."""
    marks = [(len(m[1]), m[2], m.start()) for m in _HEADING_RE.finditer(text)]
    sections = []
    for i, (level, title, start) in enumerate(marks):
        end = next((s for lv, _, s in marks[i + 1 :] if lv <= level), len(text))
        sections.append((level, title, text[start:end].strip()))
    return sections


def _tool_atlas_get_wiki(state: AtlasState, params: dict) -> dict:
    """Índice da ARCHITECTURE.md com a visão geral, ou uma seção pedida pelo título."""
    arch_file = state.atlas_dir / "ARCHITECTURE.md"
    context_file = state.atlas_dir / "context.json"
    if not arch_file.exists() and not context_file.exists():
        return _err(
            "Documentacao nao encontrada. Execute codeatlas scan para gerar ARCHITECTURE.md."
        )

    text = arch_file.read_text(encoding="utf-8") if arch_file.exists() else ""
    sections = _wiki_sections(text)
    chapters = [s for s in sections if s[0] == 2]

    wanted = str(params.get("section") or "").strip().lower()
    if wanted:
        for _, title, content in sections:
            if title.lower().strip("`") == wanted.strip("`"):
                return {"section": title, "content": content}
        return _err(f"Secao nao encontrada: {wanted!r}. Secoes: {[t for _, t, _ in chapters]}")

    result: dict[str, Any] = {
        "project": state.graph.name,
        "overview": chapters[0][2] if chapters else text,
        "sections": [{"title": t, "tokens": estimate_tokens(c)} for _, t, c in chapters],
    }
    if params.get("include_context") and context_file.exists():
        try:
            result["context_json"] = json.loads(context_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    return result


def _notes(state: AtlasState) -> NoteStore:
    return NoteStore(state.atlas_dir, state.graph.nodes)


def _tool_atlas_memory_store(state: AtlasState, params: dict) -> dict:
    """Grava uma nota ou decisão, ligada ao código de ``about``.

    Devolve em ``related`` as notas ativas sobre o mesmo código, que podem ter ficado
    contraditórias com a nova.
    """

    def as_list(value: Any) -> list[str]:
        return [str(v) for v in value] if isinstance(value, list) else [str(value)] * bool(value)

    store = _notes(state)
    try:
        note = store.add(
            str(params.get("content") or ""),
            title=str(params.get("title") or ""),
            type=str(params.get("type") or "note"),
            tags=as_list(params.get("tags")),
            about=as_list(params.get("about")),
            replaces=str(params.get("replaces") or ""),
        )
    except NoteError as exc:
        return _err(str(exc))
    node = note.to_node()
    for other in read_notes(state.atlas_dir).values():
        if other.retired:
            state.graph.nodes.pop(other.id, None)
    state.graph.nodes[note.id] = node

    # Embeda o novo nó (silencioso se ChromaDB não disponível)
    try:
        state.search._embedder.embed_node(node)
    except Exception:
        pass

    related = {
        other.id: {"note_id": other.id, "title": other.title}
        for item in note.about
        for other in store.for_code(item["target"])
        if other.id != note.id
    }
    answer = {"stored": True, "node_id": note.id, "type": note.type, "title": note.title}
    if related:
        answer["related"] = list(related.values())[:5]
        answer["hint"] = "Se alguma contradiz a nova, aposente-a com atlas_memory_update."
    return answer


def _tool_atlas_memory_update(state: AtlasState, params: dict) -> dict:
    """Confirma uma nota para o código atual, ou a aposenta com um motivo."""
    note_id, action = str(params.get("note_id") or ""), params.get("action")
    store = _notes(state)
    try:
        if action == "confirm":
            note = store.confirm(note_id)
        elif action == "retire":
            note = store.retire(note_id, str(params.get("reason") or ""))
            state.graph.nodes.pop(note.id, None)
        else:
            return _err("action deve ser confirm ou retire")
    except NoteError as exc:
        return _err(str(exc))
    return _ok({"note_id": note.id, "status": "retired" if note.retired else store.status(note)})


def _tool_atlas_token_savings(state: AtlasState, params: dict) -> dict:
    """Retorna a economia de tokens do mapa estrutural (token_index.json).

    Se o arquivo não existir, calcula on-the-fly a partir do graph.json. Lista só os
    maiores nós (``limit``, padrão 10).
    """
    limit = max(0, int(params.get("limit", 10)))

    def trimmed(report: dict) -> dict:
        return _ok({**report, "nodes": report.get("nodes", [])[:limit]})

    cache = state.atlas_dir / "token_index.json"
    if cache.exists():
        try:
            return trimmed(json.loads(cache.read_text(encoding="utf-8")))
        except Exception:
            pass

    graph_json = state.atlas_dir / "graph.json"
    if not graph_json.exists():
        return _err("graph.json nao encontrado. Execute codeatlas scan primeiro.")
    try:
        from codeatlas.analyzers.token_index import TokenIndex

        raw = json.loads(graph_json.read_text(encoding="utf-8"))
        graph_dict = raw if "nodes" in raw else {"nodes": [], "edges": []}
        return trimmed(TokenIndex(graph_dict, state.atlas_dir.parent).run())
    except Exception as e:
        return _err(f"Erro ao calcular economia de tokens: {e}")


def _tool_atlas_readiness(state: AtlasState, params: dict) -> dict:
    """Retorna AI Readiness Score + Tech-Debt contextual (readiness.json).

    Se o arquivo não existir, calcula on-the-fly a partir do graph.json.
    """
    cache = state.atlas_dir / "readiness.json"
    if cache.exists():
        try:
            return _ok(json.loads(cache.read_text(encoding="utf-8")))
        except Exception:
            pass

    graph_json = state.atlas_dir / "graph.json"
    if not graph_json.exists():
        return _err("graph.json nao encontrado. Execute codeatlas scan primeiro.")
    try:
        from codeatlas.analyzers.readiness import ReadinessAnalyzer

        raw = json.loads(graph_json.read_text(encoding="utf-8"))
        graph_dict = raw if "nodes" in raw else {"nodes": [], "edges": []}
        return _ok(ReadinessAnalyzer(graph_dict).run())
    except Exception as e:
        return _err(f"Erro ao calcular readiness: {e}")


def _tool_atlas_context_pack(state: AtlasState, params: dict) -> dict:
    """Monta um context-pack mínimo orçado por tokens para um nó e uma tarefa.

    task: understand | modify | test. budget: teto de tokens (padrao 800).
    """
    node_id = params.get("node_id", "").strip()
    if not node_id:
        return _err("node_id e obrigatorio")
    task = params.get("task", "understand")
    try:
        budget = int(params.get("budget", 800))
    except (TypeError, ValueError):
        budget = 800

    try:
        from codeatlas.analyzers.token_index import build_context_pack

        pack = build_context_pack(state.graph, state.atlas_dir, node_id, task, budget)
    except Exception as e:
        return _err(f"Erro ao montar context-pack: {e}")

    if pack is None:
        return _err(f"No nao encontrado: {node_id}")
    return _ok(pack)


# ---------------------------------------------------------------------------
# Registro de ferramentas — schema MCP + handler
# ---------------------------------------------------------------------------

Handler = Callable[[AtlasState, dict], dict]

TOOLS: dict[str, dict] = {
    "atlas_status": {
        "description": (
            "Retorna visao geral do projeto Code Atlas: nome, contagem de nos, "
            "arestas, clusters, embeddings e protocolo de uso. "
            "SEMPRE chame primeiro ao iniciar uma sessao."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
        "handler": _tool_atlas_status,
    },
    "atlas_list_nodes": {
        "description": (
            "Lista nos do grafo com filtros opcionais por tipo, arquivo ou tag. "
            "Suporta paginacao via offset/limit."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_type": {
                    "type": "string",
                    "description": (
                        "Filtrar por tipo. Valores: project, file, module, class, "
                        "function, method, endpoint, test, note, decision, variable, import"
                    ),
                },
                "file_path": {"type": "string", "description": "Filtrar por arquivo"},
                "tag": {"type": "string", "description": "Filtrar por tag"},
                "limit": {"type": "integer", "description": "Maximo de resultados (padrao 50)"},
                "offset": {"type": "integer", "description": "Paginacao (padrao 0)"},
            },
        },
        "handler": _tool_atlas_list_nodes,
    },
    "atlas_get_node": {
        "description": (
            "Retorna detalhes completos de um no pelo ID, incluindo assinatura, "
            "docstring, arestas de entrada e saida."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "ID canônico do no (ex: function:src/auth.py::authenticate)",
                },
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_get_node,
    },
    "atlas_get_file": {
        "description": "Retorna todos os nos definidos em um arquivo especifico.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Caminho relativo do arquivo (ex: src/auth/login.py)",
                },
            },
            "required": ["file_path"],
        },
        "handler": _tool_atlas_get_file,
    },
    "atlas_search": {
        "description": (
            "Busca hibrida (semantica + BM25) sobre todos os nos do grafo. "
            "Aceita linguagem natural, nomes de funcoes, ou descricoes de comportamento."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Termo ou descricao a buscar",
                },
                "n_results": {
                    "type": "integer",
                    "description": "Numero de resultados (padrao 10, max 50)",
                },
                "node_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Filtrar por tipos de no (ex: ['function', 'class'])",
                },
            },
            "required": ["query"],
        },
        "handler": _tool_atlas_search,
    },
    "atlas_find_similar": {
        "description": "Encontra nos semanticamente similares a um no dado pelo ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID do no de referencia"},
                "n_results": {
                    "type": "integer",
                    "description": "Quantos similares retornar (padrao 5)",
                },
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_find_similar,
    },
    "atlas_get_context": {
        "description": "Contexto completo de um no: relacoes, resumo, riscos e orientacoes de mudanca.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "ID do no (ex: function:src/auth.py::authenticate)",
                },
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_get_context,
    },
    "atlas_find_callers": {
        "description": (
            "Encontra quem chama uma funcao ou metodo. Suporta busca transitive (depth > 1)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID da funcao/metodo"},
                "depth": {
                    "type": "integer",
                    "description": "Profundidade da busca (1=diretos, padrao 1)",
                },
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_find_callers,
    },
    "atlas_find_callees": {
        "description": "Encontra funcoes chamadas por um no. Suporta busca transitiva.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID da funcao/metodo"},
                "depth": {"type": "integer", "description": "Profundidade (padrao 1)"},
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_find_callees,
    },
    "atlas_find_dependents": {
        "description": "Encontra arquivos e modulos que dependem (importam) de um no.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID do modulo/arquivo"},
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_find_dependents,
    },
    "atlas_get_subgraph": {
        "description": (
            "Extrai o subgrafo (vizinhança k-hop) ao redor de um no. "
            "Util para entender o contexto local de uma funcao ou modulo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "No central"},
                "depth": {"type": "integer", "description": "Profundidade (padrao 2, max 4)"},
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_get_subgraph,
    },
    "atlas_impact_analysis": {
        "description": (
            "Analisa o impacto de modificar um no: callers diretos/indiretos, "
            "arquivos dependentes, testes de cobertura e nivel de risco (low/medium/high). "
            "SEMPRE use antes de sugerir mudancas de codigo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "ID do no a analisar",
                },
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_impact_analysis,
    },
    "atlas_quality_issues": {
        "description": "Lista problemas apontados pela analise estatica, os criticos primeiro.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "severity": {
                    "type": "string",
                    "description": "Filtrar por severidade: critical, warning, info",
                },
                "file_path": {
                    "type": "string",
                    "description": "Filtrar por arquivo especifico",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximo de issues (padrao 20)",
                },
            },
        },
        "handler": _tool_atlas_quality_issues,
    },
    "atlas_get_clusters": {
        "description": (
            "Retorna as comunidades detectadas pelo algoritmo Louvain. "
            "Cada cluster representa um agrupamento funcional de nos relacionados."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_nodes": {
                    "type": "boolean",
                    "description": "Incluir amostra de 20 nos por cluster (padrao false)",
                },
                "cluster_id": {"type": "string", "description": "So este cluster"},
            },
        },
        "handler": _tool_atlas_get_clusters,
    },
    "atlas_get_wiki": {
        "description": (
            "Retorna a visao geral e o indice da documentacao de arquitetura. "
            "Passe section para ler uma secao (## ou ###) pelo titulo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "section": {"type": "string", "description": "Titulo da secao"},
                "include_context": {
                    "type": "boolean",
                    "description": "Incluir context.json (padrao false)",
                },
            },
        },
        "handler": _tool_atlas_get_wiki,
    },
    "atlas_memory_store": {
        "description": (
            "Grava uma decisao, pratica ou nota. Ligada ao codigo por about, volta sozinha no "
            "atlas_context_pack e avisa quando ele muda."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "O que foi decidido e por que",
                },
                "title": {
                    "type": "string",
                    "description": "Titulo curto",
                },
                "type": {
                    "type": "string",
                    "description": "Tipo: note (padrao), decision, practice, use_case",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "about": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Nomes ou IDs de simbolos, ou arquivos",
                },
                "replaces": {"type": "string", "description": "ID da nota substituida"},
            },
            "required": ["content"],
        },
        "handler": _tool_atlas_memory_store,
    },
    "atlas_memory_update": {
        "description": "Revisa uma nota: confirm (ainda vale) ou retire (com reason).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "string"},
                "action": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["note_id", "action"],
        },
        "handler": _tool_atlas_memory_update,
    },
    "atlas_token_savings": {
        "description": "Economia de tokens do mapa em relacao a ler o codigo, global e por no.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Nos listados (padrao 10)"},
            },
        },
        "handler": _tool_atlas_token_savings,
    },
    "atlas_readiness": {
        "description": (
            "Retorna dois indicadores 0-100: AI Readiness Score (quao pronto o codigo "
            "esta para consumo por IA — tipagem, docstrings, tamanho, acoplamento, testes) "
            "e Tech-Debt contextual (dividas ponderadas por centralidade e exposicao de API)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
        "handler": _tool_atlas_readiness,
    },
    "atlas_context_pack": {
        "description": (
            "Monta um pacote de contexto minimo e orcado por tokens para um no e uma "
            "tarefa (understand | modify | test): codigo atual do alvo, callers/callees, "
            "impactos, riscos e testes, ate caber no budget. Dispensa abrir o arquivo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "ID canonico do no-alvo (ex: function:src/auth.py::authenticate)",
                },
                "task": {
                    "type": "string",
                    "description": "Tipo de tarefa: understand (padrao), modify, test",
                },
                "budget": {
                    "type": "integer",
                    "description": "Teto de tokens do pacote (padrao 800)",
                },
            },
            "required": ["node_id"],
        },
        "handler": _tool_atlas_context_pack,
    },
}


TOOLS.update(AGENT_TOOLS)


def get_tools_list() -> list[dict]:
    """Retorna a lista de ferramentas no formato do protocolo MCP."""
    return [
        {
            "name": name,
            "description": spec["description"],
            "inputSchema": spec["inputSchema"],
        }
        for name, spec in TOOLS.items()
    ]


def call_tool(state: AtlasState, name: str, params: dict) -> dict:
    """
    Despacha uma chamada de ferramenta para o handler correspondente.
    Retorna dict com resultado ou erro, dentro do teto de tokens (``max_tokens``).
    """
    params = params or {}
    if name not in TOOLS:
        return _err(f"Ferramenta desconhecida: {name!r}. Disponiveis: {list(TOOLS.keys())}")
    try:
        refresh(state)
    except Exception as exc:  # responde com o grafo anterior
        print(f"[codeatlas-mcp] Atualizacao falhou: {exc}", file=sys.stderr)
    try:
        result = TOOLS[name]["handler"](state, params)
    except Exception as exc:
        return _err(f"Erro ao executar {name}: {type(exc).__name__}: {exc}")
    return limit_response(result, parse_max_tokens(params.get("max_tokens")))
