"""
Servidor MCP do Code Atlas — protocolo JSON-RPC 2.0 sobre stdin/stdout.

Compatível com:
  - Claude Desktop (configuracao em claude_desktop_config.json)
  - Claude Code (configuracao em .claude/mcp.json ou settings.json)
  - Qualquer cliente MCP compatível com a especificação 2025-06-18

Uso:
    codeatlas mcp serve /caminho/projeto
    codeatlas mcp serve /caminho/projeto --port 3001  # modo HTTP (futuro)

Protocolo:
    Uma linha JSON por requisição (NDJSON sobre stdin).
    Uma linha JSON por resposta (stdout).
    Erros de protocolo → stderr (não interrompe o servidor).

Métodos suportados:
    initialize          — handshake MCP, negocia versão
    ping                — health check
    tools/list          — lista as ferramentas (codigo + documentos)
    tools/call          — executa uma ferramenta
    notifications/      — ignorados silenciosamente
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

# Versões do protocolo MCP suportadas (mais nova primeiro)
_SUPPORTED_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]
_SERVER_VERSION = "1.0.0"
_SERVER_NAME = "codeatlas-mcp"


# ---------------------------------------------------------------------------
# Carregamento do grafo e estado
# ---------------------------------------------------------------------------


def _load_notes_into(nodes: dict, atlas_dir: Path) -> None:
    """Insere no grafo as notas ativas da memória."""
    from codeatlas.memory.notes import read_notes

    for note in read_notes(atlas_dir).values():
        if not note.retired:
            nodes.setdefault(note.id, note.to_node())


def _load_state(atlas_dir: Path):
    """
    Carrega o grafo do atlas e inicializa AtlasState.
    Lê graph.json (rápido, sem SQLite).
    """
    from codeatlas.graph.queries import GraphQueries
    from codeatlas.mcp.tools import AtlasState
    from codeatlas.pipeline.contracts import load_graph

    graph_json = atlas_dir / "graph.json"
    if not graph_json.exists():
        raise FileNotFoundError(
            f"graph.json nao encontrado em {atlas_dir}. Execute 'codeatlas scan <path>' primeiro."
        )

    graph = load_graph(atlas_dir, strict=False)
    _load_notes_into(graph.nodes, atlas_dir)

    return AtlasState(
        atlas_dir=atlas_dir,
        graph=graph,
        queries=GraphQueries(graph),
    )


# ---------------------------------------------------------------------------
# Protocolo JSON-RPC 2.0
# ---------------------------------------------------------------------------


def _make_response(req_id: Any, result: Any) -> dict:
    """Monta envelope JSON-RPC 2.0 de sucesso com id e result."""
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _make_error(req_id: Any, code: int, message: str) -> dict:
    """Monta envelope JSON-RPC 2.0 de erro com código e mensagem."""
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_initialize(req_id: Any, params: dict) -> dict:
    """Processa o handshake MCP: negocia versão do protocolo e retorna serverInfo."""
    client_version = params.get("protocolVersion", "")
    # Negocia a versão mais recente suportada por ambos
    negotiated = client_version if client_version in _SUPPORTED_VERSIONS else _SUPPORTED_VERSIONS[0]

    return _make_response(
        req_id,
        {
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": {
                "name": _SERVER_NAME,
                "version": _SERVER_VERSION,
            },
        },
    )


def _handle_tools_list(req_id: Any) -> dict:
    """Responde tools/list com o schema das ferramentas do Code Atlas."""
    from codeatlas.mcp.tools import get_tools_list

    return _make_response(req_id, {"tools": get_tools_list()})


def _handle_tools_call(req_id: Any, params: dict, state) -> dict:
    """Despacha tools/call para o handler correto e formata a resposta MCP."""
    from codeatlas.mcp.limits import to_json
    from codeatlas.mcp.tools import call_tool

    tool_name = params.get("name", "")
    tool_input = params.get("arguments", params.get("input", {})) or {}

    result = call_tool(state, tool_name, tool_input)

    # MCP espera content como lista de {type, text}
    text = to_json(result)
    return _make_response(
        req_id,
        {
            "content": [{"type": "text", "text": text}],
            "isError": not result.get("ok", True),
        },
    )


def _handle_request(request: dict, state) -> Optional[dict]:
    """
    Despacha uma requisição JSON-RPC 2.0.
    Retorna None para notifications (sem id).
    """
    req_id = request.get("id")
    method = request.get("method", "")
    params = request.get("params") or {}

    # Notifications (sem id) — ignorar silenciosamente
    if req_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        return _handle_initialize(req_id, params)

    if method == "ping":
        return _make_response(req_id, {})

    if method == "tools/list":
        return _handle_tools_list(req_id)

    if method == "tools/call":
        return _handle_tools_call(req_id, params, state)

    # Método desconhecido
    if req_id is not None:
        return _make_error(req_id, -32601, f"Metodo nao encontrado: {method!r}")
    return None


# ---------------------------------------------------------------------------
# Loop principal stdin/stdout
# ---------------------------------------------------------------------------


def run_server(atlas_dir: Path) -> None:
    """
    Inicia o servidor MCP sobre stdin/stdout.
    Lê linhas JSON, processa, escreve respostas JSON.
    """
    # O protocolo é UTF-8; no Windows, o padrão da entrada e da saída é outro.
    # (Ignorado em ambientes de teste / StringIO.)
    try:
        sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)  # type: ignore[union-attr]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except AttributeError:
        pass  # CliRunner / StringIO não suporta reconfigure

    # Carrega estado
    try:
        state = _load_state(atlas_dir)
    except FileNotFoundError as e:
        # Envia erro no formato MCP e encerra
        print(
            json.dumps(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": str(e)}}
            ),
            flush=True,
        )
        sys.exit(1)

    _stderr(
        f"[codeatlas-mcp] Projeto: {state.graph.name} "
        f"({len(state.graph.nodes)} nos, {len(state.graph.edges)} arestas)"
    )
    _stderr(f"[codeatlas-mcp] Atlas: {atlas_dir}")
    _stderr("[codeatlas-mcp] Aguardando requisicoes...")

    # Loop de leitura
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            request = json.loads(line)
        except json.JSONDecodeError as e:
            # Parse error — responde com error padrão JSON-RPC
            resp = _make_error(None, -32700, f"Parse error: {e}")
            print(json.dumps(resp), flush=True)
            continue

        try:
            response = _handle_request(request, state)
            if response is not None:
                print(json.dumps(response, ensure_ascii=False), flush=True)
        except Exception as e:
            req_id = request.get("id")
            resp = _make_error(req_id, -32603, f"Erro interno: {type(e).__name__}: {e}")
            print(json.dumps(resp), flush=True)
            _stderr(f"[codeatlas-mcp] ERRO: {e}")


def _stderr(msg: str) -> None:
    """Escreve no stderr sem interferir com o protocolo MCP."""
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Entrypoint direto (usado por codeatlas-mcp script)
# ---------------------------------------------------------------------------


def main() -> None:
    """
    Entrypoint do script `codeatlas-mcp`.
    Uso: codeatlas-mcp [atlas_dir]
         codeatlas-mcp --project /caminho/projeto
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Code Atlas MCP Server — expõe o grafo de conhecimento para agentes de IA."
    )
    parser.add_argument(
        "atlas_dir",
        nargs="?",
        default=None,
        help="Diretório .codeatlas/ (default: <cwd>/.codeatlas)",
    )
    parser.add_argument(
        "--project",
        "-p",
        default=None,
        help="Diretório do projeto (equivale a <project>/.codeatlas)",
    )
    args = parser.parse_args()

    if args.project:
        atlas_dir = Path(args.project).resolve() / ".codeatlas"
    elif args.atlas_dir:
        atlas_dir = Path(args.atlas_dir).resolve()
        # Se o caminho passado é a raiz do projeto (não .codeatlas/)
        if (
            not (atlas_dir / "graph.json").exists()
            and (atlas_dir / ".codeatlas" / "graph.json").exists()
        ):
            atlas_dir = atlas_dir / ".codeatlas"
    else:
        atlas_dir = Path.cwd() / ".codeatlas"

    run_server(atlas_dir)
