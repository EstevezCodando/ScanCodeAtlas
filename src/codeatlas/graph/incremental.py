"""
Cache de análise: guarda, por arquivo, o que já foi extraído dele.

O resultado do parse de um arquivo depende só do seu conteúdo. Já as chamadas dependem
também do que os outros arquivos declaram; por isso cada arquivo Python tem um "esqueleto"
(assinaturas, imports, classes e atributos, sem os corpos). Enquanto nenhum esqueleto muda,
editar um corpo só exige resolver de novo as chamadas daquele arquivo.

O cache é descartável: ausente, danificado ou de outra versão, a análise roda completa.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from codeatlas.core.files import write_atomic
from codeatlas.graph.python_calls import (
    FileCalls,
    FuncDef,
    PythonCallResolver,
    ResolvedCall,
    defines_members,
)
from codeatlas.parsers.base import ImportInfo, ParseResult, SymbolInfo
from codeatlas.scanner.file_scanner import FileIndex, ScannedFile

CACHE_FILE = "cache.json"
# Arquivo mexido há tão pouco tempo pode mudar de novo sem mudar data nem tamanho.
_RECENT_NS = 2_000_000_000


@lru_cache(maxsize=1)
def code_version() -> str:
    """Muda quando o próprio Code Atlas ou o Python mudam, o que invalida o cache."""
    digest = hashlib.sha256(sys.version.encode())
    package = Path(__file__).resolve().parents[1]
    for path in sorted(package.rglob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


class AnalysisCache:
    """
    Resultados por arquivo, reaproveitados enquanto valem.

    Uso:
        cache = AnalysisCache.load(atlas_dir)
        graph = builder.build(index, cache)
        cache.save()
    """

    def __init__(self, atlas_dir: Path | None = None) -> None:
        self._path = atlas_dir / CACHE_FILE if atlas_dir else None
        self._files: dict[str, dict[str, Any]] = {}
        self.parsed: set[str] = set()  # arquivos relidos nesta execução
        self.resolved: set[str] = set()  # arquivos com chamadas resolvidas de novo

    # ── Disco ────────────────────────────────────────────────────────────────

    @classmethod
    def load(cls, atlas_dir: Path) -> AnalysisCache:
        """Cache gravado em ``atlas_dir``, ou um vazio se não der para usar."""
        cache = cls(atlas_dir)
        try:
            data = json.loads((atlas_dir / CACHE_FILE).read_text(encoding="utf-8"))
            if data["version"] == code_version():
                cache._files = data["files"]
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return cache

    def save(self) -> None:
        """Grava o cache. Falhar aqui só torna a próxima análise mais lenta."""
        if self._path is None:
            return
        now = time.time_ns()
        files = {
            name: {**entry, "mtime": 0} if now - entry["mtime"] < _RECENT_NS else entry
            for name, entry in self._files.items()
        }
        data = {"version": code_version(), "files": files}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(self._path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        except OSError:
            pass

    @property
    def is_empty(self) -> bool:
        return not self._files

    # ── Estado do projeto ────────────────────────────────────────────────────

    def digest(self, index: FileIndex) -> str:
        """Identifica o conteúdo dos arquivos como estão agora."""
        return _digest({f.rel_path: self._content_hash(f) for f in index.parseable})

    def read_digest(self) -> str:
        """Identifica o conteúdo como foi lido na análise.

        Difere de ``digest`` se algo mudou no meio do caminho, e então fica pendente.
        """
        return _digest({name: entry["sha"] for name, entry in self._files.items()})

    def _content_hash(self, scanned: ScannedFile) -> str:
        entry = self._files.get(scanned.rel_path)
        try:
            stat = scanned.path.stat()
            if entry and (entry["mtime"], entry["size"]) == (stat.st_mtime_ns, stat.st_size):
                return entry["sha"]
            return hashlib.sha256(scanned.path.read_bytes()).hexdigest()
        except OSError:
            return ""

    # ── Parse ────────────────────────────────────────────────────────────────

    def keep_only(self, index: FileIndex) -> None:
        """Esquece arquivos que saíram do projeto."""
        names = {f.rel_path for f in index.parseable}
        self._files = {name: entry for name, entry in self._files.items() if name in names}

    def result(
        self, scanned: ScannedFile, parse: Callable[[ScannedFile], ParseResult]
    ) -> ParseResult:
        """Resultado do parse, relendo o arquivo só se o conteúdo mudou."""
        name = scanned.rel_path
        try:
            stat = scanned.path.stat()  # antes da leitura: edição no meio invalida a entrada
        except OSError:
            self._files.pop(name, None)
            return parse(scanned)
        sha = self._content_hash(scanned)
        entry = self._files.get(name)
        if entry and entry["sha"] == sha:
            known = _load_result(entry.get("result"))
            if known is not None:
                entry.update(mtime=stat.st_mtime_ns, size=stat.st_size)
                return known

        self.parsed.add(name)
        result = parse(scanned)
        data = asdict(result)
        try:
            same = _load_result(json.loads(json.dumps(data))) == result
        except (TypeError, ValueError):
            same = False
        self._files[name] = {
            "mtime": stat.st_mtime_ns,
            "size": stat.st_size,
            "sha": sha,
            "result": data if same else None,  # o que não volta igual não é reaproveitado
            "skeleton": _skeleton(_read(scanned.path)) if result.language == "python" else None,
        }
        return result

    # ── Chamadas ─────────────────────────────────────────────────────────────

    def python_calls(self, root: Path, names: Iterable[str]) -> list[FileCalls]:
        """Chamadas de cada arquivo Python, resolvendo só o que ficou desatualizado."""
        entries = {name: self._files[name] for name in names if name in self._files}
        skeletons = {name: entry["skeleton"] for name, entry in entries.items()}
        project = _digest(skeletons)

        found: dict[str, FileCalls] = {}
        stale = set()
        for name, entry in entries.items():
            known = _load_calls(entry.get("calls")) if entry.get("project") == project else None
            if known is None:
                stale.add(name)
            else:
                found[name] = known
        if stale:
            # Dos arquivos em dia basta o esqueleto. None marca erro de sintaxe.
            sources = [
                (name, _read(root / name) if name in stale else skeleton)
                for name, skeleton in skeletons.items()
                if skeleton is not None
            ]
            fresh = PythonCallResolver(sources).resolve(stale)
            for name in stale:
                found[name] = fresh.get(name, FileCalls())
                entries[name].update(project=project, calls=_dump_calls(found[name]))
            self.resolved |= stale
        return [found[name] for name in entries]


# ---------------------------------------------------------------------------
# Serialização
# ---------------------------------------------------------------------------


def _digest(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _load_result(data: Any) -> ParseResult | None:
    try:
        fields = dict(data)
        symbols = [SymbolInfo(**s) for s in fields.pop("symbols")]
        imports = [ImportInfo(**i) for i in fields.pop("imports")]
        return ParseResult(symbols=symbols, imports=imports, **fields)
    except (TypeError, ValueError, KeyError):
        return None


def _dump_calls(found: FileCalls) -> dict:
    return {
        "calls": [[c.caller, c.target, c.line, c.resolution] for c in found.calls],
        "possible": sorted(found.possible_targets),
    }


def _load_calls(data: Any) -> FileCalls | None:
    try:
        calls = [
            ResolvedCall(tuple(caller), tuple(target), line, resolution)
            for caller, target, line, resolution in data["calls"]
        ]
        return FileCalls(calls, {tuple(p) for p in data["possible"]})
    except (TypeError, ValueError, KeyError):
        return None


# ---------------------------------------------------------------------------
# Esqueleto
# ---------------------------------------------------------------------------


def _skeleton(source: str) -> str | None:
    """O que o arquivo expõe aos outros: o código sem os corpos de função.

    Ficam inteiras as funções que definem membros de classes e as que declaram, no
    corpo, um nome usado no próprio tipo de retorno: isso também é visto de fora.
    None se o arquivo não for Python válido.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    try:
        return ast.unparse(_StripBodies().visit(tree))
    except RecursionError:
        return source


class _StripBodies(ast.NodeTransformer):
    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return _strip(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return _strip(node)


def _strip(node: FuncDef) -> ast.AST:
    returned = set(re.findall(r"\w+", ast.unparse(node.returns))) if node.returns else set()
    if not defines_members(node) and not returned & _names_bound_in(node):
        node.body = [ast.Expr(ast.Constant(...))]
    return node


def _names_bound_in(func: FuncDef) -> set[str]:
    names = set()
    for node in ast.walk(func):
        if isinstance(node, ast.alias):
            names.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (FuncDef, ast.ExceptHandler)) and node is not func and node.name:
            names.add(node.name)
    return names
