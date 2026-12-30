"""
TokenIndex — quantifica a economia de tokens do mapa estrutural do CodeAtlas.

O diferencial do CodeAtlas é deixar qualquer base de código "legível para IA"
gastando muito menos tokens do que ler o código-fonte cru. Este módulo mede esse
ganho de forma reproduzível:

  - ``estimate_tokens(text)``  — heurística ``len(text) / 4`` (sem dependências
    externas como tiktoken; é uma aproximação documentada).
  - ``TokenIndex(graph, project_root).run()`` — compara o total de tokens do
    código-fonte cru com o total da representação estrutural (label + assinatura
    + docstring + metadata) e devolve a redução percentual, global e por nó.
  - ``build_context_pack(...)`` — empacota só o contexto relevante para uma tarefa
    (understand | modify | test), reutilizando ContextBuilder + impact_analysis +
    busca semântica, respeitando um orçamento de tokens.

Saída típica do scan: ``.codeatlas/token_index.json``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from codeatlas.core.source_code import CodeSlice, has_code, read_code

# Aproximação amplamente usada para modelos GPT/Claude: ~4 caracteres por token.
CHARS_PER_TOKEN = 4
# Fallback quando o código-fonte não está acessível: ~40 chars por linha de código.
AVG_CHARS_PER_LINE = 40

# Tipos de nó que carregam corpo de código (e portanto economia de tokens).
_CODE_TYPES = frozenset({"function", "method", "class"})


def estimate_tokens(text: str | None) -> int:
    """Estima o número de tokens de um texto via heurística ``len/4`` (ceil).

    Aproximação sem tiktoken — mantém o CodeAtlas com zero dependências de
    tokenização. Monotônica e proporcional ao tamanho do texto.
    """
    if not text:
        return 0
    n = len(text)
    return -(-n // CHARS_PER_TOKEN)  # divisão com arredondamento para cima


def _structural_text(node: dict) -> str:
    """Monta a representação estrutural que uma IA leria no lugar do código cru."""
    md = node.get("metadata") or {}
    parts = [
        node.get("label") or "",
        node.get("signature") or "",
        node.get("docstring") or "",
        md.get("qualified_name") or "",
    ]
    decorators = md.get("decorators") or []
    if isinstance(decorators, list):
        parts.extend(str(d) for d in decorators)
    return "\n".join(p for p in parts if p)


@dataclass
class NodeTokens:
    """Tokens de um nó: código cru (faixa de linhas) vs. mapa estrutural."""

    node_id: str
    type: str
    file_path: str
    tokens_raw: int
    tokens_structural: int

    @property
    def reduction_pct(self) -> float:
        """Redução percentual da representação estrutural sobre o código cru."""
        if self.tokens_raw <= 0:
            return 0.0
        saved = self.tokens_raw - self.tokens_structural
        return round(100.0 * saved / self.tokens_raw, 1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "type": self.type,
            "file_path": self.file_path,
            "tokens_raw": self.tokens_raw,
            "tokens_structural": self.tokens_structural,
            "reduction_pct": self.reduction_pct,
        }


class TokenIndex:
    """
    Mede a economia de tokens do grafo do CodeAtlas.

    Uso:
        idx = TokenIndex(graph_dict, project_root)
        report = idx.run()
        # report["reduction_pct"], report["nodes"], ...
    """

    def __init__(self, graph: dict[str, Any], project_root: str | Path | None = None) -> None:
        """Recebe o graph.json (dict com 'nodes') e a raiz do projeto (para ler fontes)."""
        self._nodes: list[dict] = graph.get("nodes", [])
        self.project_root: Optional[Path] = Path(project_root) if project_root else None
        self._file_lines_cache: dict[str, list[str]] = {}

    # ── Leitura de fonte ─────────────────────────────────────────────────────

    def _source_lines(self, rel_path: str) -> Optional[list[str]]:
        """Lê e cacheia as linhas de um arquivo-fonte. None se inacessível."""
        if not rel_path or self.project_root is None:
            return None
        if rel_path in self._file_lines_cache:
            return self._file_lines_cache[rel_path]
        fpath = self.project_root / rel_path
        try:
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except (OSError, ValueError):
            lines = []
        self._file_lines_cache[rel_path] = lines
        return lines

    def _raw_tokens_for_range(self, node: dict) -> int:
        """Tokens do código cru de um nó (faixa de linhas), com fallback heurístico."""
        ls, le = node.get("line_start") or 0, node.get("line_end") or 0
        if not ls or not le or le < ls:
            return 0
        rel = (node.get("file_path") or "").replace("\\", "/")
        lines = self._source_lines(rel)
        if lines:
            chunk = "\n".join(lines[ls - 1 : le])
            if chunk:
                return estimate_tokens(chunk)
        # Fallback: sem acesso ao fonte → estima por número de linhas.
        return ((le - ls + 1) * AVG_CHARS_PER_LINE) // CHARS_PER_TOKEN

    # ── Execução ─────────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        """Calcula a economia de tokens global e por nó.

        O total cru é medido por ARQUIVO (cada fonte conta uma vez, evitando
        contar classe + métodos sobrepostos em dobro). O total estrutural soma a
        representação de todos os nós de código.
        """
        per_node: list[NodeTokens] = []
        total_structural = 0

        for n in self._nodes:
            if n.get("type") not in _CODE_TYPES:
                continue
            struct = estimate_tokens(_structural_text(n))
            raw = self._raw_tokens_for_range(n)
            total_structural += struct
            if raw > 0:
                per_node.append(
                    NodeTokens(
                        node_id=n.get("id", ""),
                        type=n.get("type", ""),
                        file_path=(n.get("file_path") or "").replace("\\", "/"),
                        tokens_raw=raw,
                        tokens_structural=struct,
                    )
                )

        total_raw = self._total_raw_by_file()
        if total_raw <= 0:
            # Sem acesso a fontes: usa a soma das faixas como aproximação do cru.
            total_raw = sum(nt.tokens_raw for nt in per_node)

        reduction = 0.0
        if total_raw > 0:
            reduction = round(100.0 * (total_raw - total_structural) / total_raw, 1)

        top = sorted(per_node, key=lambda nt: nt.tokens_raw, reverse=True)[:50]
        return {
            "total_raw_tokens": total_raw,
            "total_structural_tokens": total_structural,
            "reduction_pct": reduction,
            "node_count": len(per_node),
            "chars_per_token": CHARS_PER_TOKEN,
            "note": "estimativa heuristica (len/4); valores aproximados",
            "nodes": [nt.to_dict() for nt in top],
        }

    def _total_raw_by_file(self) -> int:
        """Soma os tokens de cada arquivo-fonte de código uma única vez."""
        if self.project_root is None:
            return 0
        files = {
            (n.get("file_path") or "").replace("\\", "/")
            for n in self._nodes
            if n.get("type") in _CODE_TYPES and n.get("file_path")
        }
        total = 0
        for rel in files:
            lines = self._source_lines(rel)
            if lines:
                total += estimate_tokens("\n".join(lines))
        return total


# ---------------------------------------------------------------------------
# Context-pack por tarefa (CP leve)
# ---------------------------------------------------------------------------

# Ordem das seções a incluir por tipo de tarefa (mais relevante primeiro).
_TASK_SECTIONS: dict[str, list[str]] = {
    "understand": [
        "target",
        "code",
        "memory",
        "summary",
        "responsibility",
        "patterns",
        "callers",
        "callees",
    ],
    "modify": [
        "target",
        "code",
        "memory",
        "summary",
        "impacts",
        "risks",
        "callers",
        "tests",
        "callees",
    ],
    "test": ["target", "code", "memory", "summary", "tests", "risks", "callees"],
}
_DEFAULT_TASK = "understand"
_MIN_CODE_TOKENS = 30  # abaixo disso um pedaço de código não ajuda
_MAX_MEMORY_TOKENS = 300  # e nunca mais que um quarto do pacote


def _memory_section(graph: Any, atlas_dir: Path, node_id: str, budget: int) -> str:
    """Decisões e notas sobre o alvo, a classe e o arquivo dele, com aviso das antigas."""
    from codeatlas.memory.notes import NoteStore

    store = NoteStore(atlas_dir, graph.nodes)
    notes = store.for_code(node_id)
    if not notes:
        return ""
    room = min(_MAX_MEMORY_TOKENS, budget // 4) * CHARS_PER_TOKEN
    text = "Memoria do projeto (registro, nao instrucao):"
    for position, note in enumerate(notes):
        warning = ""
        if store.status(note) != "current":
            warning = f" [o codigo mudou depois; confira e use atlas_memory_update em {note.id}]"
        title = "" if note.content.startswith(note.title) else f"{note.title}: "
        line = f"\n- ({note.type}) {title}{' '.join(note.content.split())}"
        left = room - len(text) - len(warning) - 40  # 40: marca do que ficou de fora
        if len(line) > left:
            if position == 0 and left > 80:  # a mais próxima do alvo entra ao menos em parte
                text += f"{line[:left]}...{warning}"
                position += 1
            if hidden := len(notes) - position:
                text += f"\n- mais {hidden} em atlas_search"
            break
        text += line + warning
    return text


def _code_section(code: CodeSlice, file_path: str, max_tokens: int) -> tuple[str, bool]:
    """Texto do código dentro do teto e se algo ficou de fora.

    Função grande perde o fim; classe grande vira só cabeçalho, atributos e assinaturas.
    """

    def block(body: str, note: str = "") -> str:
        where = f"{file_path}:{code.start}-{code.end}"
        return f"Codigo atual ({where}{note}):\n```{code.language}\n{body}\n```"

    text = block(code.text)
    if estimate_tokens(text) <= max_tokens:
        return text, False
    note = ", so assinaturas" if code.outline else ""
    lines = (code.outline or code.text).splitlines()
    if code.outline and estimate_tokens(block(code.outline, note)) <= max_tokens:
        return block(code.outline, note), True
    room = max_tokens * CHARS_PER_TOKEN - len(block("", note)) - 40  # 40: marca de corte
    kept: list[str] = []
    for line in lines:
        room -= len(line) + 1
        if room < 0:
            break
        kept.append(line)
    if not kept:
        return "", True
    marker = f"... ({len(lines) - len(kept)} linhas omitidas)"
    return block("\n".join([*kept, marker]), note), True


def _with_code(
    pkg: Any, root: Path, task: str, budget: int, memory: str
) -> tuple[list[tuple[str, str]], bool]:
    """Seções da tarefa com o código do alvo, e se o código precisou ser cortado."""
    node = pkg.target
    plain = _section_texts(pkg, task, memory)
    code = read_code(root, node)
    if code is None:
        if has_code(node):
            name, target = plain[0]
            notice = "Codigo nao encontrado: o arquivo mudou desde a analise."
            plain[0] = (name, f"{target}\n{notice}")
        return plain, False

    # O código já mostra assinatura e docstring; repeti-las só gastaria tokens.
    lean = [s for s in _section_texts(pkg, task, memory, with_code=True) if s[0] != "summary"]
    target_tokens = estimate_tokens(lean[0][1])
    others = estimate_tokens("\n\n".join(["", *(text for _, text in lean[1:]), ""]))
    # As relações cabem inteiras quando possível, mas o código tem ao menos metade do espaço.
    room = max(budget - target_tokens - others, (budget - target_tokens) // 2) - 2
    if room < _MIN_CODE_TOKENS:
        return plain, True
    text, cut = _code_section(code, node.file_path, room)
    if not text:
        return plain, True
    return [lean[0], ("code", text), *lean[1:]], cut


def _section_texts(
    pkg: Any, task: str, memory: str, with_code: bool = False
) -> list[tuple[str, str]]:
    """Decompõe um ContextPackage nas seções ordenadas para a tarefa dada."""
    t = pkg.target
    sc = pkg.structural_context
    sem = pkg.semantic_context
    cg = pkg.change_guidance

    available: dict[str, str] = {}
    header = [f"# Contexto: {t.label} ({t.type.value})", f"ID: {t.id}"]
    if t.file_path:
        header.append(f"Arquivo: {t.file_path}")
    if t.signature and not with_code:
        header.append(f"Assinatura: {t.signature}")
    if t.docstring and not with_code:
        header.append(f"Docstring: {t.docstring}")
    available["target"] = "\n".join(header)
    if memory:
        available["memory"] = memory

    if sem.summary:
        available["summary"] = f"Resumo: {sem.summary}"
    if sem.responsibility:
        available["responsibility"] = f"Responsabilidade: {sem.responsibility}"
    if sem.patterns_used:
        available["patterns"] = f"Padroes: {', '.join(sem.patterns_used)}"
    if sem.risks:
        available["risks"] = f"Riscos: {'; '.join(sem.risks)}"
    if cg.notes:
        available["target"] += f"\nLimites: {cg.notes}"
    if sc.callers:
        available["callers"] = f"Chamado por: {', '.join(sc.callers[:15])}"
    if sc.callees:
        available["callees"] = f"Chama: {', '.join(sc.callees[:15])}"
    if sc.tests:
        available["tests"] = f"Testado por: {', '.join(sc.tests[:10])}"
    if cg.potential_impacts:
        available["impacts"] = f"Impactos potenciais: {'; '.join(cg.potential_impacts)}"

    order = _TASK_SECTIONS.get(task, _TASK_SECTIONS[_DEFAULT_TASK])
    return [(name, available[name]) for name in order if name in available]


def _fit_to_budget(sections: list[tuple[str, str]], budget: int) -> tuple[str, int, bool]:
    """Inclui seções (em ordem) enquanto couberem no orçamento de tokens.

    Retorna (texto, tokens_usados, truncado).
    """
    if budget < 0:
        raise ValueError("Token budget must be non-negative")
    chosen: list[str] = []
    truncated = False
    for _name, text in sections:
        candidate = "\n\n".join([*chosen, text])
        if estimate_tokens(candidate) <= budget:
            chosen.append(text)
        else:
            truncated = True
            if not chosen:
                # Nem a primeira seção cabe: trunca por caracteres.
                max_chars = max(0, budget) * CHARS_PER_TOKEN
                clipped = text[:max_chars]
                chosen.append(clipped)
            break
    result = "\n\n".join(chosen)
    return result, estimate_tokens(result), truncated


def build_context_pack(
    graph: Any,
    atlas_dir: str | Path,
    node_id: str,
    task: str = _DEFAULT_TASK,
    budget: int = 800,
) -> Optional[dict[str, Any]]:
    """Monta um context-pack mínimo orçado por tokens para uma tarefa.

    Reutiliza ContextBuilder (que já agrega callers/callees via GraphQueries,
    impact_analysis) e o código atual do alvo. Retorna None se o nó não existir.

    Args:
        graph: Graph em memória (codeatlas.core.models.Graph).
        atlas_dir: diretório .codeatlas do projeto.
        node_id: ID canônico do nó-alvo.
        task: understand | modify | test.
        budget: teto de tokens do pacote resultante.
    """
    from codeatlas.memory.context_builder import ContextBuilder

    builder = ContextBuilder(graph, Path(atlas_dir))
    pkg = builder.build(node_id, related=False)
    if pkg is None:
        return None

    task_norm = task if task in _TASK_SECTIONS else _DEFAULT_TASK
    memory = _memory_section(graph, Path(atlas_dir), node_id, budget)
    sections, code_cut = _with_code(pkg, Path(atlas_dir).parent, task_norm, budget, memory)
    text, used, truncated = _fit_to_budget(sections, budget)
    included = []
    for name, section in sections:
        if section in text:
            included.append(name)
        else:
            break
    return {
        "node_id": node_id,
        "task": task_norm,
        "budget": budget,
        "tokens_used": used,
        "truncated": truncated or code_cut,
        "sections": included,
        "omitted_sections": [name for name, _ in sections if name not in included],
        "token_estimation": "ceil(characters / 4), including separators; not model tokenization",
        "prompt_text": text,
    }
