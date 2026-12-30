"""
Memória do projeto: notas e decisões, ligadas ao código de que falam.

Uma nota ligada guarda a impressão do código no momento em que foi escrita. Na leitura, o
código atual é comparado com ela, e a nota sai como ``current``, ``changed`` (o código mudou
depois) ou ``missing`` (o código não existe mais). Assim uma decisão antiga não passa por atual.

``notes.jsonl`` só cresce: confirmar, substituir ou aposentar acrescenta uma linha.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from codeatlas.core.models import Node, NodeType
from codeatlas.core.source_code import read_code
from codeatlas.core.targets import find_targets

NOTES_FILE = "notes.jsonl"
NOTE_TYPES = ("decision", "practice", "note", "use_case")  # na ordem em que interessam a quem muda


class NoteError(ValueError):
    """Pedido inválido; nada foi gravado."""


@dataclass
class Note:
    """Uma nota da memória. ``about`` tem ``target``, ``file`` e ``code`` (impressão)."""

    id: str
    type: str
    title: str
    content: str
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    about: list[dict[str, str]] = field(default_factory=list)
    replaces: str = ""
    retired: bool = False

    def to_node(self) -> Node:
        """Nó para o grafo em memória."""
        return Node(
            id=self.id,
            type=NodeType(self.type),
            label=self.title,
            docstring=self.content,
            tags=self.tags,
            metadata={"source": NOTES_FILE},
        )


def read_notes(atlas_dir: Path) -> dict[str, Note]:
    """Todas as notas, por ID, com as alterações já aplicadas. Ignora linhas inválidas."""
    try:
        lines = (atlas_dir / NOTES_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    notes: dict[str, Note] = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if "op" in entry:
            _apply(notes, entry)
        elif entry.get("id"):
            note = _parse(entry)
            notes[note.id] = note
            if note.replaces in notes:
                notes[note.replaces].retired = True
    return notes


def _parse(entry: dict[str, Any]) -> Note:
    content, tags = str(entry.get("content") or ""), entry.get("tags") or []
    return Note(
        id=str(entry["id"]),
        type=entry["type"] if entry.get("type") in NOTE_TYPES else "note",
        title=str(entry.get("title") or content[:60]),
        content=content,
        tags=[str(tag) for tag in tags] if isinstance(tags, list) else [str(tags)],
        created_at=str(entry.get("created_at") or ""),
        about=_parse_about(entry.get("about")),
        replaces=str(entry.get("replaces") or ""),
    )


def _parse_about(raw: Any) -> list[dict[str, str]]:
    items = raw if isinstance(raw, list) else []
    return [
        {key: str(item.get(key) or "") for key in ("target", "file", "code")}
        for item in items
        if isinstance(item, dict) and item.get("target")
    ]


def _apply(notes: dict[str, Note], entry: dict[str, Any]) -> None:
    note = notes.get(str(entry.get("note")))
    if note is None:
        return
    if entry["op"] == "retire":
        note.retired = True
    elif entry["op"] == "confirm":
        note.about = _parse_about(entry.get("about"))


class NoteStore:
    """Memória de um projeto. ``nodes`` são os nós do grafo atual, por ID."""

    def __init__(self, atlas_dir: Path, nodes: Mapping[str, Node]) -> None:
        self.atlas_dir = Path(atlas_dir)
        self.root = self.atlas_dir.parent
        self.nodes = nodes

    # ── Leitura ──────────────────────────────────────────────────────────────

    def active(self) -> list[Note]:
        """Notas que não foram substituídas nem aposentadas, das mais novas às mais antigas."""
        notes = [note for note in read_notes(self.atlas_dir).values() if not note.retired]
        return notes[::-1]

    def get(self, note_id: str) -> Note:
        """Nota ativa com este ID, ou NoteError."""
        note = read_notes(self.atlas_dir).get(note_id)
        if note is None:
            raise NoteError(f"nota nao encontrada: {note_id}")
        if note.retired:
            raise NoteError(f"nota ja substituida ou aposentada: {note_id}")
        return note

    def status(self, note: Note) -> str:
        """``current``, ``changed`` ou ``missing``. Nota sem ligação é sempre ``current``."""
        found = "current"
        for item in note.about:
            now = self._link(item["target"])
            if now is None:
                return "missing"
            if now["code"] != item["code"]:
                found = "changed"
        return found

    def for_code(self, target: str) -> list[Note]:
        """Notas sobre um símbolo: as dele, depois as da classe e as do arquivo."""
        node = self.nodes.get(target)
        file = _file_of(node) if node else target
        ranked = []
        for position, note in enumerate(self.active()):
            levels = [_distance(target, file, item) for item in note.about]
            if (level := min((lv for lv in levels if lv is not None), default=None)) is not None:
                ranked.append((level, NOTE_TYPES.index(note.type), position, note))
        return [note for *_, note in sorted(ranked, key=lambda item: item[:3])]

    def summary(self, note: Note) -> dict[str, Any]:
        """Nota em formato de resposta, com a situação dela."""
        data = {
            "note_id": note.id,
            "type": note.type,
            "title": note.title,
            "content": note.content,
            "status": self.status(note),
        }
        return {**data, "about": [item["target"] for item in note.about]} if note.about else data

    # ── Escrita ──────────────────────────────────────────────────────────────

    def add(
        self,
        content: str,
        title: str = "",
        type: str = "note",
        tags: Iterable[str] = (),
        about: Iterable[str] = (),
        replaces: str = "",
    ) -> Note:
        """Grava uma nota, ou devolve a que já existe se for igual."""
        content = content.strip()
        if not content:
            raise NoteError("content e obrigatorio")
        note = Note(
            id="",
            type=type.lower() if type.lower() in NOTE_TYPES else "note",
            title=title.strip() or content[:60],
            content=content,
            tags=[str(tag) for tag in tags],
            created_at=datetime.now(timezone.utc).isoformat(),
            about=[self._require(target) for target in dict.fromkeys(about)],
            replaces=self.get(replaces).id if replaces else "",
        )
        known = read_notes(self.atlas_dir)
        targets = {item["target"] for item in note.about}
        for other in known.values():
            same = (other.type, other.title, other.content) == (note.type, note.title, content)
            if same and not other.retired and targets == {i["target"] for i in other.about}:
                if note.replaces and note.replaces != other.id:
                    self.retire(note.replaces, f"Substituida por {other.id}")
                return other
        note.id = _new_id(note, known)
        entry: dict[str, Any] = {
            "id": note.id,
            "type": note.type,
            "title": note.title,
            "content": content,
            "tags": note.tags,
            "created_at": note.created_at,
        }
        if note.about:
            entry["about"] = note.about
        if note.replaces:
            entry["replaces"] = note.replaces
        self._append(entry)
        return note

    def confirm(self, note_id: str) -> Note:
        """Declara que a nota continua valendo para o código como está agora."""
        note = self.get(note_id)
        about = []
        for item in note.about:
            link = self._link(item["target"])
            if link is None:
                raise NoteError(
                    f"{item['target']} nao existe mais; grave outra nota com replaces ou "
                    "aposente esta"
                )
            about.append(link)
        note.about = about
        self._append({"op": "confirm", "note": note.id, "about": about, "at": _now()})
        return note

    def retire(self, note_id: str, reason: str) -> Note:
        """Tira a nota das consultas. Ela continua no arquivo, com o motivo."""
        note = self.get(note_id)
        if not reason.strip():
            raise NoteError("reason e obrigatorio para aposentar uma nota")
        self._append({"op": "retire", "note": note.id, "reason": reason.strip(), "at": _now()})
        note.retired = True
        return note

    def _append(self, entry: dict[str, Any]) -> None:
        self.atlas_dir.mkdir(parents=True, exist_ok=True)
        with (self.atlas_dir / NOTES_FILE).open("ab+") as file:
            data = json.dumps(entry, ensure_ascii=False).encode() + b"\n"
            if file.tell():
                file.seek(-1, 2)
                if file.read(1) != b"\n":  # gravação anterior interrompida
                    data = b"\n" + data
            file.write(data)

    # ── Ligação com o código ─────────────────────────────────────────────────

    def _require(self, target: str) -> dict[str, str]:
        found = find_targets(self.nodes, target)
        if len(found) > 1:
            raise NoteError(f"about: {target} e ambiguo. Use um ID: {', '.join(found[:8])}")
        link = self._link(found[0]) if found else None
        if link is None:
            raise NoteError(
                f"about: {target} nao esta no mapa; use o nome ou ID de uma funcao, metodo ou classe, "
                "ou o caminho de um arquivo"
            )
        return link

    def _link(self, target: str) -> dict[str, str] | None:
        """Alvo com a impressão do código atual, ou None se ele não existir.

        Função e método valem pelo código inteiro; classe, pelas assinaturas; arquivo, só por
        existir. Espaços e indentação não contam.
        """
        file = target.removeprefix("file:")
        if f"file:{file}" in self.nodes:
            exists = (self.root / file).is_file()
            return {"target": file, "file": file, "code": ""} if exists else None
        node = self.nodes.get(target)
        code = read_code(self.root, node) if node else None
        if node is None or code is None:
            return None
        text = " ".join((code.outline or code.text).split())
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        return {"target": target, "file": _file_of(node), "code": digest}


def _file_of(node: Node) -> str:
    return (node.file_path or "").replace("\\", "/")


def _distance(target: str, file: str, item: dict[str, str]) -> int | None:
    """0: o próprio símbolo; 1: a classe que o contém; 2: o arquivo; None: outro código."""
    if item["target"] == target:
        return 0
    if item["file"] != file:
        return None
    if item["target"] == file:
        return 2
    owner = item["target"].partition("::")[2]
    return 1 if target.partition("::")[2].startswith(f"{owner}.") else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(note: Note, known: Mapping[str, Note]) -> str:
    moment = datetime.fromisoformat(note.created_at).strftime("%Y%m%d_%H%M%S")
    title = note.title[:60].replace(":", "-").replace("/", "-")
    base = f"{note.type}:memory/{moment}::{title}"
    options = (base if n == 1 else f"{base} ({n})" for n in range(1, len(known) + 2))
    return next(option for option in options if option not in known)
