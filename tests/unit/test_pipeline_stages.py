"""Contratos entre as etapas da análise e o comando ``codeatlas run``."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeatlas.cli.main import app
from codeatlas.pipeline import SOURCES, STAGES, Context, run
from codeatlas.pipeline.contracts import ContractError, load_graph, load_issues, save_issues

runner = CliRunner()
FILES = {
    "service.py": (
        "class Repo:\n    def save(self, name): ...\n"
        "def normalize(value: str) -> str:\n    return value.strip()\n"
        "def login(user: str, repo: Repo):\n    repo.save(normalize(user))\n"
    ),
    "test_service.py": "from service import normalize\ndef test_n():\n    normalize('a')\n",
    "CLAUDE.md": "# Projeto\n",
    "OrderController.java": (
        "package a;\n@RestController\npublic class OrderController {\n"
        "    @Autowired\n    private OrderService orderService;\n"
        '    @GetMapping("/orders")\n'
        "    public String list() { return orderService.find(); }\n}\n"
    ),
    "OrderService.java": (
        "package a;\n@Service\npublic class OrderService {\n"
        '    public String find() { return "x"; }\n}\n'
    ),
}
NAMES = list(STAGES)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    for name, source in FILES.items():
        (root / name).write_text(source, encoding="utf-8")
    return root


def _run(root: Path, *stages: str, **options: object) -> dict[str, str]:
    results = run(Context(root / ".codeatlas"), stages or NAMES, **options)
    assert not [r.error for r in results if r.error]
    return {r.stage: r.status for r in results}


# ── Contratos declarados ─────────────────────────────────────────────────────


def test_every_input_is_produced_by_a_stage_that_runs_before() -> None:
    before: dict[str, set[str]] = {}  # etapa → tudo o que já existe quando ela roda
    for name, stage in STAGES.items():
        assert set(stage.requires) <= set(before), f"{name} depende de etapa posterior"
        ready = {SOURCES}.union(*(before[r] for r in stage.requires))
        assert set(stage.inputs) <= ready, name
        before[name] = ready | set(stage.outputs)


def test_each_file_has_a_single_owner() -> None:
    outputs = [o for s in STAGES.values() for o in s.outputs]
    assert len(outputs) == len(set(outputs))


# ── Contratos cumpridos ──────────────────────────────────────────────────────


def _content(path: Path) -> object:
    """Conteúdo comparável: sem data, hora e pasta do projeto."""
    if path.suffix == ".db":
        return path.exists()
    root = str(path.parents[1])
    text = path.read_text(encoding="utf-8")
    text = text.replace(root, "<raiz>").replace(json.dumps(root)[1:-1], "<raiz>")
    return re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d[:.\d]*", "<data>", text)


@pytest.mark.parametrize("name", NAMES)
def test_stage_works_from_its_declared_inputs_alone(project: Path, tmp_path: Path, name: str):
    """Só com as entradas declaradas, a etapa gera as mesmas saídas, e só as declaradas."""
    _run(project)
    stage = STAGES[name]
    alone = tmp_path / "alone" / "proj"
    shutil.copytree(project, alone, ignore=shutil.ignore_patterns(".codeatlas"))
    atlas = alone / ".codeatlas"
    atlas.mkdir()
    for item in stage.inputs:
        if item != SOURCES:
            shutil.copy(project / ".codeatlas" / item, atlas / item)

    pid = json.loads((project / ".codeatlas/graph.json").read_text(encoding="utf-8"))["project_id"]
    stage.action(Context(atlas, project_id=pid))
    created = {p.name for p in atlas.iterdir() if p.is_file()} - set(stage.inputs)
    assert created - {"cache.json"} == set(stage.outputs)
    for item in stage.outputs:
        assert _content(atlas / item) == _content(project / ".codeatlas" / item), item


def test_graph_file_keeps_what_the_documentation_needs(project: Path) -> None:
    _run(project, "structure")
    graph = load_graph(project / ".codeatlas")
    assert any(e.metadata.get("resolution") for e in graph.edges)


def test_issues_survive_the_round_trip(project: Path) -> None:
    _run(project, "quality")
    atlas = project / ".codeatlas"
    issues = load_issues(atlas)
    assert issues
    before = (atlas / "issues.json").read_text(encoding="utf-8")
    save_issues(atlas, issues)
    assert (atlas / "issues.json").read_text(encoding="utf-8") == before
    data = json.loads(before)
    assert data["total"] == len(issues) == sum(data["by_severity"].values())


@pytest.mark.parametrize("text", [None, "{quebrado", "[]", '{"nodes": 3}'])
def test_invalid_input_names_the_file_and_the_stage_to_run(tmp_path: Path, text: str | None):
    if text is not None:
        (tmp_path / "graph.json").write_text(text, encoding="utf-8")
    with pytest.raises(ContractError, match=r"graph\.json.*codeatlas run structure"):
        load_graph(tmp_path)


# ── Execução ─────────────────────────────────────────────────────────────────


def test_runs_only_the_stage_and_what_it_needs(project: Path) -> None:
    assert _run(project, "quality") == {"structure": "done", "quality": "done"}
    names = {p.name for p in (project / ".codeatlas").iterdir()}
    assert "issues.json" in names
    assert "clusters.json" not in names


def test_second_run_reuses_everything(project: Path) -> None:
    _run(project)
    assert set(_run(project).values()) == {"cached"}


def test_body_edit_does_not_redo_what_depends_only_on_the_graph(project: Path) -> None:
    _run(project)
    source = FILES["service.py"].replace("strip()", "lower()")
    (project / "service.py").write_text(source, encoding="utf-8")
    status = _run(project)
    assert status["structure"] == "done"
    assert status["metrics"] == "done"  # lê o fonte
    assert {status[s] for s in ("database", "layout", "clusters", "docs", "quality")} == {"cached"}


def test_changed_or_missing_output_is_redone(project: Path) -> None:
    _run(project)
    (project / ".codeatlas/clusters.json").write_text("{}", encoding="utf-8")
    (project / ".codeatlas/atlas.db").unlink()
    status = _run(project)
    assert status["clusters"] == status["database"] == "done"
    assert status["layout"] == "cached"


def test_force_redoes_only_what_was_asked(project: Path) -> None:
    _run(project)
    status = _run(project, "quality", force=True)
    assert status == {"structure": "cached", "quality": "done"}


def test_snapshot_uses_the_graph_as_it_is(project: Path) -> None:
    _run(project, "structure")
    before = (project / ".codeatlas/graph.json").read_bytes()
    (project / "new.py").write_text("def brand_new(): ...\n", encoding="utf-8")
    assert _run(project, "quality", snapshot=True) == {"structure": "kept", "quality": "done"}
    assert (project / ".codeatlas/graph.json").read_bytes() == before


def test_failure_stops_only_what_depends_on_it(project: Path, monkeypatch) -> None:
    from codeatlas.analyzers.code_quality import CodeQualityAnalyzer

    def broken(self: object) -> list:
        raise RuntimeError("regra quebrada")

    monkeypatch.setattr(CodeQualityAnalyzer, "run", broken)
    results = {r.stage: r for r in run(Context(project / ".codeatlas"), NAMES)}
    assert results["quality"].status == "failed"
    assert "regra quebrada" in results["quality"].error
    assert results["metrics"].status == results["report"].status == "skipped"
    assert results["clusters"].status == results["docs"].status == "done"


def test_unknown_stage_is_refused_before_running(project: Path) -> None:
    with pytest.raises(ValueError, match="structure"):
        run(Context(project / ".codeatlas"), ["estrutura"])
    assert not (project / ".codeatlas").exists()


def test_project_without_enough_nodes_still_fulfils_the_contract(tmp_path: Path) -> None:
    _run(tmp_path)
    clusters = json.loads((tmp_path / ".codeatlas/clusters.json").read_text(encoding="utf-8"))
    assert clusters == {"clusters": [], "total": 0}


# ── CLI ──────────────────────────────────────────────────────────────────────


def _cli(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, [str(a) for a in args])
    assert result.exit_code == code, result.output
    return result.output


def test_cli_lists_the_contracts() -> None:
    listed = json.loads(_cli("run", "--json"))
    assert [s["stage"] for s in listed] == NAMES
    assert listed[0]["inputs"] == [SOURCES]
    text = _cli("run")
    assert all(name in text for name in NAMES)


def test_cli_runs_a_stage_and_reports_in_json(project: Path) -> None:
    results = json.loads(_cli("run", "quality", "--path", project, "--json"))
    assert [(r["stage"], r["status"]) for r in results] == [
        ("structure", "done"),
        ("quality", "done"),
    ]
    assert Path(results[1]["outputs"][0]).name == "issues.json"
    assert Path(results[1]["outputs"][0]).exists()
    assert "em dia" in _cli("run", "quality", "--path", project)


def test_cli_exit_codes(project: Path, tmp_path: Path) -> None:
    assert "structure" in _cli("run", "nada", "--path", project, code=2)
    _cli("run", "quality", "--path", tmp_path / "nao-existe", code=1)
    _cli("run", "quality", "--path", project, "--snapshot", code=1)


def test_scan_keeps_working_when_the_metrics_fail(project: Path, monkeypatch) -> None:
    from codeatlas.analyzers.readiness import ReadinessAnalyzer

    def broken(self: object) -> None:
        raise RuntimeError("sem metricas")

    monkeypatch.setattr(ReadinessAnalyzer, "run", broken)
    assert "sem metricas" in _cli("scan", project)
    assert (project / ".codeatlas/clusters.json").exists()


def test_scan_keeps_the_name_and_description_given_at_init(project: Path) -> None:
    _cli("init", project, "--name", "Meu Nome", "--desc", "Minha descricao")
    _cli("scan", project)
    graph = load_graph(project / ".codeatlas")
    assert (graph.name, graph.description) == ("Meu Nome", "Minha descricao")


def test_deleted_root_files_are_created_again(project: Path) -> None:
    _run(project, "context")
    (project / ".mcp.json").unlink()
    assert _run(project, "context")["context"] == "done"
    assert (project / ".mcp.json").exists()
    assert _run(project, "context")["context"] == "cached"


@pytest.mark.parametrize("end", ["source", "target"])
def test_edge_without_an_end_breaks_the_contract(project: Path, end: str) -> None:
    _run(project, "structure")
    path = project / ".codeatlas/graph.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["edges"][0][end]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ContractError):
        load_graph(path.parent)
    assert len(load_graph(path.parent, strict=False).edges) == len(data["edges"]) - 1
