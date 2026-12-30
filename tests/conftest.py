"""
Fixtures compartilhadas para todos os testes do Code Atlas.
"""

from __future__ import annotations

import pytest

from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.core.storage import MemoryBackend


@pytest.fixture
def memory_backend() -> MemoryBackend:
    """Backend in-memory limpo para cada teste."""
    backend = MemoryBackend()
    backend.initialize()
    return backend


@pytest.fixture
def sample_project_id() -> str:
    return "test-project-abc123"


@pytest.fixture
def sample_graph(sample_project_id: str) -> Graph:
    """Grafo mínimo com um projeto Python simulado."""
    graph = Graph(project_id=sample_project_id, name="Test Project", description="Grafo de teste")

    # Projeto raiz
    project_node = Node(
        id="project:test-project-abc123", type=NodeType.PROJECT, label="Test Project"
    )
    graph.add_node(project_node)

    # Arquivo
    file_node = Node(
        id="file:src/auth.py",
        type=NodeType.FILE,
        label="auth.py",
        file_path="src/auth.py",
    )
    graph.add_node(file_node)

    # Função
    func_node = Node(
        id="function:src/auth.py::authenticate",
        type=NodeType.FUNCTION,
        label="authenticate",
        file_path="src/auth.py",
        line_start=10,
        line_end=30,
        signature="def authenticate(username: str, password: str) -> bool",
        docstring="Autentica usuário com credenciais.",
        tags=["auth", "security"],
    )
    graph.add_node(func_node)

    # Classe
    class_node = Node(
        id="class:src/auth.py::AuthService",
        type=NodeType.CLASS,
        label="AuthService",
        file_path="src/auth.py",
        line_start=5,
        line_end=50,
    )
    graph.add_node(class_node)

    # Nota do Segundo Cérebro
    note_node = Node(
        id="note:docs/auth-decisions.md",
        type=NodeType.NOTE,
        label="Decisões de Autenticação",
        file_path="docs/auth-decisions.md",
        tags=["auth", "decisions"],
    )
    graph.add_node(note_node)

    # Arestas
    graph.add_edge(
        Edge(
            source_id="project:test-project-abc123",
            target_id="file:src/auth.py",
            type=EdgeType.CONTAINS,
        )
    )
    graph.add_edge(
        Edge(
            source_id="file:src/auth.py",
            target_id="function:src/auth.py::authenticate",
            type=EdgeType.DEFINES,
        )
    )
    graph.add_edge(
        Edge(
            source_id="file:src/auth.py",
            target_id="class:src/auth.py::AuthService",
            type=EdgeType.DEFINES,
        )
    )
    graph.add_edge(
        Edge(
            source_id="note:docs/auth-decisions.md",
            target_id="function:src/auth.py::authenticate",
            type=EdgeType.DOCUMENTS,
        )
    )

    return graph
