# Instalação e operação

## Para usar

Com o [uv](https://docs.astral.sh/uv/getting-started/installation/), na raiz do repositório:

```console
uv tool install --editable .
codeatlas --version
```

O comando `codeatlas` funciona em qualquer pasta, em um ambiente próprio que o uv mantém. Requer
Python 3.12+; se faltar, o uv baixa.

| Extra | Para que serve |
| --- | --- |
| `semantic` | Busca vetorial, com `codeatlas embed .`; o modelo pode precisar de download. Sem ele, a busca usa BM25 |

- Para mudar os extras, repita o comando com a lista completa, como `".[semantic]"`. Instalar
  pacotes com `pip` não tem efeito nesse ambiente.
- Com `--editable`, o comando usa o código da pasta, na branch em que ela estiver. Depois de um
  `git pull` que mude dependências, repita o comando.
- Para remover: `uv tool uninstall codeatlas`.

Em cada projeto a analisar:

```console
codeatlas analyze . --no-serve --no-open
codeatlas agents install --path .
codeatlas serve . --port 3000
```

`analyze` também configura o `.mcp.json`. Reinicie a sessão do Claude Code depois.
Os demais comandos estão no [guia de uso](GUIA.md).

## Para desenvolver o Code Atlas

A `.venv` serve só para isto: testes, lint e build.

```powershell
uv sync --extra dev
.venv\Scripts\python.exe -m pytest
```

Em Linux/macOS, os executáveis ficam em `.venv/bin/`.

## Saídas e atualização

O atlas é gravado em `.codeatlas/` na pasta analisada. O visualizador serve em
`127.0.0.1` por padrão. O primeiro uso obtém Sigma.js e Graphology, armazenados em
`.codeatlas/static/`. Se a rede estiver indisponível e não houver cache, as rotas de
dados continuam disponíveis, mas o grafo visual depende desses arquivos.

Após mudanças no código, execute novamente `codeatlas analyze . --no-serve --no-open`.
O servidor MCP acompanha as edições sozinho; reinicie-o só depois de atualizar o Code Atlas.
O botão de reanálise no
visualizador atualiza seus dados. `report` sozinho pode usar um snapshot anterior.

Não apague `.codeatlas/notes.jsonl` sem backup: contém notas gravadas pelo usuário.
O restante dos artefatos de análise pode ser reconstruído a partir do projeto.

## Solução de problemas

- `codeatlas` não encontrado: execute `uv tool update-shell` e abra outro terminal. Confira com
  `uv tool list`.
- O servidor MCP não inicia no Claude Code: o `.mcp.json` chama `codeatlas`, que precisa estar no
  PATH. Uma instalação só na `.venv` não basta.
- Configuração MCP inválida: corrija o JSON; o exportador preserva o arquivo original.
- Erro de diretório temporário nos testes: use `pytest --basetemp=<pasta-nova-gravável>`.
  O pytest gerencia e limpa essa pasta; nunca aponte para uma pasta com dados úteis.
- Dependências de embeddings incompatíveis: mantenha a instalação básica e BM25,
  ou use um ambiente compatível com o extra `semantic`.
- Porta ocupada: use `codeatlas serve . --port 3001`.

Confira a licença antes de usar ou modificar; uso comercial e redistribuição
dependem de autorização do titular.
