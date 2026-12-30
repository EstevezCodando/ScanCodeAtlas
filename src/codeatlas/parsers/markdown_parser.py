"""
Parser Markdown para o Segundo Cérebro.

Extrai de arquivos .md:
  - Metadados do frontmatter YAML (tags, aliases, data, título)
  - Wikilinks: [[Link]] e [[Link|alias]]
  - Headings (h1–h6) como sub-conceitos
  - Resumo (primeiras linhas de conteúdo)
"""

from __future__ import annotations

import re
from pathlib import Path

from codeatlas.parsers.base import AbstractParser, ParseResult, SymbolInfo

# Regex para frontmatter YAML entre ---
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)

# Regex para [[wikilinks]] com alias opcional: [[Target]] ou [[Target|Alias]]
_WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")

# Regex para headings Markdown
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


class MarkdownParser(AbstractParser):
    """Parser para notas Markdown — Segundo Cérebro."""

    @property
    def supported_extensions(self) -> list[str]:
        return [".md", ".mdx"]

    @property
    def language(self) -> str:
        return "markdown"

    def parse(self, file_path: str, source: str) -> ParseResult:
        result = ParseResult(file_path=file_path, language="markdown")

        # 1. Extrai frontmatter
        frontmatter: dict = {}
        body = source
        fm_match = _FRONTMATTER_RE.match(source)
        if fm_match:
            frontmatter = _parse_simple_yaml(fm_match.group(1))
            body = source[fm_match.end() :]

        # 2. Determina título: frontmatter title > primeiro H1 > nome do arquivo
        title = frontmatter.get("title", "")
        if not title:
            h1 = _HEADING_RE.search(body)
            if h1 and h1.group(1) == "#":
                title = h1.group(2).strip()
        if not title:
            title = Path(file_path).stem.replace("-", " ").replace("_", " ")

        # 3. Resumo: primeiras 3 linhas de conteúdo não-vazio
        summary_lines = [
            line.strip() for line in body.splitlines() if line.strip() and not line.startswith("#")
        ][:3]
        summary = " ".join(summary_lines)[:300]

        tags = frontmatter.get("tags", [])
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",")]

        aliases = frontmatter.get("aliases", [])
        if isinstance(aliases, str):
            aliases = [aliases]

        # 4. Nó raiz da nota
        result.symbols.append(
            SymbolInfo(
                kind="note",
                name=title,
                qualified_name=f"note:{file_path}",
                file_path=file_path,
                line_start=1,
                line_end=len(source.splitlines()),
                docstring=summary,
                tags=tags,
                metadata={
                    "aliases": aliases,
                    "frontmatter": frontmatter,
                    "wikilinks": _extract_wikilinks(body),
                },
            )
        )

        # 5. Headings como sub-símbolos (para navegação granular)
        for m in _HEADING_RE.finditer(body):
            level = len(m.group(1))
            heading_text = m.group(2).strip()
            line_num = source[: m.start()].count("\n") + 1

            result.symbols.append(
                SymbolInfo(
                    kind="concept",
                    name=heading_text,
                    qualified_name=f"heading:{file_path}::{heading_text}",
                    file_path=file_path,
                    line_start=line_num,
                    line_end=line_num,
                    parent=f"note:{file_path}",
                    metadata={"level": level},
                )
            )

        return result


def _extract_wikilinks(text: str) -> list[dict]:
    """Retorna lista de {target, alias} de todos os [[wikilinks]] encontrados."""
    links = []
    for m in _WIKILINK_RE.finditer(text):
        links.append(
            {
                "target": m.group(1).strip(),
                "alias": m.group(2).strip() if m.group(2) else "",
            }
        )
    return links


def _parse_simple_yaml(text: str) -> dict:
    """
    Parser YAML minimalista para frontmatter.
    Suporta: key: value, key: [a, b, c], listas com '-'.
    Não requer pyyaml (evita dep extra só para frontmatter simples).
    """
    result: dict = {}
    current_key: str | None = None
    list_items: list[str] = []
    in_list = False

    for line in text.splitlines():
        # Lista com traço
        stripped = line.strip()
        if stripped.startswith("- ") and in_list and current_key:
            list_items.append(stripped[2:].strip().strip("\"'"))
            continue

        # key: value
        if ":" in line and not line.startswith(" "):
            if in_list and current_key:
                result[current_key] = list_items
                list_items = []
                in_list = False

            key, _, value = line.partition(":")
            key = key.strip()
            value = value.strip()

            if value == "" or value == "|" or value == ">":
                current_key = key
                in_list = True
                continue

            # Inline list: [a, b, c]
            if value.startswith("[") and value.endswith("]"):
                items = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
                result[key] = items
            else:
                result[key] = value.strip("\"'")
            current_key = key

    if in_list and current_key:
        result[current_key] = list_items

    return result
