"""
Scanner de arquivos do Code Atlas.

Descobre arquivos em um diretório respeitando:
  - .gitignore (se presente)
  - .codeatlas-ignore (regras específicas do atlas)
  - Lista interna de extensões conhecidas

Retorna um FileIndex com metadados de cada arquivo.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

# Extensões suportadas por parser e tipo associado
EXTENSION_MAP: dict[str, str] = {
    ".py": "python",
    ".md": "markdown",
    ".txt": "text",
    ".rst": "restructuredtext",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    # JVM
    ".java": "java",
    ".kt": "kotlin",
    # Web
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    # Config
    ".xml": "xml",
    ".properties": "properties",
}

# Padrões ignorados por padrão (independente de .gitignore)
DEFAULT_IGNORE_PATTERNS: list[str] = [
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".git",
    ".svn",
    ".hg",
    ".venv",
    "venv",
    "env",
    ".env",
    ".env.*",
    ".mcp.json",
    ".claude",
    "node_modules",
    "dist",
    "build",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "*.egg-info",
    ".codeatlas",
    ".DS_Store",
    "Thumbs.db",
]


@dataclass
class ScannedFile:
    """Metadados de um arquivo descoberto pelo scanner."""

    path: Path  # caminho absoluto
    rel_path: str  # caminho relativo à raiz do projeto
    extension: str  # ex: ".py"
    language: str  # ex: "python"
    size_bytes: int
    line_count: int = 0

    @property
    def is_parseable(self) -> bool:
        return self.language in ("python", "markdown", "java", "kotlin", "typescript", "javascript")


@dataclass
class FileIndex:
    """Resultado de um scan completo."""

    root: Path
    files: list[ScannedFile] = field(default_factory=list)
    skipped_count: int = 0
    error_count: int = 0

    @property
    def total(self) -> int:
        return len(self.files)

    @property
    def by_language(self) -> dict[str, list[ScannedFile]]:
        result: dict[str, list[ScannedFile]] = {}
        for f in self.files:
            result.setdefault(f.language, []).append(f)
        return result

    @property
    def parseable(self) -> list[ScannedFile]:
        return [f for f in self.files if f.is_parseable]

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for f in self.files:
            counts[f.language] = counts.get(f.language, 0) + 1
        return counts


class IgnoreRules:
    """Regras de ignore no estilo .gitignore; vale a última que casar com o caminho.

    Suporta ``*``, ``?``, ``[a-z]``, ``**``, padrão ancorado (``/x`` ou ``a/b``) e negação
    (``!x``). Como no Git, nada dentro de uma pasta ignorada volta a ser incluído.
    ``x/`` também casa com um arquivo de nome ``x``: aqui só se conhece o caminho.
    """

    def __init__(self) -> None:
        self._rules: list[tuple[re.Pattern[str], bool]] = []
        for pattern in DEFAULT_IGNORE_PATTERNS:
            self.add(pattern)

    def add(self, pattern: str) -> None:
        negated = pattern.startswith("!")
        text = pattern.removeprefix("!").removeprefix("\\").rstrip("/")
        anchored = "/" in text
        if text := text.removeprefix("/"):
            prefix = "" if anchored else "(?:.*/)?"
            flags = re.IGNORECASE if os.name == "nt" else 0
            self._rules.append((re.compile(prefix + _glob_regex(text), flags), not negated))

    def load_file(self, ignore_file: Path) -> None:
        """Adiciona padrões de um arquivo .gitignore ou .codeatlas-ignore."""
        if not ignore_file.exists():
            return
        for line in ignore_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if (line := line.strip()) and not line.startswith("#"):
                self.add(line)

    def should_ignore(self, rel_path: str) -> bool:
        """True se o caminho, relativo à raiz, ou uma pasta acima dele deve ser ignorado."""
        parts = rel_path.replace("\\", "/").split("/")
        return any(self._ignored("/".join(parts[: i + 1])) for i in range(len(parts)))

    def _ignored(self, path: str) -> bool:
        ignored = False
        for regex, ignore in self._rules:
            if ignore != ignored and regex.fullmatch(path):
                ignored = ignore
        return ignored


_GLOB = re.compile(r"\*\*/|/\*\*$|\*+|\?|\[[^\]]+\]|\\.|.")


def _glob_regex(pattern: str) -> str:
    def convert(match: re.Match[str]) -> str:
        token = match[0]
        if token == "**/":
            return "(?:.*/)?"
        if token == "/**":
            return "/.*"
        if token[0] == "*":
            return "[^/]*"
        if token == "?":
            return "[^/]"
        if token[0] == "[" and len(token) > 1:
            return "[" + token[1:-1].replace("\\", "\\\\").replace("!", "^", token[1] == "!") + "]"
        return re.escape(token.removeprefix("\\") or token)

    return _GLOB.sub(convert, pattern)


class FileScanner:
    """
    Escaneia recursivamente um diretório e retorna um FileIndex.

    Uso:
        scanner = FileScanner(root_path)
        index = scanner.scan()
        for f in index.parseable:
            print(f.rel_path, f.language)
    """

    def __init__(
        self,
        root: Path | str,
        extra_ignore_patterns: list[str] | None = None,
        max_file_size_mb: float = 5.0,
        count_lines: bool = True,
    ) -> None:
        """``count_lines=False`` só lista os arquivos, sem abrir nenhum."""
        self.root = Path(root).resolve()
        self.count_lines = count_lines
        self.max_file_size = int(max_file_size_mb * 1024 * 1024)

        self._ignore = IgnoreRules()

        # Carrega .gitignore e .codeatlas-ignore se existirem
        self._ignore.load_file(self.root / ".gitignore")
        self._ignore.load_file(self.root / ".codeatlas" / ".codeatlas-ignore")

        if extra_ignore_patterns:
            for p in extra_ignore_patterns:
                self._ignore.add(p)

    def scan(self) -> FileIndex:
        """Executa o scan e retorna o FileIndex."""
        index = FileIndex(root=self.root)

        for dirpath, dirnames, filenames in os.walk(self.root):
            dir_abs = Path(dirpath)
            dir_rel = self._rel(dir_abs)

            # Filtra subdiretórios in-place (evita entrar neles)
            dirnames[:] = [
                d
                for d in dirnames
                if not self._ignore.should_ignore((dir_rel + "/" + d).lstrip("/"))
            ]

            for filename in filenames:
                file_abs = dir_abs / filename
                file_rel = self._rel(file_abs)

                if self._ignore.should_ignore(file_rel):
                    index.skipped_count += 1
                    continue

                ext = Path(filename).suffix.lower()
                lang = EXTENSION_MAP.get(ext, "unknown")

                if lang == "unknown":
                    index.skipped_count += 1
                    continue

                try:
                    size = file_abs.stat().st_size
                    if size > self.max_file_size:
                        index.skipped_count += 1
                        continue

                    line_count = self._count_lines(file_abs) if self.count_lines else 0
                    index.files.append(
                        ScannedFile(
                            path=file_abs,
                            rel_path=file_rel,
                            extension=ext,
                            language=lang,
                            size_bytes=size,
                            line_count=line_count,
                        )
                    )
                except (OSError, PermissionError):
                    index.error_count += 1

        # Ordena por caminho para saída determinística
        index.files.sort(key=lambda f: f.rel_path)
        return index

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root)).replace("\\", "/")
        except ValueError:
            return str(path).replace("\\", "/")

    @staticmethod
    def _count_lines(path: Path) -> int:
        try:
            with open(path, "rb") as f:
                return sum(1 for _ in f)
        except OSError:
            return 0
