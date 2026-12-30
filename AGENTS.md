# Trabalho no Code Atlas

Titular: J. Estevez Alvarez. Repositório: https://github.com/EstevezCodando/ScanCodeAtlas.
Respeite LICENSE e NOTICE.md; não reintroduza MIT como licença do projeto.

- Leia README.md, docs/GUIA.md e docs/ARQUITETURA.md. Diferencie implementação, heurística e planejamento.
- Preserve dados locais em `.codeatlas/` e configurações existentes do usuário.
- Nunca remova código apenas porque um grafo estático não encontrou chamadores.
- Testes de regressão são necessários para mudanças de comportamento; documentos não substituem evidências.
- Ambiente de desenvolvimento: `uv sync --extra dev`; use os executáveis da `.venv`.
- Rode `ruff check src tests`, `ruff format --check src tests`,
  `mypy` e `pytest`. O CI repete isso e reprova problema crítico novo (`codeatlas check`).
- Para autoanálise: `codeatlas analyze . --no-serve --no-open`.
- Não versione `.codeatlas/`, `.mcp.json`, caches, ambientes virtuais ou segredos.
- Fonte em `src/codeatlas/`; recursos HTML pertencem ao pacote; testes em `tests/`.
- Mudou dependência no pyproject.toml: rode `uv lock` e versione o `uv.lock`.
- Atualize a documentação quando mudar comandos, dependências ou limites de análise. Comando ou
  ferramenta MCP nova entra em docs/GUIA.md, e a mudança em CHANGELOG.md.
- Não publique, envie mensagens ou faça push sem instrução do titular.
