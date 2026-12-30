"""
AtlasEmbedder — gera e persiste embeddings ChromaDB para os nós do grafo.

Usa a coleção "atlas_nodes" no diretório .codeatlas/chroma/.
Nós do tipo VARIABLE e IMPORT são omitidos (muito genéricos).

O texto usado para embedding de cada nó:
    "{type} {label} {signature} {docstring[:500]} {tags} {filepath[-3:]}"

Compatível com qualquer embedding function do ChromaDB (padrão = all-MiniLM-L6-v2).
Inclui fallback silencioso quando ChromaDB não está disponível.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    pass

from codeatlas.core.install import install_hint
from codeatlas.core.models import Graph, Node, NodeType

_SKIP_TYPES: frozenset[NodeType] = frozenset({NodeType.VARIABLE, NodeType.IMPORT})
_COLLECTION_NAME = "atlas_nodes"


class AtlasEmbedder:
    """
    Gerencia a coleção ChromaDB de embeddings dos nós do Code Atlas.

    Uso:
        embedder = AtlasEmbedder(atlas_dir)
        n = embedder.embed_graph(graph)   # embeda tudo, retorna contagem
        embedder.embed_node(node)         # embeda nó individual
        count = embedder.count()          # nós embedados
    """

    def __init__(self, atlas_dir: Path) -> None:
        self.atlas_dir = atlas_dir
        self._client = None
        self._collection = None
        self._available: Optional[bool] = None  # None = não testado

    # ── Inicialização ChromaDB ────────────────────────────────────────────────

    def _is_available(self) -> bool:
        """Verifica se ChromaDB está instalado (sem importar na inicialização)."""
        if self._available is None:
            try:
                import chromadb  # noqa: F401

                self._available = True
            except ImportError:
                self._available = False
        return self._available

    def _get_client(self):
        if not self._is_available():
            raise RuntimeError(f"ChromaDB nao esta instalado. Execute: {install_hint('semantic')}")
        if self._client is None:
            import chromadb

            chroma_dir = self.atlas_dir / "chroma"
            chroma_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(chroma_dir))
        return self._client

    def _get_collection(self):
        if self._collection is None:
            client = self._get_client()
            self._collection = client.get_or_create_collection(
                name=_COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    # ── Geração do documento de embedding ────────────────────────────────────

    def _node_document(self, node: Node) -> str:
        """Texto que será embedado para este nó."""
        parts: list[str] = [node.type.value, node.label]
        if node.signature:
            parts.append(node.signature)
        if node.docstring:
            parts.append(node.docstring[:500])
        if node.tags:
            parts.extend(node.tags)
        if node.file_path:
            # Inclui até 3 partes do caminho como tokens contextuais
            fp_parts = Path(node.file_path).parts
            parts.extend(fp_parts[-3:])
        return " ".join(p for p in parts if p)

    def _node_metadata(self, node: Node) -> dict:
        """Metadados que acompanham o embedding (sem o documento)."""
        return {
            "type": node.type.value,
            "label": node.label,
            "file_path": node.file_path or "",
            "line_start": node.line_start or 0,
            "signature": (node.signature or "")[:200],
            "has_docstring": bool(node.docstring),
            "tags": ",".join(node.tags),
        }

    # ── API pública ───────────────────────────────────────────────────────────

    def embed_graph(self, graph: Graph, batch_size: int = 200) -> int:
        """
        Embeda todos os nós elegíveis do grafo (upsert em lotes).
        Retorna o número de nós embedados.
        Silencioso se ChromaDB não disponível.
        """
        if not self._is_available():
            return 0

        nodes_to_embed = [n for n in graph.nodes.values() if n.type not in _SKIP_TYPES]
        if not nodes_to_embed:
            return 0

        collection = self._get_collection()
        total = 0
        for i in range(0, len(nodes_to_embed), batch_size):
            batch = nodes_to_embed[i : i + batch_size]
            collection.upsert(
                ids=[n.id for n in batch],
                documents=[self._node_document(n) for n in batch],
                metadatas=[self._node_metadata(n) for n in batch],
            )
            total += len(batch)
        return total

    def embed_node(self, node: Node) -> bool:
        """
        Embeda ou atualiza um único nó.
        Retorna True se bem-sucedido, False se ChromaDB não disponível.
        """
        if not self._is_available() or node.type in _SKIP_TYPES:
            return False
        collection = self._get_collection()
        collection.upsert(
            ids=[node.id],
            documents=[self._node_document(node)],
            metadatas=[self._node_metadata(node)],
        )
        return True

    def count(self) -> int:
        """Número de embeddings na coleção. 0 se ChromaDB não disponível."""
        if not self._is_available():
            return 0
        try:
            return self._get_collection().count()
        except Exception:
            return 0

    def query(
        self,
        query_text: str,
        n_results: int = 10,
        where: dict | None = None,
    ) -> dict:
        """
        Busca vetorial na coleção.

        Retorna dict do ChromaDB:
            {"ids": [[...]], "documents": [[...]], "metadatas": [[...]], "distances": [[...]]}
        Retorna estrutura vazia se ChromaDB não disponível ou coleção vazia.
        """
        _empty: dict[str, list[list]] = {
            "ids": [[]],
            "documents": [[]],
            "metadatas": [[]],
            "distances": [[]],
        }
        if not self._is_available():
            return _empty
        try:
            col = self._get_collection()
            count = col.count()
            if count == 0:
                return _empty
            kr = {
                "query_texts": [query_text],
                "n_results": min(n_results, count),
                "include": ["documents", "metadatas", "distances"],
            }
            if where:
                kr["where"] = where
            return col.query(**kr)
        except Exception:
            return _empty

    def close(self) -> None:
        """Libera recursos."""
        self._client = None
        self._collection = None
