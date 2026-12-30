"""Resolução de chamadas Python: cada aresta CALLS deve apontar para o alvo real."""

from __future__ import annotations

from pathlib import Path

import pytest

from codeatlas.core.models import EdgeType, Graph
from codeatlas.graph.builder import GraphBuilder
from codeatlas.scanner.file_scanner import FileScanner


def _build(root: Path, files: dict[str, str]) -> Graph:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return GraphBuilder("p", "p", root).build(FileScanner(root).scan())


def _calls(graph: Graph) -> set[tuple[str, str]]:
    def name(node_id: str) -> str:
        return graph.nodes[node_id].metadata["qualified_name"]

    return {(name(e.source_id), name(e.target_id)) for e in graph.edges if e.type == EdgeType.CALLS}


def test_builtin_and_external_methods_are_not_linked_to_project_methods(tmp_path: Path) -> None:
    graph = _build(
        tmp_path,
        {
            "tax.py": "class Taxonomy:\n    def get(self): ...\n    def loads(self): ...\n",
            "use.py": (
                "import json\n"
                "def f(params: dict, other):\n"
                "    params.get('a')\n    other.get('b')\n    {}.get('c')\n"
                "    json.loads('1').get('d')\n"
            ),
        },
    )
    assert _calls(graph) == set()


HOMONYMS = "class A:\n    def run(self): ...\nclass B:\n    def run(self): ...\n"


@pytest.mark.parametrize(
    "body",
    [
        "from m import A\ndef f():\n    a = A()\n    a.run()\n",
        "from m import A\ndef f(a: A):\n    a.run()\n",
        "from m import A\ndef f(a: 'A | None'):\n    a.run()\n",
        "from typing import Optional\nfrom m import A\ndef f(a: Optional[A]):\n    a.run()\n",
        "import m\ndef f():\n    m.A().run()\n",
        "import m as z\ndef f():\n    x: z.A = make()\n    x.run()\n",
        "def f():\n    from m import A as Z\n    with Z() as a:\n        a.run()\n",
        "from m import A\ndef mk() -> A: ...\ndef f():\n    mk().run()\n",
    ],
)
def test_receiver_type_picks_the_right_homonym(tmp_path: Path, body: str) -> None:
    calls = _calls(_build(tmp_path, {"m.py": HOMONYMS, "use.py": body}))
    assert ("use.f", "m.A.run") in calls
    assert ("use.f", "m.B.run") not in calls


def test_self_attributes_properties_and_inheritance(tmp_path: Path) -> None:
    source = (
        "from m import A, B\n"
        "class Base:\n    def shared(self): ...\n"
        "class Svc(Base):\n"
        "    dep: B\n"
        "    def __init__(self, given: A):\n        self.given = given\n"
        "    @property\n    def lazy(self) -> 'B': ...\n"
        "    def go(self):\n"
        "        self.given.run()\n        self.shared()\n"
        "    def other(self):\n        self.lazy.run()\n"
        "    def third(self):\n        self.dep.run()\n"
        "    def shadow(self):\n        super().shared()\n"
    )
    calls = _calls(_build(tmp_path, {"m.py": HOMONYMS, "s.py": source}))
    assert {t for s, t in calls if s == "s.Svc.go"} == {"m.A.run", "s.Base.shared"}
    assert {t for s, t in calls if s == "s.Svc.other"} == {"m.B.run", "s.Svc.lazy"}
    assert {t for s, t in calls if s == "s.Svc.third"} == {"m.B.run"}
    assert {t for s, t in calls if s == "s.Svc.shadow"} == {"s.Base.shared"}


def test_calls_belong_to_the_method_that_makes_them(tmp_path: Path) -> None:
    source = (
        "def one(): ...\ndef two(): ...\n"
        "class A:\n    def run(self):\n        one()\n"
        "class B:\n    def run(self):\n        two()\n"
    )
    assert _calls(_build(tmp_path, {"m.py": source})) == {
        ("m.A.run", "m.one"),
        ("m.B.run", "m.two"),
    }


def test_imports_resolve_across_packages(tmp_path: Path) -> None:
    calls = _calls(
        _build(
            tmp_path,
            {
                "src/pkg/__init__.py": "from pkg.impl import work\n",
                "src/pkg/impl.py": "def work(): ...\n",
                "src/pkg/noise.py": "def work(): ...\n",
                "src/pkg/sub/__init__.py": "",
                "src/pkg/sub/rel.py": "from ..impl import work as w\ndef f():\n    w()\n",
                "src/pkg/reexport.py": "from pkg import work\ndef f():\n    work()\n",
                "src/pkg/star.py": "from pkg.impl import *\ndef f():\n    work()\n",
            },
        )
    )
    assert {t for _, t in calls} == {"pkg.impl.work"}
    assert len(calls) == 3


def test_constructor_links_to_class_and_init(tmp_path: Path) -> None:
    source = "class A:\n    def __init__(self): ...\ndef f():\n    A()\n"
    assert _calls(_build(tmp_path, {"m.py": source})) == {("m.f", "m.A"), ("m.f", "m.A.__init__")}


def test_nested_functions_keep_their_own_calls(tmp_path: Path) -> None:
    source = "def x(): ...\ndef outer():\n    def inner():\n        x()\n    inner()\n"
    assert _calls(_build(tmp_path, {"m.py": source})) == {
        ("m.outer", "m.outer.inner"),
        ("m.outer.inner", "m.x"),
    }


def test_parameter_shadows_a_project_function(tmp_path: Path) -> None:
    source = "def work(): ...\ndef f(work):\n    work()\n"
    assert _calls(_build(tmp_path, {"m.py": source})) == set()


def test_unknown_receiver_uses_unique_name_with_lower_weight(tmp_path: Path) -> None:
    graph = _build(
        tmp_path,
        {
            "m.py": "class A:\n    def unusual_name(self): ...\n",
            "u.py": "def f(x):\n    x.unusual_name()\n",
        },
    )
    edge = next(e for e in graph.edges if e.type == EdgeType.CALLS)
    assert _calls(graph) == {("u.f", "m.A.unusual_name")}
    assert edge.weight < 1
    assert edge.metadata["resolution"] == "name"


def test_ambiguous_call_makes_no_edge_but_is_not_reported_as_dead_code(tmp_path: Path) -> None:
    from codeatlas.analyzers.code_quality import CodeQualityAnalyzer

    source = "".join(
        f"class {c}:\n    def alpha_step(self): ...\n    def beta_step(self): ...\n" for c in "AB"
    )
    graph = _build(
        tmp_path, {"m.py": source, "u.py": "def f(x):\n    x.alpha_step()\n    x.beta_step()\n"}
    )
    assert _calls(graph) == set()
    data = {
        "nodes": [n.model_dump(mode="json") for n in graph.nodes.values()],
        "edges": [],
    }
    titles = [i.rule_id for i in CodeQualityAnalyzer(data).run()]
    assert "A002" not in titles
