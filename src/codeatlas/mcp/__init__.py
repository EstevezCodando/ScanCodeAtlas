"""
codeatlas.mcp — servidor MCP para integração com agentes de IA.

Expõe o grafo de conhecimento do Code Atlas via protocolo MCP (JSON-RPC 2.0
sobre stdin/stdout), compatível com Claude Desktop, Claude Code e qualquer
cliente MCP.

Para iniciar:
    codeatlas mcp serve /caminho/projeto
    codeatlas-mcp --project /caminho/projeto

16 ferramentas disponíveis:
    atlas_status, atlas_list_nodes, atlas_get_node, atlas_get_file,
    atlas_search, atlas_find_similar, atlas_get_context,
    atlas_find_callers, atlas_find_callees, atlas_find_dependents,
    atlas_get_subgraph, atlas_impact_analysis, atlas_quality_issues,
    atlas_get_clusters, atlas_get_wiki, atlas_memory_store
"""
