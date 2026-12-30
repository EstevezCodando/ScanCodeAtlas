"""Encontra no mapa o símbolo ou arquivo que alguém citou por ID, nome ou caminho."""

from __future__ import annotations

from collections.abc import Mapping

from codeatlas.core.models import Node, NodeType

_SYMBOLS = (NodeType.FUNCTION, NodeType.METHOD, NodeType.CLASS, NodeType.CONTRACT)


def find_targets(nodes: Mapping[str, Node], text: str) -> list[str]:
    """IDs de símbolo, ou caminho de arquivo, que o texto pode indicar.

    ID e caminho são exatos. Nome simples (``total``) ou com a classe (``Cart.total``) pode
    ter vários donos, e aí todos são devolvidos.
    """
    path = text.replace("\\", "/").removeprefix("./").removeprefix("file:")
    if f"file:{path}" in nodes:
        return [path]
    if text in nodes:
        return [text]
    return [
        node.id
        for node in nodes.values()
        if node.type in _SYMBOLS and (node.label == text or node.id.endswith(f".{text}"))
    ]
