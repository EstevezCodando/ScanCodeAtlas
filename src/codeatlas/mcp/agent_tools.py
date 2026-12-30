"""Ferramentas MCP usadas pelos agentes de revisão (``codeatlas.agents``)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from codeatlas.agents import Review
    from codeatlas.mcp.tools import AtlasState


def _answer(state: AtlasState, action: Callable[[Review], dict[str, Any]]) -> dict[str, Any]:
    from codeatlas.agents import Review, ReviewError
    from codeatlas.pipeline import Context

    try:
        # O grafo já foi atualizado por mcp/refresh.py, que preserva atlas sem o código.
        review = Review(Context(state.atlas_dir, state.graph.project_id), snapshot=True)
        return {"ok": True, **action(review)}
    except ReviewError as exc:
        return {"ok": False, "error": str(exc)}


def _tool_agent_status(state: AtlasState, params: dict[str, Any]) -> dict[str, Any]:
    from codeatlas.agents import status

    return _answer(state, status)


def _tool_agent_brief(state: AtlasState, params: dict[str, Any]) -> dict[str, Any]:
    from codeatlas.agents import brief

    role, part = str(params.get("role", "")), params.get("part") or None
    return _answer(state, lambda review: brief(review, role, part))


def _tool_agent_submit(state: AtlasState, params: dict[str, Any]) -> dict[str, Any]:
    from codeatlas.agents import submit

    result = params.get("result")
    if isinstance(result, str):  # alguns clientes mandam o objeto como texto
        try:
            result = json.loads(result)
        except ValueError as exc:
            return {"ok": False, "error": f"result: JSON inválido ({exc})"}
    return _answer(state, lambda review: submit(review, str(params.get("role", "")), result))


_ROLE = {"type": "string", "description": "estrutura | problemas | verificador | melhorias"}

AGENT_TOOLS: dict[str, dict[str, Any]] = {
    "atlas_agent_status": {
        "description": "Revisao por agentes: situacao e proximo agente.",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": _tool_agent_status,
    },
    "atlas_agent_brief": {
        "description": "Revisao por agentes: material e formato da resposta.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": _ROLE,
                "part": {"type": "string", "description": "Parte do projeto"},
            },
            "required": ["role"],
        },
        "handler": _tool_agent_brief,
    },
    "atlas_agent_submit": {
        "description": "Revisao por agentes: confere e grava a resposta de um agente.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": _ROLE,
                "result": {"type": "object"},
            },
            "required": ["role", "result"],
        },
        "handler": _tool_agent_submit,
    },
}
