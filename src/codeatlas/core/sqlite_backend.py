"""
Backend SQLite para o Code Atlas.

Persiste o grafo de conhecimento em um arquivo SQLite local,
sem nenhuma dependência externa além da stdlib do Python.

Usa WAL mode para melhor desempenho em leituras concorrentes.
Schema versionado via tabela ``_schema_version``.

Padrão herdado de: mempalace/knowledge_graph.py
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from codeatlas.core.models import Edge, EdgeType, Graph, Node, NodeType
from codeatlas.core.storage import StorageBackend

SCHEMA_VERSION = 1

DDL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS _schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
    id          TEXT NOT NULL,
    project_id  TEXT NOT NULL,
    type        TEXT NOT NULL,
    label       TEXT NOT NULL,
    file_path   TEXT,
    line_start  INTEGER,
    line_end    INTEGER,
    signature   TEXT,
    docstring   TEXT,
    tags        TEXT NOT NULL DEFAULT '[]',   -- JSON array
    metadata    TEXT NOT NULL DEFAULT '{}',   -- JSON object
    embedding_id TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (id, project_id),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS edges (
    id          TEXT NOT NULL,
    project_id  TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    target_id   TEXT NOT NULL,
    type        TEXT NOT NULL,
    weight      REAL NOT NULL DEFAULT 1.0,
    metadata    TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (id, project_id),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_nodes_project ON nodes(project_id);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(project_id, type);
CREATE INDEX IF NOT EXISTS idx_nodes_label ON nodes(project_id, label);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(project_id, source_id);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(project_id, target_id);
CREATE INDEX IF NOT EXISTS idx_edges_type ON edges(project_id, type);
"""


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _from_iso(s: str) -> datetime:
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return datetime.now(timezone.utc)


