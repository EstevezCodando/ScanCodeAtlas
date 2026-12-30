# Code Atlas

**Um mapa local do código para compreender projetos, investigar mudanças e fornecer contexto a agentes de IA.**

Autor e titular: **J. Estevez Alvarez** · Versão **0.2.0**, com mudanças
[ainda não lançadas](CHANGELOG.md) · [Repositório oficial](https://github.com/EstevezCodando/ScanCodeAtlas)

O Code Atlas lê o projeto e monta um grafo de arquivos, classes, funções, chamadas, testes e notas.
Você explora esse mapa no navegador ou no terminal, e um agente de IA o consulta por MCP em vez de
reler arquivos inteiros.

O programa **analisa e recomenda**. Ele não altera o seu código, não chama modelos de IA e não
certifica que uma mudança é segura.

## O que ele faz

| Objetivo | Como |
| --- | --- |
| Gastar menos tokens | Pacote de contexto com o código do alvo, chamadores, impactos e testes, dentro de um orçamento; respostas MCP limitadas a cerca de 4000 tokens |
| Dar contexto atual | Só o que mudou é relido, e o servidor MCP acompanha as edições |
| Lembrar decisões | Notas ligadas ao código voltam sozinhas e avisam quando ele muda |
| Encontrar problemas | Análise estática e revisão por agentes, em que cada achado cita o código e é conferido por outro agente |
| Desenvolver com teste | TDD guiado, com prova de que o teste falha antes e passa depois |
| Entender o projeto | Visualizador, relatório de qualidade, impacto de mudanças e documentação gerada |

Python é analisado em profundidade; Java, por heurísticas; Markdown, como notas com wikilinks.

## Instalação

Use o [uv](https://docs.astral.sh/uv/getting-started/installation/). Na pasta do repositório:

```console
uv tool install --editable .
codeatlas --version
```

O comando `codeatlas` passa a funcionar em qualquer pasta, sem ativar ambiente. É ele que o
`.mcp.json` chama para iniciar o servidor MCP. Requer Python 3.12 ou superior; se faltar, o uv baixa.

- Para a busca vetorial, use `".[semantic]"` e execute `codeatlas embed .`;
  sem esse extra, a busca funciona em modo BM25. Para trocar os extras, repita o comando.
- Com `--editable`, o comando acompanha o código do repositório. Sem ele, instala uma cópia.
- `codeatlas` não encontrado: execute `uv tool update-shell` e abra outro terminal.

A `.venv` serve só para desenvolver o Code Atlas; veja [Qualidade e autoanálise](#qualidade-e-autoanálise).

Detalhes e solução de problemas em [docs/INSTALACAO.md](docs/INSTALACAO.md).

## Primeiro uso

Na pasta do projeto a analisar:

```console
codeatlas analyze .
```

O visualizador abre em `http://127.0.0.1:3000`. Para só gerar os arquivos, acrescente
`--no-serve --no-open`. Depois de mudanças no código, `codeatlas scan .` refaz só o necessário.

Os resultados ficam em `.codeatlas/`, uma pasta local que não deve ser versionada. A análise também
configura o `.mcp.json`: preserva os outros servidores e não toca em um arquivo inválido. Um
`CLAUDE.md` existente é preservado; para usar o resumo gerado, inclua nele `@.codeatlas/CLAUDE.md`.

## Uso com o Claude Code

```console
codeatlas agents install --path .
```

Reinicie a sessão do Claude Code. O agente passa a consultar o mapa, e você ganha dois comandos:

- `/codeatlas-revisar <parte>`: agentes leem a estrutura, apontam problemas, conferem cada um e
  propõem melhorias. Nada é alterado.
- `/codeatlas-tdd <pedido ou ID da melhoria>`: conduz a mudança por testes.

A revisão usa um agente por módulo e tem custo relevante em projeto grande; comece por uma parte.

No terminal:

```console
codeatlas query login
codeatlas memory add "O total ignora o frete: ele é cobrado na entrega." --about Cart.total
codeatlas memory list --stale
codeatlas tdd start "Desconto em porcentagem" --target discount
```

O [guia de uso](docs/GUIA.md) traz todos os comandos, as ferramentas MCP e as regras de cada recurso.

## Limitações que importam

- Chamadas Python são resolvidas por imports, tipos anotados e herança. Chamadas
  dinâmicas e objetos sem tipo conhecido podem ficar sem relação ou ter peso menor. Java não usa um compilador para resolver tipos.
- TypeScript, JavaScript e Kotlin são reconhecidos pelo scanner, mas não possuem
  extração estrutural profunda nesta versão.
- `scan --watch`, `brain import` e `brain export` são interfaces ainda não implementadas.
- Relações de teste no grafo e proporções de testes não equivalem à cobertura executada.
- Os scores de prontidão e dívida são heurísticas, não provas de produtividade ou segurança.
- A estimativa de tokens usa caracteres/4. O orçamento não é a tokenização exata de um modelo.
- Dos arquivos de ignore, são lidos o `.gitignore` da raiz e `.codeatlas/.codeatlas-ignore`; um
  `.gitignore` em subpasta não é considerado.
- O processamento estrutural é local. Instalação, primeiro download dos scripts do
  visualizador e do modelo de embeddings podem exigir internet. Depois, os recursos
  em cache podem ser reutilizados. O programa não envia o repositório a uma API de LLM.
- Não há otimização automática em ciclo fechado nem análise de dependências entre repositórios.

## Organização

```text
src/codeatlas/
  core/          modelos, persistência, leitura do código e utilitários
  scanner/       descoberta e filtros de arquivos
  parsers/       Python, Java e Markdown
  symbols/       conversão de símbolos para nós
  graph/         construção do grafo e consultas
  analyzers/     qualidade, prontidão, tokens e template de relatório
  memory/        notas ligadas ao código, busca e montagem de contexto
  exporters/     formatos e integração para agentes
  mcp/           protocolo e ferramentas
  pipeline/      etapas da análise, contratos e executor
  cli/           comandos
  visual/        API e interface em static/index.html
  agents/        revisão por agentes: material, conferência, situação e relatório
  tdd/           ciclo de TDD guiado
  brain/         namespace reservado; import/export pendentes
tests/           testes unitários, integração e fixtures
docs/            guia de uso, instalação, arquitetura, tecnologias
.github/         CI e formulário de aviso de modificação
```

## Qualidade e autoanálise

Ambiente de desenvolvimento, na pasta do repositório:

```powershell
uv sync --extra dev
.venv\Scripts\Activate.ps1
```

Em Linux/macOS, ative com `source .venv/bin/activate`. Com o ambiente ativo:

```console
ruff check src tests
ruff format --check src tests
mypy
pytest --cov=codeatlas --cov-report=term-missing
codeatlas analyze . --no-serve --no-open
python -m build
```

O CI repete essas verificações em Windows e Linux, exige cobertura mínima de 70% e roda o Code Atlas
sobre ele mesmo: um problema crítico novo reprova. Detalhes em
[ARQUITETURA.md](docs/ARQUITETURA.md#ci-e-entrega). A autoanálise gera sugestões para revisão humana;
não apague funções apenas porque foram classificadas como possíveis órfãs.

## Documentação e licença

- [Guia de uso](docs/GUIA.md): comandos, MCP, agentes, memória e TDD
- [Instalação e operação](docs/INSTALACAO.md)
- [Arquitetura](docs/ARQUITETURA.md)
- [Tecnologias e limites](docs/TECNOLOGIAS.md)
- [Histórico de mudanças](CHANGELOG.md)
- [Contribuições e comunicação de alterações](CONTRIBUTING.md)

Copyright © 2026 **J. Estevez Alvarez**.
**Uso pessoal e modificações são permitidos com aviso obrigatório ao titular.
Redistribuição e uso comercial exigem autorização prévia por escrito.**
Leia a [licença completa](LICENSE) e os [avisos de terceiros e versões anteriores](NOTICE.md).
Disponibilidade do fonte não equivale a licença open source irrestrita.
