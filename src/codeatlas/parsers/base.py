"""
Interface abstrata para parsers do Code Atlas.

Cada parser recebe o conteúdo de um arquivo e retorna
uma lista de SymbolInfo — entidades extraídas para o grafo.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SymbolInfo:
    """
    Entidade extraída de um arquivo por um parser.

    Usado pelo Extractor para construir nós do grafo.
    """

    kind: str  # "function", "class", "method", "variable", "import", "module"
    name: str  # nome simples (sem qualificação)
    qualified_name: str  # nome completo (ex: MyClass.my_method)
    file_path: str  # relativo à raiz do projeto
    line_start: int
    line_end: int
    signature: str = ""
    docstring: str = ""
    parent: str = ""  # qualified_name do pai (classe, módulo)
    decorators: list[str] = field(default_factory=list)
    is_async: bool = False
    is_property: bool = False
    tags: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


@dataclass
class ImportInfo:
    """Representa um import encontrado no arquivo."""

    file_path: str  # arquivo onde está o import
    module_name: str  # módulo importado (ex: "os.path")
    alias: str = ""  # alias (ex: "import numpy as np" → alias="np")
    names: list[str] = field(default_factory=list)  # from X import a, b, c
    line: int = 0
    is_relative: bool = False
    level: int = 0  # nível do import relativo (dots)


@dataclass
class ParseResult:
    """Resultado completo do parse de um arquivo."""

    file_path: str
    language: str
    symbols: list[SymbolInfo] = field(default_factory=list)
    imports: list[ImportInfo] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return len(self.errors) > 0

    @property
    def functions(self) -> list[SymbolInfo]:
        return [s for s in self.symbols if s.kind in ("function", "method")]

    @property
    def classes(self) -> list[SymbolInfo]:
        return [s for s in self.symbols if s.kind == "class"]

    @property
    def variables(self) -> list[SymbolInfo]:
        return [s for s in self.symbols if s.kind == "variable"]


class AbstractParser(ABC):
    """Interface que todo parser deve implementar."""

    @property
    @abstractmethod
    def supported_extensions(self) -> list[str]:
        """Lista de extensões suportadas: ['.py', '.pyi']"""
        ...

    @property
    @abstractmethod
    def language(self) -> str:
        """Nome da linguagem: 'python', 'typescript', etc."""
        ...

    @abstractmethod
    def parse(self, file_path: str, source: str) -> ParseResult:
        """
        Faz o parse do conteúdo de um arquivo.

        Args:
            file_path: caminho relativo do arquivo (para IDs canônicos)
            source: conteúdo textual do arquivo

        Returns:
            ParseResult com símbolos e imports extraídos
        """
        ...

    def parse_file(self, path: Path, root: Path) -> ParseResult:
        """Conveniência: lê o arquivo e chama parse()."""
        rel = str(path.relative_to(root)).replace("\\", "/")
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return ParseResult(
                file_path=rel,
                language=self.language,
                errors=[str(e)],
            )
        return self.parse(rel, source)
