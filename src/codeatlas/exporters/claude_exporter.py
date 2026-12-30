"""
ClaudeContextExporter — empacota o conhecimento do Code Atlas para o Claude Code.

O objetivo é "facilitar a vida" de um agente (Claude Code) que vai refatorar/corrigir
o projeto, SEM despejar JSONs crus no contexto (o que destruiria a economia de tokens
que é o propósito do Code Atlas). Em vez disso gera dois pontos de entrada nativos do
Claude Code:

  1. ``.mcp.json`` (raiz do projeto) — registra o servidor MCP do Code Atlas, dando ao
     agente acesso *vivo* e enxuto às ferramentas (context-pack, impacto, issues,
     readiness). Mescla com um ``.mcp.json`` existente em vez de sobrescrever.

  2. ``.codeatlas/CLAUDE.md`` — um *digest* compacto (não os JSONs) lido automaticamente
     pelo Claude Code, com quatro seções:
       - Resumo de arquitetura (clusters + tipos + endpoints)
       - Indicadores + hotspots (3 scores + issues críticas em nós centrais)
       - Workflow de refatoração (quais ferramentas MCP chamar e em que ordem)
       - Instruções de re-scan (manter o atlas atualizado)

  3. ``CLAUDE.md`` na raiz — criado como ponteiro (``@.codeatlas/CLAUDE.md``) apenas se
     ainda não existir; se existir, é preservado e o usuário é instruído a importar.

Uso:
    exporter = ClaudeContextExporter(atlas_dir, project_path)
    result = exporter.export()
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_IMPORT_MARKER = "@.codeatlas/CLAUDE.md"


class ClaudeContextExporter:
    """Gera ``.mcp.json`` + ``CLAUDE.md`` para integrar o Code Atlas ao Claude Code."""

    def __init__(self, atlas_dir: Path, project_path: Path) -> None:
        """Recebe o diretório ``.codeatlas`` e a raiz do projeto-alvo."""
        self.atlas_dir = Path(atlas_dir)
        self.project_path = Path(project_path)

    # ── API pública ──────────────────────────────────────────────────────────

    def export(self) -> dict[str, Any]:
        """Gera todos os artefatos e retorna um resumo dos caminhos escritos."""
        digest_path = self._write_digest()
        root_path, root_action = self._write_root_pointer()
        mcp_path, mcp_action = self._write_mcp_json()  # por último: recusa um arquivo inválido
        return {
            "mcp_json": str(mcp_path),
            "mcp_action": mcp_action,
            "digest": str(digest_path),
            "root_claude_md": str(root_path),
            "root_action": root_action,
        }

    # ── .mcp.json ────────────────────────────────────────────────────────────

    def _write_mcp_json(self) -> tuple[Path, str]:
        """Escreve/mescla ``.mcp.json`` registrando o servidor MCP do Code Atlas."""
        mcp_file = self.project_path / ".mcp.json"
        server_entry = {
            "command": "codeatlas",
            "args": ["mcp", "serve", str(self.project_path)],
        }

        data: dict[str, Any] = {}
        action = "created"
        if mcp_file.exists():
            try:
                data = json.loads(mcp_file.read_text(encoding="utf-8"))
                action = "merged"
            except (json.JSONDecodeError, OSError) as exc:
                raise ValueError("Invalid .mcp.json; existing file was preserved") from exc
            if not isinstance(data, dict):
                raise ValueError(".mcp.json must be an object; existing file was preserved")

        servers = data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError("mcpServers must be an object; existing file was preserved")
        servers["codeatlas"] = server_entry

        mcp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return mcp_file, action

    # ── CLAUDE.md (raiz, ponteiro) ───────────────────────────────────────────

    def _write_root_pointer(self) -> tuple[Path, str]:
        """Cria um ``CLAUDE.md`` ponteiro na raiz se não houver; preserva se existir."""
        root_file = self.project_path / "CLAUDE.md"
        if root_file.exists():
            existing = root_file.read_text(encoding="utf-8", errors="ignore")
            if _IMPORT_MARKER in existing:
                return root_file, "exists-linked"
            return root_file, "exists-manual"  # preservado; usuário deve importar

        root_file.write_text(
            "# CLAUDE.md\n\n"
            "Este projeto é indexado pelo **Code Atlas** (mapa estrutural para IA).\n"
            "O contexto gerado fica na linha abaixo (importada automaticamente):\n\n"
            f"{_IMPORT_MARKER}\n",
            encoding="utf-8",
        )
        return root_file, "created"

    # ── .codeatlas/CLAUDE.md (digest) ────────────────────────────────────────

    def _write_digest(self) -> Path:
        """Monta e escreve o digest em ``.codeatlas/CLAUDE.md``."""
        graph = self._load_graph()
        sections = [
            self._header(),
            self._section_architecture(graph),
            self._section_indicators_hotspots(graph),
            self._section_workflow(),
            self._section_rescan(),
        ]
        digest = self.atlas_dir / "CLAUDE.md"
        digest.write_text("\n\n".join(s for s in sections if s) + "\n", encoding="utf-8")
        return digest

    # ── Carregamento de dados ────────────────────────────────────────────────

    def _load_json(self, name: str) -> Any:
        path = self.atlas_dir / name
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def _load_graph(self) -> dict[str, Any]:
        raw = self._load_json("graph.json")
        if isinstance(raw, dict) and isinstance(raw.get("nodes"), list):
            return raw
        return {"nodes": [], "edges": []}

    # ── Seções ───────────────────────────────────────────────────────────────

    def _header(self) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return (
            f"# Code Atlas — Contexto para IA: {self.project_path.name}\n\n"
            f"> Digest gerado pelo Code Atlas em {ts}. Não edite à mão — é regenerado a "
            f"cada `codeatlas scan`. Consulte os dados detalhados via servidor MCP "
            f"(`codeatlas`), **não** lendo os JSONs crus de `.codeatlas/` (custosos em tokens)."
        )

    def _section_architecture(self, graph: dict) -> str:
        ctx = self._load_json("context.json") or {}
        clusters = (self._load_json("clusters.json") or {}).get("clusters", [])
        stats = ctx.get("stats", {})
        nbt = stats.get("nodes_by_type", {})
        endpoints = ctx.get("endpoints", []) or []

        lines = ["## Arquitetura"]
        lines.append(
            f"- **Nós:** {stats.get('total_nodes', len(graph.get('nodes', [])))} · "
            f"**Arestas:** {stats.get('total_edges', len(graph.get('edges', [])))}"
        )
        if nbt:
            top_types = sorted(nbt.items(), key=lambda kv: -kv[1])[:6]
            lines.append("- **Tipos dominantes:** " + ", ".join(f"{t} ({c})" for t, c in top_types))
        if clusters:
            lines.append("- **Clusters (comunidades funcionais):**")
            for c in sorted(clusters, key=lambda x: -x.get("count", 0))[:8]:
                lines.append(
                    f"    - {c.get('label', c.get('id'))} — "
                    f"predominância: {c.get('dominant_type', '?')}"
                )
        if endpoints:
            lines.append(f"- **Endpoints REST mapeados:** {len(endpoints)}")
            for ep in endpoints[:6]:
                lines.append(f"    - `{ep.get('label', '')}`")
            if len(endpoints) > 6:
                lines.append(f"    - … (+{len(endpoints) - 6} mais — use `atlas_list_nodes`)")
        return "\n".join(lines)

    def _section_indicators_hotspots(self, graph: dict) -> str:
        token = self._load_json("token_index.json") or {}
        readiness = self._load_json("readiness.json") or {}
        factors = readiness.get("factors", {})

        lines = ["## Indicadores e hotspots"]
        lines.append(f"- **Redução de tokens (mapa vs. fonte):** {token.get('reduction_pct', 0)}%")
        lines.append(
            f"- **AI Readiness:** {readiness.get('ai_readiness', 0)}/100"
            + (f"  ({self._fmt_factors(factors)})" if factors else "")
        )
        lines.append(f"- **Tech-Debt contextual:** {readiness.get('tech_debt', 0)}/100")

        hotspots = self._hotspots(graph)
        if hotspots:
            lines.append("")
            lines.append(
                "**Hotspots prioritários** (issue × centralidade — comece a refatoração por aqui):"
            )
            lines.append("")
            lines.append("| Severidade | Regra | Local | Problema |")
            lines.append("|---|---|---|---|")
            for h in hotspots:
                loc = f"{h['file']}:{h['line']}" if h["line"] else h["file"]
                lines.append(f"| {h['severity']} | {h['rule']} | `{loc}` | {h['title']} |")
        return "\n".join(lines)

    @staticmethod
    def _fmt_factors(factors: dict) -> str:
        order = ["typed", "documented", "sized", "coupling", "tested"]
        labels = {
            "typed": "tipagem",
            "documented": "docs",
            "sized": "tamanho",
            "coupling": "acoplamento",
            "tested": "testes",
        }
        parts = [f"{labels[k]} {int(round(100 * factors[k]))}%" for k in order if k in factors]
        return ", ".join(parts)

    def _hotspots(self, graph: dict, limit: int = 10) -> list[dict]:
        """Issues ranqueadas por severidade × centralidade do nó (grau no grafo)."""
        if not graph.get("nodes"):
            return []

        from codeatlas.analyzers.code_quality import CodeQualityAnalyzer
        from codeatlas.analyzers.hotspots import rank_issues
        from codeatlas.pipeline.contracts import load_issues

        try:
            if (self.atlas_dir / "issues.json").exists():
                issues = load_issues(self.atlas_dir)
            else:  # exportador usado fora do pipeline
                issues = CodeQualityAnalyzer(graph).run()
        except Exception:
            return []
        return [
            {
                "severity": issue.severity.value,
                "rule": issue.rule_id,
                "file": (issue.file_path or "").replace("\\", "/"),
                "line": issue.line_start or 0,
                "title": issue.title,
            }
            for issue in rank_issues(issues, graph)[:limit]
        ]

    def _section_workflow(self) -> str:
        return (
            "## Workflow de refatoração (use as ferramentas MCP `codeatlas`)\n\n"
            "Não leia `graph.json`/`*.cytoscape.json` — consulte sob demanda:\n\n"
            "1. **Orientar-se:** `atlas_status` — visão geral do projeto.\n"
            '2. **Triar:** `atlas_quality_issues(severity="critical")` — comece pelos hotspots acima.\n'
            '3. **Localizar:** `atlas_search("<descrição do comportamento>")` ou '
            '`atlas_get_file("<arquivo>")` para achar o nó-alvo (ID `tipo:arquivo::nome`).\n'
            '4. **Contexto mínimo:** `atlas_context_pack(node_id, task="modify", budget=1200)` — '
            "traz só callers/callees/impactos/riscos/testes que cabem no orçamento de tokens.\n"
            "5. **Medir o risco ANTES de mexer:** `atlas_impact_analysis(node_id)` — "
            "raio de explosão (callers diretos/indiretos, arquivos dependentes, testes que cobrem).\n"
            '6. **Mudar em ciclo de TDD:** `codeatlas tdd start "<comportamento>" --target <id>` e siga '
            "o `Proximo` de cada resposta: o teste precisa falhar antes e passar depois.\n"
            "7. **Validar ganho:** re-scan e compare `atlas_readiness` (AI Readiness deve subir, "
            "Tech-Debt cair).\n"
            '8. **Registrar decisão:** `atlas_memory_store(type="decision", content=..., '
            "about=[<id>])` — volta sozinha no `atlas_context_pack` desse código. Nota marcada como "
            "antiga: confira e use `atlas_memory_update`."
        )

    def _section_rescan(self) -> str:
        return (
            "## Mantendo o atlas atualizado\n\n"
            "Os dados acima refletem o último scan. Após mudanças relevantes, regenere:\n\n"
            "```bash\n"
            f'codeatlas scan "{self.project_path}"\n'
            "```\n\n"
            "Isso reconstrói o grafo e regenera `token_index.json`, `readiness.json` e este "
            "digest. Para visualização interativa: "
            f'`codeatlas serve "{self.project_path}" --port 3009`.'
        )
