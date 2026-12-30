"""Confere trechos citados por agentes contra o código como ele está agora."""

from __future__ import annotations

import re
from bisect import bisect_right


def find_quote(source: str, quote: str, line: int | None = None) -> tuple[int, int] | None:
    """Primeira e última linha do trecho, ou None. Ignora diferenças de espaço e indentação.

    Se o trecho se repete, vale o mais próximo de ``line``.
    """
    wanted = " ".join(quote.split())
    if not wanted:
        return None
    starts, lines, words, size = [], [], [], 0
    for number, text in enumerate(source.splitlines(), 1):
        for word in text.split():
            starts.append(size)
            lines.append(number)
            words.append(word)
            size += len(word) + 1
    found = [
        (
            lines[bisect_right(starts, match.start()) - 1],
            lines[bisect_right(starts, match.start() + len(wanted) - 1) - 1],
        )
        for match in re.finditer(re.escape(wanted), " ".join(words))
    ]
    if not found:
        return None
    return min(found, key=lambda place: abs(place[0] - (line or 0)))
