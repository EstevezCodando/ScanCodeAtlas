"""Pacote de contexto: traz o código do alvo para o agente não precisar abrir o arquivo."""

from __future__ import annotations

from pathlib import Path

import pytest

from codeatlas.analyzers.token_index import build_context_pack, estimate_tokens
from codeatlas.core.models import Graph
from codeatlas.graph.builder import GraphBuilder
from codeatlas.memory.context_builder import ContextBuilder
from codeatlas.scanner.file_scanner import FileScanner

SOURCE = '''import functools

def normalize(value: str) -> str:
    """Remove espacos das pontas."""
    return value.strip()

@functools.cache
def login(user: str) -> str:
    """Valida o nome."""
    # regra de negocio
    return normalize(user)

class Service:
    """Servico de contas."""

    limit = 3

    def first(self) -> int:
        """Primeiro."""
        return 1

    def second(self) -> int:
        return 2
'''
LOGIN = "function:service.py::service.login"
NORMALIZE = "function:service.py::service.normalize"
SERVICE = "class:service.py::service.Service"


def _graph(root: Path, files: dict[str, str]) -> Graph:
    for name, source in files.items():
        (root / name).write_text(source, encoding="utf-8")
    return GraphBuilder("p", "p", root).build(FileScanner(root).scan())


def _pack(root: Path, graph: Graph, node_id: str, task: str = "modify", budget: int = 800) -> dict:
    pack = build_context_pack(graph, root / ".codeatlas", node_id, task, budget)
    assert pack is not None
    assert estimate_tokens(pack["prompt_text"]) <= budget
    return pack


@pytest.mark.parametrize("task", ["understand", "modify", "test"])
def test_pack_brings_the_whole_function_with_decorators(tmp_path: Path, task: str) -> None:
    pack = _pack(tmp_path, _graph(tmp_path, {"service.py": SOURCE}), LOGIN, task)
    code = SOURCE[SOURCE.index("@functools") : SOURCE.index("class Service")].strip()
    assert code in pack["prompt_text"]
    assert "service.py:7-11" in pack["prompt_text"]
    assert "code" in pack["sections"]


def test_pack_does_not_repeat_what_the_code_already_shows(tmp_path: Path) -> None:
    text = _pack(tmp_path, _graph(tmp_path, {"service.py": SOURCE}), LOGIN)["prompt_text"]
    assert text.count("Valida o nome.") == 1
    assert text.count("def login") == 1


def test_large_function_is_cut_with_a_marker_and_keeps_the_relations(tmp_path: Path) -> None:
    big = (
        "def big(a):\n" + "".join(f"    a += {i}  # passo\n" for i in range(500)) + "    return a\n"
    )
    graph = _graph(tmp_path, {"m.py": big + "def user():\n    big(1)\n"})
    pack = _pack(tmp_path, graph, "function:m.py::m.big", budget=400)
    assert "a += 0 " in pack["prompt_text"]
    assert "linhas omitidas" in pack["prompt_text"]
    assert "m.user" in pack["prompt_text"]
    assert pack["truncated"]


def test_large_class_becomes_an_outline(tmp_path: Path) -> None:
    body = "".join(f"        x{i} = {i}\n" for i in range(300))
    source = SOURCE.replace("        return 2\n", body + "        return 2\n")
    pack = _pack(tmp_path, _graph(tmp_path, {"service.py": source}), SERVICE, budget=300)
    assert "def first(self) -> int" in pack["prompt_text"]
    assert "def second(self) -> int" in pack["prompt_text"]
    assert "x200" not in pack["prompt_text"]
    assert pack["truncated"]


def test_moved_function_is_found_by_name(tmp_path: Path) -> None:
    graph = _graph(tmp_path, {"service.py": SOURCE})
    (tmp_path / "service.py").write_text("X = 1\n" * 12 + SOURCE, encoding="utf-8")
    text = _pack(tmp_path, graph, LOGIN)["prompt_text"]
    assert "service.py:19-23" in text
    assert "# regra de negocio" in text
    assert "X = 1" not in text


def test_renamed_function_warns_instead_of_showing_other_code(tmp_path: Path) -> None:
    graph = _graph(tmp_path, {"service.py": SOURCE})
    (tmp_path / "service.py").write_text(SOURCE.replace("login", "entrar"), encoding="utf-8")
    pack = _pack(tmp_path, graph, LOGIN)
    assert "code" not in pack["sections"]
    assert "mudou desde a analise" in pack["prompt_text"]
    assert "def login(user: str) -> str" in pack["prompt_text"]


def test_missing_file_still_gives_the_structure(tmp_path: Path) -> None:
    graph = _graph(tmp_path, {"service.py": SOURCE})
    (tmp_path / "service.py").unlink()
    assert "Assinatura: def login" in _pack(tmp_path, graph, LOGIN)["prompt_text"]


def test_code_outside_the_project_is_never_read(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    graph = _graph(root, {"service.py": SOURCE})
    (tmp_path / "secret.py").write_text(SOURCE + "# segredo\n", encoding="utf-8")
    graph.nodes[LOGIN].file_path = "../secret.py"
    assert "regra de negocio" not in _pack(root, graph, LOGIN)["prompt_text"]


def test_java_method_brings_its_body(tmp_path: Path) -> None:
    source = (
        "package a;\npublic class Conta {\n"
        '    public int saldo(int x) {\n        String s = "}";\n'
        "        if (x > 0) { return x; }\n        return 0;\n    }\n"
        "    public int outro() {\n        return 9;\n    }\n}\n"
    )
    graph = _graph(tmp_path, {"Conta.java": source})
    node = next(n for n in graph.nodes.values() if n.label == "saldo")
    text = _pack(tmp_path, graph, node.id)["prompt_text"]
    assert "return 0;" in text
    assert "return 9;" not in text


def test_pack_skips_the_unused_similarity_search(tmp_path: Path, monkeypatch) -> None:
    def forbidden(*args: object) -> list:
        raise AssertionError("busca de similares custa caro e o pacote nao usa")

    monkeypatch.setattr(ContextBuilder, "_find_related_nodes", forbidden)
    _pack(tmp_path, _graph(tmp_path, {"service.py": SOURCE}), NORMALIZE)
