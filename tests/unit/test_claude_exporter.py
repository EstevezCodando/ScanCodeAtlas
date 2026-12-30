"""
Testes do ClaudeContextExporter — geração de .mcp.json + CLAUDE.md para o Claude Code.
"""

from __future__ import annotations

import json

from codeatlas.exporters.claude_exporter import ClaudeContextExporter


def _setup_atlas(tmp_path):
    """Cria um projeto-alvo com .codeatlas mínimo e retorna (project, atlas_dir)."""
    project = tmp_path / "proj"
    atlas = project / ".codeatlas"
    atlas.mkdir(parents=True)

    graph = {
        "nodes": [
            {
                "id": "function:src/a.py::central",
                "type": "function",
                "label": "central",
                "file_path": "src/a.py",
                "line_start": 1,
                "line_end": 200,
                "signature": "def central(a, b, c, d, e, f, g)",
            },
            {
                "id": "function:src/b.py::leaf",
                "type": "function",
                "label": "leaf",
                "file_path": "src/b.py",
                "line_start": 1,
                "line_end": 5,
                "signature": "def leaf() -> None",
            },
        ],
        "edges": [
            {
                "type": "calls",
                "source": "function:src/b.py::leaf",
                "target": "function:src/a.py::central",
            },
        ],
    }
    (atlas / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
    (atlas / "token_index.json").write_text(
        json.dumps({"reduction_pct": 70.0, "node_count": 2}), encoding="utf-8"
    )
    (atlas / "readiness.json").write_text(
        json.dumps(
            {
                "ai_readiness": 80,
                "tech_debt": 25,
                "factors": {
                    "typed": 0.5,
                    "documented": 1.0,
                    "sized": 1.0,
                    "coupling": 1.0,
                    "tested": 0.0,
                },
            }
        ),
        encoding="utf-8",
    )
    (atlas / "clusters.json").write_text(
        json.dumps(
            {
                "total": 1,
                "clusters": [
                    {
                        "id": "cluster:0",
                        "label": "core (2 nós)",
                        "count": 2,
                        "dominant_type": "function",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (atlas / "context.json").write_text(
        json.dumps(
            {
                "project": "proj",
                "stats": {"total_nodes": 2, "total_edges": 1, "nodes_by_type": {"function": 2}},
                "endpoints": [],
            }
        ),
        encoding="utf-8",
    )
    return project, atlas


# ── .mcp.json ──────────────────────────────────────────────────────────────


def test_creates_mcp_json(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    ClaudeContextExporter(atlas, project).export()

    mcp = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    assert "codeatlas" in mcp["mcpServers"]
    entry = mcp["mcpServers"]["codeatlas"]
    assert entry["command"] == "codeatlas"
    assert entry["args"][:2] == ["mcp", "serve"]
    assert str(project) in entry["args"][2]


def test_merges_existing_mcp_json_preserving_other_servers(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    (project / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"outro": {"command": "x", "args": []}}}),
        encoding="utf-8",
    )
    result = ClaudeContextExporter(atlas, project).export()

    mcp = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    assert "outro" in mcp["mcpServers"]  # preservado
    assert "codeatlas" in mcp["mcpServers"]  # adicionado
    assert result["mcp_action"] == "merged"


# ── CLAUDE.md digest ────────────────────────────────────────────────────────


def test_digest_has_all_four_sections(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    ClaudeContextExporter(atlas, project).export()

    digest = (atlas / "CLAUDE.md").read_text(encoding="utf-8")
    assert "## Arquitetura" in digest
    assert "## Indicadores e hotspots" in digest
    assert "## Workflow de refatoração" in digest
    assert "Mantendo o atlas atualizado" in digest
    # indicadores presentes
    assert "70.0%" in digest or "70%" in digest
    assert "80/100" in digest
    assert "25/100" in digest


def test_digest_lists_hotspots_central_first(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    ClaudeContextExporter(atlas, project).export()

    digest = (atlas / "CLAUDE.md").read_text(encoding="utf-8")
    # A função 'central' (longa + muitos params + grau alto) deve aparecer como hotspot.
    assert "src/a.py" in digest


# ── CLAUDE.md raiz (ponteiro) ───────────────────────────────────────────────


def test_creates_root_pointer_when_absent(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    result = ClaudeContextExporter(atlas, project).export()

    root = (project / "CLAUDE.md").read_text(encoding="utf-8")
    assert "@.codeatlas/CLAUDE.md" in root
    assert result["root_action"] == "created"


def test_preserves_existing_root_claude_md(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    original = "# Meu CLAUDE.md\n\nRegras importantes do usuario.\n"
    (project / "CLAUDE.md").write_text(original, encoding="utf-8")

    result = ClaudeContextExporter(atlas, project).export()

    root = (project / "CLAUDE.md").read_text(encoding="utf-8")
    assert root == original  # intocado
    assert result["root_action"] == "exists-manual"


def test_existing_root_with_import_marker_is_linked(tmp_path):
    project, atlas = _setup_atlas(tmp_path)
    (project / "CLAUDE.md").write_text("# Projeto\n\n@.codeatlas/CLAUDE.md\n", encoding="utf-8")
    result = ClaudeContextExporter(atlas, project).export()
    assert result["root_action"] == "exists-linked"