class SQLiteBackend(StorageBackend):
    """
    Backend SQLite local. Arquivo padrão: ``~/.codeatlas/atlas.db``
    ou caminho customizado via ``db_path``.

    Uso:
        backend = SQLiteBackend()
        with backend:
            backend.upsert_node(project_id, node)
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            default_dir = Path.home() / ".codeatlas"
            default_dir.mkdir(parents=True, exist_ok=True)
            db_path = default_dir / "atlas.db"
        self._db_path = Path(db_path)
        self._conn: sqlite3.Connection | None = None

    # ── Ciclo de vida ────────────────────────────────────────────────────────

    def initialize(self) -> None:
        """Cria/abre conexão e aplica schema DDL."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(DDL)
        self._apply_migrations()
        self._conn.commit()

    def _apply_migrations(self) -> None:
        """Verifica e registra versão do schema."""
        cur = self._db.execute("SELECT version FROM _schema_version ORDER BY version DESC LIMIT 1")
        row = cur.fetchone()
        current = row["version"] if row else 0
        if current < SCHEMA_VERSION:
            self._db.execute(
                "INSERT INTO _schema_version VALUES (?, ?)",
                (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat()),
            )

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    @property
    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError(
                "Backend não inicializado. Use `with backend:` ou chame initialize()."
            )
        return self._conn

    # ── Projetos ─────────────────────────────────────────────────────────────

    def save_graph_meta(self, graph: Graph) -> None:
        self._db.execute(
            """
            INSERT INTO projects (id, name, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                updated_at = excluded.updated_at
            """,
            (
                graph.project_id,
                graph.name,
                graph.description,
                _iso(graph.created_at),
                _iso(graph.updated_at),
            ),
        )
        self._db.commit()

    def replace_graph(self, graph: Graph) -> None:
        """Atomically replace one project's scan, removing stale nodes and edges.

        Other projects and notes.jsonl are unaffected. Serialization and endpoint
        validation happen before writing, so failures leave the previous scan intact.
        """
        pid = graph.project_id
        nodes = [
            (
                n.id,
                pid,
                n.type.value,
                n.label,
                n.file_path,
                n.line_start,
                n.line_end,
                n.signature,
                n.docstring,
                json.dumps(n.tags),
                json.dumps(n.metadata),
                n.embedding_id,
                _iso(n.created_at),
                _iso(n.updated_at),
            )
            for n in graph.nodes.values()
        ]
        edges = []
        for e in graph.edges:
            if e.source_id not in graph.nodes or e.target_id not in graph.nodes:
                raise ValueError(f"Dangling edge: {e.id}")
            edges.append(
                (
                    e.id,
                    pid,
                    e.source_id,
                    e.target_id,
                    e.type.value,
                    e.weight,
                    json.dumps(e.metadata),
                    _iso(e.created_at),
                )
            )
        with self._db:
            self._db.execute(
                """INSERT INTO projects (id, name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, description=excluded.description,
                updated_at=excluded.updated_at""",
                (
                    pid,
                    graph.name,
                    graph.description,
                    _iso(graph.created_at),
                    _iso(graph.updated_at),
                ),
            )
            self._db.execute("DELETE FROM edges WHERE project_id = ?", (pid,))
            self._db.execute("DELETE FROM nodes WHERE project_id = ?", (pid,))
            self._db.executemany(
                """INSERT INTO nodes (id, project_id, type, label, file_path, line_start,
                line_end, signature, docstring, tags, metadata, embedding_id, created_at,
                updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                nodes,
            )
            self._db.executemany(
                """INSERT INTO edges (id, project_id, source_id, target_id, type, weight,
                metadata, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                edges,
            )

    def load_graph(self, project_id: str) -> Graph | None:
        row = self._db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            return None

        graph = Graph(
            project_id=row["id"],
            name=row["name"],
            description=row["description"],
            created_at=_from_iso(row["created_at"]),
            updated_at=_from_iso(row["updated_at"]),
        )

        # Carrega nós
        for node_row in self._db.execute("SELECT * FROM nodes WHERE project_id = ?", (project_id,)):
            node = self._row_to_node(node_row)
            graph.nodes[node.id] = node

        # Carrega arestas
        for edge_row in self._db.execute("SELECT * FROM edges WHERE project_id = ?", (project_id,)):
            graph.edges.append(self._row_to_edge(edge_row))

        return graph

    def project_info(self, project_id: str) -> tuple[str, str] | None:
        """Nome e descrição do projeto, sem carregar o grafo."""
        row = self._db.execute(
            "SELECT name, description FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        return (row["name"], row["description"] or "") if row else None

    def signature(self, project_id: str) -> str | None:
        """Muda sempre que o grafo do projeto é regravado. None se ele não existir."""
        row = self._db.execute(
            """SELECT updated_at,
                (SELECT COUNT(*) FROM nodes WHERE project_id = p.id) AS nodes,
                (SELECT COUNT(*) FROM edges WHERE project_id = p.id) AS edges
            FROM projects p WHERE id = ?""",
            (project_id,),
        ).fetchone()
        return f"{row['updated_at']}|{row['nodes']}|{row['edges']}" if row else None

    def list_projects(self) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, name, description, created_at FROM projects ORDER BY created_at DESC"
        ).fetchall()
        result = []
        for row in rows:
            node_count = self._db.execute(
                "SELECT COUNT(*) as c FROM nodes WHERE project_id = ?", (row["id"],)
            ).fetchone()["c"]
            edge_count = self._db.execute(
                "SELECT COUNT(*) as c FROM edges WHERE project_id = ?", (row["id"],)
            ).fetchone()["c"]
            result.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "description": row["description"],
                    "created_at": row["created_at"],
                    "stats": {"total_nodes": node_count, "total_edges": edge_count},
                }
            )
        return result

    def delete_project(self, project_id: str) -> bool:
        cur = self._db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        self._db.commit()
        return cur.rowcount > 0

    # ── Nós ─────────────────────────────────────────────────────────────────

    def upsert_node(self, project_id: str, node: Node) -> Node:
        self._db.execute(
            """
            INSERT INTO nodes
                (id, project_id, type, label, file_path, line_start, line_end,
                 signature, docstring, tags, metadata, embedding_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id, project_id) DO UPDATE SET
                type = excluded.type,
                label = excluded.label,
                file_path = excluded.file_path,
                line_start = excluded.line_start,
                line_end = excluded.line_end,
                signature = excluded.signature,
                docstring = excluded.docstring,
                tags = excluded.tags,
                metadata = excluded.metadata,
                embedding_id = excluded.embedding_id,
                updated_at = excluded.updated_at
            """,
            (
                node.id,
                project_id,
                node.type.value,
                node.label,
                node.file_path,
                node.line_start,
                node.line_end,
                node.signature,
                node.docstring,
                json.dumps(node.tags),
                json.dumps(node.metadata),
                node.embedding_id,
                _iso(node.created_at),
                _iso(node.updated_at),
            ),
        )
        self._db.commit()
        return node

    def get_node(self, project_id: str, node_id: str) -> Node | None:
        row = self._db.execute(
            "SELECT * FROM nodes WHERE project_id = ? AND id = ?", (project_id, node_id)
        ).fetchone()
        return self._row_to_node(row) if row else None

    def list_nodes(
        self,
        project_id: str,
        node_type: NodeType | None = None,
        tags: list[str] | None = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[Node]:
        query = "SELECT * FROM nodes WHERE project_id = ?"
        params: list[Any] = [project_id]
        if node_type:
            query += " AND type = ?"
            params.append(node_type.value)
        if tags:  # antes do corte, para a página não vir incompleta
            wanted = ", ".join("?" for _ in tags)
            query += f" AND EXISTS (SELECT 1 FROM json_each(nodes.tags) WHERE value IN ({wanted}))"
            params.extend(tags)
        query += " ORDER BY label LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        return [self._row_to_node(r) for r in self._db.execute(query, params).fetchall()]

    def delete_node(self, project_id: str, node_id: str) -> bool:
        self.delete_edges_for_node(project_id, node_id)
        cur = self._db.execute(
            "DELETE FROM nodes WHERE project_id = ? AND id = ?", (project_id, node_id)
        )
        self._db.commit()
        return cur.rowcount > 0

    # ── Arestas ─────────────────────────────────────────────────────────────

    def upsert_edge(self, project_id: str, edge: Edge) -> Edge:
        self._db.execute(
            """
            INSERT INTO edges (id, project_id, source_id, target_id, type, weight, metadata, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id, project_id) DO UPDATE SET
                weight = excluded.weight,
                metadata = excluded.metadata
            """,
            (
                edge.id,
                project_id,
                edge.source_id,
                edge.target_id,
                edge.type.value,
                edge.weight,
                json.dumps(edge.metadata),
                _iso(edge.created_at),
            ),
        )
        self._db.commit()
        return edge

    def get_edges(
        self,
        project_id: str,
        source_id: str | None = None,
        target_id: str | None = None,
        edge_type: EdgeType | None = None,
    ) -> list[Edge]:
        query = "SELECT * FROM edges WHERE project_id = ?"
        params: list[Any] = [project_id]
        if source_id:
            query += " AND source_id = ?"
            params.append(source_id)
        if target_id:
            query += " AND target_id = ?"
            params.append(target_id)
        if edge_type:
            query += " AND type = ?"
            params.append(edge_type.value)
        rows = self._db.execute(query, params).fetchall()
        return [self._row_to_edge(r) for r in rows]

    def delete_edges_for_node(self, project_id: str, node_id: str) -> int:
        cur = self._db.execute(
            "DELETE FROM edges WHERE project_id = ? AND (source_id = ? OR target_id = ?)",
            (project_id, node_id, node_id),
        )
        self._db.commit()
        return cur.rowcount

    # ── Busca ────────────────────────────────────────────────────────────────

    def search_nodes(
        self, project_id: str, query: str, limit: int = 20, node_type: NodeType | None = None
    ) -> list[Node]:
        pattern = f"%{query.lower()}%"
        kind = node_type.value if node_type else None
        rows = self._db.execute(
            """
            SELECT * FROM nodes
            WHERE project_id = ?
              AND (? IS NULL OR type = ?)
              AND (LOWER(label) LIKE ? OR LOWER(docstring) LIKE ? OR LOWER(signature) LIKE ?)
            ORDER BY
                CASE WHEN LOWER(label) LIKE ? THEN 0 ELSE 1 END,
                label
            LIMIT ?
            """,
            (project_id, kind, kind, pattern, pattern, pattern, pattern, limit),
        ).fetchall()
        return [self._row_to_node(r) for r in rows]

    # ── Conversores privados ─────────────────────────────────────────────────

    def _row_to_node(self, row: sqlite3.Row) -> Node:
        return Node(
            id=row["id"],
            type=NodeType(row["type"]),
            label=row["label"],
            file_path=row["file_path"],
            line_start=row["line_start"],
            line_end=row["line_end"],
            signature=row["signature"],
            docstring=row["docstring"],
            tags=json.loads(row["tags"] or "[]"),
            metadata=json.loads(row["metadata"] or "{}"),
            embedding_id=row["embedding_id"],
            created_at=_from_iso(row["created_at"]),
            updated_at=_from_iso(row["updated_at"]),
        )

    def _row_to_edge(self, row: sqlite3.Row) -> Edge:
        return Edge(
            id=row["id"],
            source_id=row["source_id"],
            target_id=row["target_id"],
            type=EdgeType(row["type"]),
            weight=row["weight"],
            metadata=json.loads(row["metadata"] or "{}"),
            created_at=_from_iso(row["created_at"]),
        )
