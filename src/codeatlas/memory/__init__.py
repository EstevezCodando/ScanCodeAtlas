"""
codeatlas.memory — módulo de memória semântica para agentes de IA.

Expõe:
  AtlasEmbedder    — gera e persiste embeddings ChromaDB dos nós do grafo
  SemanticSearch   — busca híbrida BM25 + vetorial sobre os nós
  ContextBuilder   — monta ContextPackages estruturados para consumo por LLMs
"""

from codeatlas.memory.context_builder import ContextBuilder
from codeatlas.memory.embedder import AtlasEmbedder
from codeatlas.memory.semantic_search import SearchResult, SemanticSearch

__all__ = [
    "AtlasEmbedder",
    "SemanticSearch",
    "SearchResult",
    "ContextBuilder",
]
