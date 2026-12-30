"""Relações TESTS: quais testes exercitam cada função, e a nota de testes que sai delas."""

from __future__ import annotations

from pathlib import Path

from codeatlas.analyzers.readiness import ReadinessAnalyzer
from codeatlas.core.models import EdgeType, Graph
from codeatlas.exporters.json_exporter import JsonExporter
from codeatlas.graph.builder import GraphBuilder
from codeatlas.graph.queries import GraphQueries
from codeatlas.scanner.file_scanner import FileScanner

PROD = (
    "def used(): ...\ndef helped(): ...\ndef fixed(): ...\n"
    "def untested(): ...\ndef _private(): ...\n"
    "class Svc:\n    def go(self): ...\n"
)


def _build(root: Path, files: dict[str, str]) -> Graph:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return GraphBuilder("p", "p", root).build(FileScanner(root).scan())


def _tests(graph: Graph) -> set[tuple[str, str]]:
    return {
        (graph.nodes[e.source_id].label, graph.nodes[e.target_id].label)
        for e in graph.edges
        if e.type == EdgeType.TESTS
    }


def test_links_direct_helper_and_fixture_use(tmp_path: Path) -> None:
    graph = _build(
        tmp_path,
        {
            "app.py": PROD,
            "tests/conftest.py": (
                "import pytest\nfrom app import fixed\n"
                "@pytest.fixture\ndef ready():\n    return fixed()\n"
            ),
            "tests/test_app.py": (
                "from app import used, helped, Svc\n"
                "def _helper():\n    helped()\n"
                "def test_direct():\n    used()\n"
                "def test_helper():\n    _helper()\n"
                "def test_fixture(ready): ...\n"
                "class TestSvc:\n    def test_go(self):\n        Svc().go()\n"
            ),
        },
    )
    assert _tests(graph) == {
        ("test_direct", "used"),
        ("test_helper", "helped"),
        ("test_fixture", "fixed"),
        ("test_go", "Svc"),
        ("test_go", "go"),
    }


def test_fixture_annotation_types_the_test_parameter(tmp_path: Path) -> None:
    homonyms = "class A:\n    def go(self): ...\nclass B:\n    def go(self): ...\n"
    test = (
        "import pytest\nfrom app import A\n"
        "@pytest.fixture\ndef svc() -> A: ...\n"
        "def test_it(svc):\n    svc.go()\n"
    )
    graph = _build(tmp_path, {"app.py": homonyms, "test_app.py": test})
    covered = {e.target_id for e in graph.edges if e.type == EdgeType.TESTS}
    assert covered == {"method:app.py::app.A.go"}


def test_impact_analysis_names_the_covering_tests(tmp_path: Path) -> None:
    test = "from app import used\ndef test_direct():\n    used()\n"
    graph = _build(tmp_path, {"app.py": PROD, "tests/test_app.py": test})
    report = GraphQueries(graph).impact_analysis("function:app.py::app.used")
    assert [n.label for n in report.covering_tests] == ["test_direct"]
    assert GraphQueries(graph).find_tests_for("function:app.py::app.untested") == []


def test_production_calls_are_not_test_links(tmp_path: Path) -> None:
    source = "def used(): ...\ndef caller():\n    used()\n"
    assert _tests(_build(tmp_path, {"app.py": source})) == set()


def _tested_factor(root: Path, graph: Graph) -> float:
    import json

    path = JsonExporter().export(graph, root / "graph.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return ReadinessAnalyzer(data, issues=[]).run()["factors"]["tested"]


def test_score_counts_only_public_production_functions_with_a_test(tmp_path: Path) -> None:
    test = "from app import used\ndef helper(): ...\ndef test_direct():\n    used()\n"
    graph = _build(tmp_path, {"app.py": PROD, "tests/test_app.py": test})
    # públicas de produção: used, helped, fixed, untested e Svc.go
    assert _tested_factor(tmp_path, graph) == 0.2


def test_score_is_zero_when_tests_touch_nothing(tmp_path: Path) -> None:
    test = "".join(f"def test_{i}(): ...\n" for i in range(9))
    graph = _build(tmp_path, {"app.py": PROD, "tests/test_app.py": test})
    assert _tested_factor(tmp_path, graph) == 0
