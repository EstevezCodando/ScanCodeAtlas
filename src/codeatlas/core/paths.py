"""Path helpers shared by reports and exporters."""

from typing import Any


def node_file_path(node: dict[str, Any]) -> str:
    """Return a graph node's file path with portable separators."""
    return (node.get("file_path") or "").replace(chr(92), "/")
