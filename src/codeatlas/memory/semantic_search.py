"""
SemanticSearch — busca híbrida BM25 + vetorial sobre os nós do Code Atlas.

Estratégia (inspirada no MemPalace/searcher.py):
  1. Busca vetorial via ChromaDB (alta semântica, baixo recall em termos exatos)
  2. BM25 sobre graph.json em memória (alta recall, baixa semântica)
  3. Combinação ponderada: score = 0.6 × vetorial + 0.4 × BM25 (normalizado)
  4. BM25 complementa a busca vetorial; nenhum modo garante recall completo

Funciona sem ChromaDB (fallback BM25-only automático).
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from codeatlas.memory.embedder import AtlasEmbedder
from codeatlas.memory.notes import read_notes

_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SNIPPET_CHARS = 240


def code_tokens(text: str) -> list[str]:
    """Tokens de busca: sem acentos, com o nome composto inteiro e também suas partes.

    ``TokenIndex`` gera ``tokenindex``, ``token`` e ``index``: palavras naturais encontram
    o nome, e a busca pelo nome exato continua valendo mais.
    """
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    tokens: list[str] = []
    for word in _WORD_RE.findall(folded):
        tokens.append(word.lower())
        parts = [p for p in _CAMEL_RE.sub("_", word).lower().split("_") if p]
        if len(parts) > 1:
            tokens.extend(p for p in parts if len(p) >= 2)
    return tokens


@dataclass
class SearchResult:
    """Um nó encontrado por busca semântica ou BM25."""

    node_id: str
    label: str
    node_type: str
    file_path: str
    signature: str
    similarity: float  # 0–1, maior = mais relevante
    matched_via: str  # "vector" | "bm25" | "hybrid"
    line_start: int = 0
    has_docstring: bool = False
    snippet: str = ""  # trecho do conteúdo, só para notas e decisões da memória

    def to_dict(self) -> dict:
        data = {
            "node_id": self.node_id,
            "label": self.label,
            "type": self.node_type,
            "file_path": self.file_path,
            "signature": self.signature,
            "similarity": round(self.similarity, 4),
            "matched_via": self.matched_via,
            "line_start": self.line_start,
            "has_docstring": self.has_docstring,
        }
        if self.snippet:
            data["snippet"] = self.snippet
        return data


class SemanticSearch:
    """
    Busca semântica e estrutural sobre nós do Code Atlas.

    Uso:
        search = SemanticSearch(atlas_dir)
        results = search.search("autenticacao JWT", n_results=10)
        similar = search.find_similar("function:src/auth.py::login", n_results=5)
    """

    def __init__(self, atlas_dir: Path) -> None:
        self.atlas_dir = atlas_dir
        self._embedder = AtlasEmbedder(atlas_dir)
        self._node_cache: Optional[list[dict]] = None
        self._cache_stamp: Optional[tuple] = None
        self._tokens_by_id: dict[str, list[str]] = {}

    # ── Carregamento de dados ─────────────────────────────────────────────────

    def _source_stamp(self) -> tuple:
        """Assinatura dos arquivos de origem, para notar um novo scan ou uma nova nota."""
        stamp: list[tuple[int, int] | None] = []
        for name in ("graph.json", "notes.jsonl"):
            try:
                st = (self.atlas_dir / name).stat()
                stamp.append((st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        return tuple(stamp)

    def _load_nodes(self) -> list[dict]:
        """Nós de graph.json mais as notas gravadas; recarrega se os arquivos mudarem."""
        stamp = self._source_stamp()
        if self._node_cache is None or stamp != self._cache_stamp:
            gf = self.atlas_dir / "graph.json"
            nodes = json.loads(gf.read_text(encoding="utf-8")).get("nodes", []) if stamp[0] else []
            known = {n.get("id") for n in nodes}
            nodes = nodes + [n for n in self._load_notes() if n["id"] not in known]
            self._node_cache = nodes
            self._cache_stamp = stamp
            self._tokens_by_id = {}
        return self._node_cache

    def _load_notes(self) -> list[dict]:
        """Notas ativas da memória no formato de nó."""
        return [
            {
                "id": note.id,
                "type": note.type,
                "label": note.title,
                "docstring": note.content,
                "tags": note.tags,
                "memory": True,
            }
            for note in read_notes(self.atlas_dir).values()
            if not note.retired
        ]

    def invalidate_cache(self) -> None:
        """Força recarregamento do cache no próximo acesso."""
        self._node_cache = None
        self._tokens_by_id = {}

    # ── BM25 ──────────────────────────────────────────────────────────────────

    def _bm25_scores(
        self,
        query: str,
        tokenized: list[list[str]],
        k1: float = 1.5,
        b: float = 0.75,
    ) -> list[float]:
        """Okapi BM25 sobre documentos já tokenizados. Retorna score por documento."""
        query_tokens = code_tokens(query)
        if not query_tokens or not tokenized:
            return [0.0] * len(tokenized)

        corpus_len = sum(len(d) for d in tokenized)
        avg_dl = corpus_len / max(len(tokenized), 1)
        n = len(tokenized)

        # IDF por token de query
        idf: dict[str, float] = {}
        for t in set(query_tokens):
            df = sum(1 for d in tokenized if t in set(d))
            idf[t] = math.log((n - df + 0.5) / (df + 0.5) + 1)

        scores = []
        for doc_tokens in tokenized:
            dl = len(doc_tokens)
            tf_map: dict[str, int] = {}
            for t in doc_tokens:
                tf_map[t] = tf_map.get(t, 0) + 1
            score = sum(
                idf.get(t, 0.0)
                * tf_map.get(t, 0)
                * (k1 + 1)
                / (tf_map.get(t, 0) + k1 * (1 - b + b * dl / max(avg_dl, 1)))
                for t in query_tokens
            )
            scores.append(score)
        return scores

    def _node_tokens(self, node: dict) -> list[str]:
        """Tokens do nó, calculados uma vez por carga dos dados."""
        node_id = node.get("id", "")
        if node_id not in self._tokens_by_id:
            self._tokens_by_id[node_id] = code_tokens(self._node_bm25_doc(node))
        return self._tokens_by_id[node_id]

    def _node_bm25_doc(self, node: dict) -> str:
        """Texto BM25 de um nó. Notas da memória entram inteiras; código, só o início."""
        doc = node.get("docstring", "") or ""
        parts = [
            node.get("type", ""),
            node.get("label", ""),
            node.get("signature", "") or "",
            doc if node.get("memory") else doc[:300],
            " ".join(node.get("tags", [])),
            node.get("file_path", "") or "",
        ]
        return " ".join(p for p in parts if p)

    # ── Busca vetorial ────────────────────────────────────────────────────────

    def _vector_search(
        self,
        query: str,
        n_results: int = 20,
        node_types: Optional[list[str]] = None,
    ) -> dict[str, float]:
        """
        Busca vetorial via ChromaDB.
        Retorna {node_id: similarity_score} (0–1).
        """
        where = None
        if node_types:
            where = (
                {"type": node_types[0]}
                if len(node_types) == 1
                else {"$or": [{"type": t} for t in node_types]}
            )

        result = self._embedder.query(query, n_results=n_results, where=where)
        ids = result["ids"][0] if result.get("ids") else []
        distances = result["distances"][0] if result.get("distances") else []

        return {nid: max(0.0, 1.0 - dist) for nid, dist in zip(ids, distances)}

    # ── Busca híbrida (principal) ─────────────────────────────────────────────

    def search(
        self,
        query: str,
        n_results: int = 10,
        node_types: Optional[list[str]] = None,
        vector_weight: float = 0.6,
        bm25_weight: float = 0.4,
    ) -> list[SearchResult]:
        """
        Busca híbrida: combina vetorial (ChromaDB) + BM25 (graph.json).

        Se ChromaDB não disponível, usa BM25 puro.
        Se ChromaDB disponível mas sem embeddings, usa BM25 puro.

        Retorna lista ordenada por score híbrido descendente.
        """
        all_nodes = self._load_nodes()
        filtered_nodes = (
            [n for n in all_nodes if n.get("type") in node_types] if node_types else all_nodes
        )
        if not filtered_nodes:
            return []

        has_vector = self._embedder.count() > 0
        vector_scores: dict[str, float] = {}
        if has_vector:
            vector_scores = self._vector_search(
                query, n_results=min(n_results * 3, 100), node_types=node_types
            )

        bm25_raw = self._bm25_scores(query, [self._node_tokens(n) for n in filtered_nodes])
        bm25_max = max(bm25_raw) if bm25_raw else 1.0
        bm25_scores: dict[str, float] = {
            n.get("id", ""): s / max(bm25_max, 1e-9) for n, s in zip(filtered_nodes, bm25_raw)
        }

        combined = self._combine_scores(
            vector_scores, bm25_scores, has_vector, vector_weight, bm25_weight
        )
        # O índice vetorial pode ter IDs que não existem mais: fora antes do corte.
        node_map = {n.get("id", ""): n for n in filtered_nodes}
        ranked = sorted(combined, key=lambda x: combined[x], reverse=True)
        top_ids = [node_id for node_id in ranked if node_id in node_map][:n_results]
        return self._build_search_results(
            top_ids, combined, node_map, vector_scores, bm25_scores, has_vector, query
        )

    def _combine_scores(
        self,
        vector_scores: dict,
        bm25_scores: dict,
        has_vector: bool,
        vector_weight: float,
        bm25_weight: float,
    ) -> dict:
        """Combina scores vetoriais e BM25 em um único score híbrido normalizado."""
        all_ids = set(vector_scores) | set(bm25_scores)
        if not has_vector:
            return {nid: bm25_scores.get(nid, 0.0) for nid in all_ids}
        return {
            nid: (
                vector_scores.get(nid, 0.0) * vector_weight
                + bm25_scores.get(nid, 0.0) * bm25_weight
            )
            for nid in all_ids
        }

    def _build_search_results(
        self,
        top_ids: list,
        combined: dict,
        node_map: dict,
        vector_scores: dict,
        bm25_scores: dict,
        has_vector: bool,
        query: str = "",
    ) -> list[SearchResult]:
        """Monta a lista de SearchResult a partir dos IDs rankeados e seus metadados."""
        results: list[SearchResult] = []
        for nid in top_ids:
            score = combined[nid]
            if score <= 0:
                continue
            n = node_map.get(nid)
            if not n:
                continue
            if not has_vector:
                via = "bm25"
            elif nid in vector_scores and nid in bm25_scores:
                via = "hybrid"
            elif nid in vector_scores:
                via = "vector"
            else:
                via = "bm25"
            results.append(
                SearchResult(
                    node_id=nid,
                    label=n.get("label", ""),
                    node_type=n.get("type", ""),
                    file_path=n.get("file_path", ""),
                    signature=n.get("signature", "") or "",
                    similarity=round(score, 4),
                    matched_via=via,
                    line_start=n.get("line_start", 0) or 0,
                    has_docstring=bool(n.get("docstring")),
                    snippet=_snippet(n["docstring"], query) if n.get("memory") else "",
                )
            )
        return results

    def find_similar(
        self,
        node_id: str,
        n_results: int = 5,
    ) -> list[SearchResult]:
        """
        Encontra nós semanticamente similares a um nó dado pelo seu ID.
        Usa busca vetorial se disponível, senão BM25 com o label como query.
        """
        # Tenta busca vetorial direta pela coleção ChromaDB
        if self._embedder.count() > 0:
            try:
                col = self._embedder._get_collection()
                existing = col.get(ids=[node_id], include=["documents"])
                if existing["documents"]:
                    doc = existing["documents"][0]
                    results = self.search(doc, n_results=n_results + 1)
                    return [r for r in results if r.node_id != node_id][:n_results]
            except Exception:
                pass

        # Fallback: BM25 com o label do nó como query
        nodes = self._load_nodes()
        node_dict = next((n for n in nodes if n.get("id") == node_id), None)
        if not node_dict:
            return []

        query = f"{node_dict.get('label', '')} {node_dict.get('signature', '') or ''}"
        results = self.search(query, n_results=n_results + 1)
        return [r for r in results if r.node_id != node_id][:n_results]

    def search_by_file(self, file_path: str) -> list[SearchResult]:
        """Lista todos os nós de um arquivo específico."""
        nodes = self._load_nodes()
        results = []
        for n in nodes:
            if n.get("file_path", "") == file_path:
                results.append(
                    SearchResult(
                        node_id=n.get("id", ""),
                        label=n.get("label", ""),
                        node_type=n.get("type", ""),
                        file_path=n.get("file_path", ""),
                        signature=n.get("signature", "") or "",
                        similarity=1.0,
                        matched_via="exact",
                        line_start=n.get("line_start", 0) or 0,
                        has_docstring=bool(n.get("docstring")),
                    )
                )
        return sorted(results, key=lambda r: r.line_start)


def _snippet(content: str, query: str) -> str:
    """Trecho curto da nota, centrado na primeira palavra da consulta que aparecer nela."""
    text = " ".join(content.split())
    if len(text) <= _SNIPPET_CHARS:
        return text
    lowered = text.lower()
    hits = [lowered.find(w.lower()) for w in query.split()]
    first = min((h for h in hits if h >= 0), default=0)
    start = max(0, min(first - _SNIPPET_CHARS // 3, len(text) - _SNIPPET_CHARS))
    return text[start : start + _SNIPPET_CHARS]
