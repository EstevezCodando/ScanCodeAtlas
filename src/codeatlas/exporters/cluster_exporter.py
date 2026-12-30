"""
ClusterExporter — detecta comunidades no grafo e exporta clusters.json.

Usa NetworkX Louvain (determinístico com seed) sobre os nós estruturais
(sem variable/import/project). O centróide de cada cluster é a média das
posições pré-computadas dos nós membros.

Salva em .codeatlas/clusters.json:
{
  "clusters": [
    {
      "id": "cluster:0",
      "label": "auth (28 nós)",
      "x": 340.5, "y": -120.3,
      "size": 18,
      "color": "#7c6af7",
      "count": 28,
      "dominant_type": "function",
      "nodes": ["function:auth/login.py::authenticate", ...]
    }
  ],
  "total": 15
}

Consumido pelo frontend Sigma.js para o nível "clusters" (zoom muito
afastado): em vez de 800+ nós, renderiza 10–20 supernós.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

import networkx as nx

from codeatlas.core.models import Graph


class ClusterExporter:
    """
    Detecta comunidades (Louvain) e exporta clusters.json.

    Uso:
        ClusterExporter().export(graph, atlas_dir)
    """

    # Paleta de cores para os clusters (ciclada)
    PALETTE = [
        "#7c6af7",
        "#56cfb2",
        "#E74C3C",
        "#3498DB",
        "#E67E22",
        "#9B59B6",
        "#1ABC9C",
        "#F39C12",
        "#2ECC71",
        "#E91E63",
        "#00BCD4",
        "#FF5722",
        "#607D8B",
        "#795548",
        "#009688",
        "#5C6BC0",
        "#26A69A",
        "#D4E157",
        "#7E57C2",
        "#26C6DA",
    ]

    # Tipos excluídos da detecção de comunidades (muito genéricos)
    _SKIP = {"variable", "import", "project"}

    def export(self, graph: Graph, output_dir: Path) -> Path | None:
        """
        Detecta comunidades e salva clusters.json em output_dir.

        Retorna o caminho do arquivo ou None se não houver positions.json.
        """
        positions_file = output_dir / "positions.json"
        if not positions_file.exists():
            return None
        positions: dict[str, dict] = json.loads(positions_file.read_text(encoding="utf-8"))

        G = self._build_nx_graph(graph)
        clusters = []
        if G.number_of_nodes() >= 3:  # menos que isso não forma comunidades
            clusters = self._build_cluster_list(self._detect_communities(G), G, positions)

        result = {"clusters": clusters, "total": len(clusters)}
        out = output_dir / "clusters.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
        return out

    def _build_nx_graph(self, graph: Graph) -> nx.Graph:
        """Monta grafo NetworkX não-direcionado com nós estruturais (sem variable/import/project)."""
        G: nx.Graph = nx.Graph()
        for node in graph.nodes.values():
            if node.type.value not in self._SKIP:
                G.add_node(
                    node.id, type=node.type.value, label=node.label, file_path=node.file_path or ""
                )
        for edge in graph.edges:
            if edge.type.value in (
                "calls",
                "defines",
                "contains",
                "depends_on",
                "imports",
                "extends",
                "implements",
            ):
                src, tgt = edge.source_id, edge.target_id
                if G.has_node(src) and G.has_node(tgt) and src != tgt:
                    G.add_edge(src, tgt)
        return G

    def _detect_communities(self, G: nx.Graph) -> list:
        """Executa Louvain (seed=42) e agrupa comunidades pequenas em 'Outros'."""
        # resolution < 1 → menos clusters / maiores (melhor para LOD)
        communities_raw = nx.community.louvain_communities(G, seed=42, resolution=0.5)
        communities_sorted = sorted(communities_raw, key=len, reverse=True)

        total_nodes = G.number_of_nodes()
        min_size = max(3, total_nodes // 40)  # no mínimo 2.5% do total
        main_communities = [c for c in communities_sorted if len(c) >= min_size]
        small_communities = [c for c in communities_sorted if len(c) < min_size]

        if small_communities:
            merged: set = set()
            for c in small_communities:
                merged.update(c)
            if merged:
                main_communities.append(merged)
        return main_communities

    def _build_cluster_list(
        self,
        communities: list,
        G: nx.Graph,
        positions: dict,
    ) -> list:
        """Converte comunidades detectadas em lista de dicts prontos para clusters.json."""
        clusters = []
        for i, community_set in enumerate(communities):
            nodes_list = list(community_set)
            if len(nodes_list) < 2:
                continue  # ignora singletons

            xs = [positions[nid]["x"] for nid in nodes_list if nid in positions]
            ys = [positions[nid]["y"] for nid in nodes_list if nid in positions]
            if not xs:
                continue  # nenhum nó posicionado nesta comunidade

            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)

            types = Counter(G.nodes[nid].get("type", "unknown") for nid in nodes_list)
            dominant = types.most_common(1)[0][0]

            files = [G.nodes[nid].get("file_path", "") for nid in nodes_list]
            label = _cluster_label(files, i, len(nodes_list))
            size = max(12, min(45, int(math.sqrt(len(nodes_list)) * 5)))

            clusters.append(
                {
                    "id": f"cluster:{i}",
                    "label": label,
                    "x": round(cx, 1),
                    "y": round(cy, 1),
                    "size": size,
                    "color": self.PALETTE[i % len(self.PALETTE)],
                    "count": len(nodes_list),
                    "dominant_type": dominant,
                    "nodes": nodes_list[:100],  # amostra p/ exibição do supernó
                    "members": nodes_list,  # filiação completa p/ toggle de grupo
                }
            )
        return clusters


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _cluster_label(file_paths: list[str], index: int, count: int) -> str:
    """
    Gera um rótulo legível para o cluster a partir dos caminhos de arquivo.

    Estratégia: pega o componente de diretório mais comum entre os arquivos.
    """
    dirs: list[str] = []
    for fp in file_paths:
        if not fp:
            continue
        parts = fp.replace("\\", "/").split("/")
        # Ignora os dois últimos (nome de arquivo) e o primeiro (raiz)
        if len(parts) >= 2:
            dirs.append(parts[-2])  # diretório pai do arquivo

    if dirs:
        most_common = Counter(dirs).most_common(1)[0][0]
        return f"{most_common} ({count} nós)"
    return f"Cluster {index + 1} ({count} nós)"
