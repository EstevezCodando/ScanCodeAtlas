"""
PositionsExporter — calcula posições hierárquicas radiais para todos os nós.

Salva em .codeatlas/positions.json como {"node_id": {"x": float, "y": float}}.

Algoritmo (O(n), determinístico, sem dependências externas):
  - Nível 0: PROJECT no centro (0, 0)
  - Nível 1: FILE radialmente ao redor do projeto (r=680)
  - Nível 2: CLASS / MODULE radialmente perto de seus arquivos (r=200)
  - Nível 3: FUNCTION / METHOD radialmente perto de suas classes (r=85)
  - Nível 4: ENDPOINT / VARIABLE radialmente perto de suas funções (r=42)
  - Órfãos: anel externo (r=1100)

O resultado é consumido pelo frontend com cy.layout({name:'preset'}) — zero
computação no browser, render instantâneo.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from codeatlas.core.models import Graph


class PositionsExporter:
    """
    Gera positions.json com coordenadas x,y para cada nó do grafo.

    Uso:
        PositionsExporter().export(graph, atlas_dir)
    """

    # ── Raios por nível ────────────────────────────────────────────────────────
    R_FILE = 680  # arquivos em torno do projeto
    R_CLASS = 200  # classes em torno de seus arquivos
    R_FUNC = 85  # funções/métodos em torno de suas classes
    R_LEAF = 42  # endpoints/variáveis em torno de suas funções
    R_ORPHAN = 1100  # nós sem parent posicionado

    def export(self, graph: Graph, output_dir: Path) -> Path:
        """Gera positions.json em output_dir e retorna o caminho."""
        # ── Constrói mapa parent_of (child_id → parent_id) usando DEFINES + CONTAINS
        parent_of: dict[str, str] = {}
        for edge in graph.edges:
            if edge.type.value in ("defines", "contains"):
                parent_of[edge.target_id] = edge.source_id

        positions: dict[str, tuple[float, float]] = {}

        # ── Nível 0: PROJECT ──────────────────────────────────────────────────
        for node in graph.nodes.values():
            if node.type.value == "project":
                positions[node.id] = (0.0, 0.0)
                break  # só um por projeto

        # ── Nível 1: FILE ─────────────────────────────────────────────────────
        file_nodes = [n for n in graph.nodes.values() if n.type.value == "file"]
        _place_ring(file_nodes, positions, cx=0.0, cy=0.0, radius=self.R_FILE)

        # ── Nível 2: CLASS / MODULE ───────────────────────────────────────────
        level2 = [
            n for n in graph.nodes.values() if n.type.value in ("class", "module", "contract")
        ]
        _place_near_parents(level2, positions, parent_of, radius=self.R_CLASS)

        # ── Nível 3: FUNCTION / METHOD ────────────────────────────────────────
        level3 = [n for n in graph.nodes.values() if n.type.value in ("function", "method", "test")]
        _place_near_parents(level3, positions, parent_of, radius=self.R_FUNC)

        # ── Nível 4: ENDPOINT / VARIABLE / IMPORT ────────────────────────────
        level4 = [
            n for n in graph.nodes.values() if n.type.value in ("endpoint", "variable", "import")
        ]
        _place_near_parents(level4, positions, parent_of, radius=self.R_LEAF)

        # ── Órfãos (tudo que ainda não tem posição) ───────────────────────────
        orphans = [n for n in graph.nodes.values() if n.id not in positions]
        _place_ring(orphans, positions, cx=0.0, cy=0.0, radius=self.R_ORPHAN, offset=37.0)

        # ── Serializa ─────────────────────────────────────────────────────────
        result: dict[str, dict[str, float]] = {
            nid: {"x": round(x, 1), "y": round(y, 1)} for nid, (x, y) in positions.items()
        }

        out = output_dir / "positions.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
        return out


# ---------------------------------------------------------------------------
# Funções auxiliares de layout
# ---------------------------------------------------------------------------


def _place_ring(
    nodes: list,
    positions: dict[str, tuple[float, float]],
    cx: float,
    cy: float,
    radius: float,
    offset: float = 0.0,
) -> None:
    """Distribui nós uniformemente em um anel ao redor de (cx, cy)."""
    n = len(nodes)
    if not n:
        return
    for i, node in enumerate(nodes):
        if node.id in positions:
            continue
        angle = math.radians(offset + 360.0 * i / n)
        positions[node.id] = (
            cx + radius * math.cos(angle),
            cy + radius * math.sin(angle),
        )


def _place_near_parents(
    nodes: list,
    positions: dict[str, tuple[float, float]],
    parent_of: dict[str, str],
    radius: float,
) -> None:
    """
    Coloca cada nó perto de seu pai usando layout radial local.

    - Agrupa filhos por pai.
    - Cada grupo é espalhado num arco centrado na direção pai→origem.
    - Nós sem pai posicionado ficam num anel de emergência.
    """
    # Agrupa por pai
    by_parent: dict[str, list] = {}
    no_parent: list = []

    for node in nodes:
        if node.id in positions:
            continue
        pid = parent_of.get(node.id)
        if pid and pid in positions:
            by_parent.setdefault(pid, []).append(node)
        else:
            no_parent.append(node)

    for pid, kids in by_parent.items():
        px, py = positions[pid]
        n = len(kids)

        # Ângulo base: direção apontando para fora da origem
        base = math.atan2(py, px) if (px != 0 or py != 0) else 0.0

        if n == 1:
            positions[kids[0].id] = (
                px + radius * math.cos(base),
                py + radius * math.sin(base),
            )
        else:
            # Escala o raio para grupos grandes para evitar sobreposição
            r = radius * max(1.0, math.sqrt(n / 6.0))
            # Espalhamento: até 300° para grupos grandes, menor para grupos pequenos
            spread = min(math.pi * 5 / 3, math.pi * 2 * n / 8)
            for i, child in enumerate(kids):
                angle = base - spread / 2 + spread * i / max(n - 1, 1)
                positions[child.id] = (
                    px + r * math.cos(angle),
                    py + r * math.sin(angle),
                )

    # Nós sem pai → anel de emergência
    if no_parent:
        r_emerg = 1200.0
        _place_ring(no_parent, positions, cx=0.0, cy=0.0, radius=r_emerg, offset=13.0)
