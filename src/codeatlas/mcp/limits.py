"""
Limite de tamanho das respostas MCP.

Toda resposta entra inteira no contexto do agente. Aqui ela é medida e, se passar do
teto, as maiores listas ou textos são cortados, sempre dizendo o que ficou de fora.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Iterator

from codeatlas.analyzers.token_index import CHARS_PER_TOKEN, estimate_tokens

DEFAULT_MAX_TOKENS = 4000
_NOTICE_TOKENS = 150  # reserva para o aviso de corte
_MIN_TEXT_CHARS = 200  # textos curtos não são cortados


def to_json(data: Any) -> str:
    """JSON compacto: a indentação custa tokens e não ajuda o agente."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def parse_max_tokens(value: Any) -> int:
    """Teto pedido pelo cliente, ou o padrão quando o valor não serve."""
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_MAX_TOKENS
    return limit if limit > 0 else DEFAULT_MAX_TOKENS


def limit_response(result: dict, max_tokens: int = DEFAULT_MAX_TOKENS) -> dict:
    """Devolve a resposta dentro do teto, com ``response_limit`` descrevendo os cortes."""
    if estimate_tokens(to_json(result)) <= max_tokens:
        return result

    result = copy.deepcopy(result)
    target_chars = max(0, max_tokens - _NOTICE_TOKENS) * CHARS_PER_TOKEN
    totals: dict[str, int] = {}
    sizes: dict[str, int] = {}
    while (excess := len(to_json(result)) - target_chars) > 0:
        fields = [(len(to_json(v)), path, box, key) for path, box, key, v in _cuttable(result)]
        if not fields:
            break
        size, path, box, key = max(fields, key=lambda f: f[0])
        value = box[key]
        totals.setdefault(path, len(value))
        keep = min(len(value) - 1, int(len(value) * max(0, size - excess) / size))
        if isinstance(value, str):
            keep = max(keep, _MIN_TEXT_CHARS)
        box[key] = value[:keep]
        sizes[path] = keep

    if totals:
        result["response_limit"] = {
            "max_tokens": max_tokens,
            "cut": {p: {"returned": sizes[p], "total": totals[p]} for p in totals},
            "hint": "Refine a consulta ou passe max_tokens maior.",
        }
    return result


def _cuttable(box: dict, prefix: str = "") -> Iterator[tuple[str, dict, str, Any]]:
    """Listas e textos longos da resposta, inclusive dentro de objetos."""
    for key, value in box.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from _cuttable(value, f"{path}.")
        elif (isinstance(value, list) and value) or (
            isinstance(value, str) and len(value) > _MIN_TEXT_CHARS
        ):
            yield path, box, key, value
