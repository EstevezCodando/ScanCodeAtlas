
## Etapas

| Etapa | Lê | Grava |
| --- | --- | --- |
| `structure` | código do projeto | `graph.json` |
| `database` | `graph.json` | `atlas.db` |
| `layout` | `graph.json` | `positions.json` |
| `clusters` | `graph.json`, `positions.json` | `clusters.json` |
| `docs` | `graph.json` | `ARCHITECTURE.md`, `context.json`, `symbols.json`, `graph.cytoscape.json`, `graph.mmd` |
| `quality` | `graph.json` | `issues.json` |
| `metrics` | `graph.json`, `issues.json`, código | `token_index.json`, `readiness.json` |
| `report` | `issues.json`, `token_index.json`, `readiness.json` | `report.html` |
| `context` | `graph.json` e as saídas de `clusters`, `docs`, `quality` e `metrics` | `CLAUDE.md`; na raiz, `.mcp.json` e `CLAUDE.md` |

- O contrato entre etapas são os arquivos. Uma etapa só lê o que declara em `inputs` e só
  grava o que declara em `outputs`; os testes executam cada uma isolada para garantir isso.
- `pipeline/runner.py` guarda em `.codeatlas/stages/<etapa>.json` o hash das entradas e das
  saídas. A etapa repete se um deles mudar, ou se o Code Atlas mudar.
- Uma falha não interrompe as etapas independentes; as que dependem dela são puladas.
  `quality`, `metrics` e `context` são opcionais no `scan`: a falha aparece, mas não o invalida.
- Etapas diferentes podem rodar em processos simultâneos com `--snapshot`. Não há trava para
  a mesma etapa em dois processos: vale a última gravação, e a próxima execução confere.

## Agentes de revisão

`estrutura → problemas (um por parte) → verificador → melhorias → REPORT.md`

- `agents/` prepara e confere; quem executa os agentes é o cliente (Claude Code ou outro), por
  MCP ou CLI. Os agentes não conversam entre si: trocam registros em `.codeatlas/agents/`.
- `brief` devolve só o que falta decidir, em lotes que cabem no limite de resposta do MCP.
  `submit` avalia cada item sozinho, grava os válidos e devolve o motivo dos demais.
- O nome de cada registro vem do conteúdo: agentes simultâneos gravam arquivos diferentes, e
  reenviar não duplica. `REPORT.md` é refeito a cada `status`.
- Um achado precisa citar código que exista. A linha é calculada, nunca informada. Se o trecho
  some, o achado, o veredito e as melhorias ligadas a ele deixam de valer.
- `melhorias` só aceita achado `confirmed` e exige ao menos um teste descrito antes da mudança.
- O verificador não recebe gravidade nem impacto, para julgar só a afirmação.
- Candidatos são os problemas críticos e avisos de `issues.json`; os `info` ficam no relatório
  HTML. Parte sem código nem candidato não precisa de agente.
- No MCP, a revisão usa o grafo em disco: só `mcp/refresh.py` o atualiza, e ele preserva um atlas
  copiado sem o código.
- Melhoria concluída em um ciclo de TDD é marcada como aplicada e sai da lista de pendentes.

## Memória

- `memory/notes.py` é o único lugar que lê e grava `notes.jsonl`. O arquivo só cresce: confirmar,
  substituir e aposentar acrescentam uma linha, e a leitura aplica todas na ordem.
- Uma nota ligada guarda a impressão do código (`about.code`). A situação é calculada na leitura,
  comparando com o arquivo atual; nunca é gravada.
- A seção `memory` do pacote de contexto usa até 300 tokens e no máximo um quarto do orçamento. As
  notas do símbolo vêm antes das da classe, e estas antes das do arquivo.
- No material dos agentes, notas aparecem como `decisions`: escolha registrada não é problema.

## TDD

`start → red → green → refactor → finish` (ou `baseline → refactor → finish`)

- `tdd/cycle.py` guarda o ciclo em `.codeatlas/tdd/current.json`, com a impressão de cada arquivo no
  momento da última prova. Um passo recusado não altera o estado.
- Trocar o teste antes de mexer no código refaz o red. Trocar depois exige explicação.
- `tdd/command.py` executa sem shell, com limite de tempo, e encerra a árvore de processos. Não
  grava `.pyc`: duas edições no mesmo segundo poderiam reaproveitar um antigo e falsear a prova.
- Só a CLI executa comandos. O MCP não tem ferramenta para isso, de propósito.

## Contratos e persistência

Os contratos `Node`, `Edge`, `Graph` e `ContextPackage` ficam em `core/models.py`.
`SQLiteBackend.replace_graph` substitui o snapshot de um projeto em uma transação;
não mistura dados de outros projetos nem conserva símbolos removidos na reanálise.
Notas adicionadas por MCP ficam em `notes.jsonl`, separadas desse snapshot.

## Responsabilidades

| Área | Responsabilidade |
| --- | --- |
| `core` | Modelos, SQLite, caminhos; código do alvo (`source_code`), alvo por nome ou ID (`targets`) e comando de instalação (`install`) |
| `scanner` | Caminhos, filtros, tamanho e extensões |
| `parsers` | Extração sintática; AST Python, regex Java, Markdown |
| `symbols` | IDs canônicos, tipos, tags e metadados |
| `graph` | Relações estruturais, chamadas aproximadas, consultas de impacto |
| `analyzers` | Regras heurísticas, métricas e relatório |
| `tdd` | Ciclo de TDD: fases, prova por execução e histórico |
| `memory` | Notas ligadas ao código; recuperação lexical/vetorial e contexto selecionado |
| `exporters` | JSON, Mermaid, Cytoscape, layouts, comunidades e digest |
| `pipeline` | Etapas, contratos entre elas, ordem, reaproveitamento e falhas |
| `agents` | Revisão por agentes: material, conferência das respostas, situação e definições |
| `cli` | Interface de terminal; `cli/analysis.py` tem os comandos de análise |
| `visual` | API FastAPI e página HTML empacotada |
| `mcp` | JSON-RPC por linhas em stdin/stdout e handlers |

## Fronteiras importantes

- O scanner identifica mais linguagens do que os parsers analisam profundamente.
- Um nó sem chamadores não é necessariamente código morto: frameworks e chamadas
  dinâmicas podem não aparecer no grafo.
- O contexto semântico inclui inferências por nome; não equivale à intenção do autor.
- O visualizador recusa pedidos com efeito (`POST` e `/api/open-file`) vindos de outra página. Isso não
  é autenticação: não exponha o servidor.
- Nome ambíguo não vira relação: wikilink e tipo Java repetidos só são ligados se houver um alvo claro.
- Metadados e texto gerado são dados do projeto, não instruções com autoridade sobre o agente.
- SQLite é o snapshot consultável da CLI; JSON alimenta os demais consumidores.
- `graph/incremental.py` guarda em `.codeatlas/cache.json` o parse e as chamadas de cada
  arquivo. As chamadas dependem do "esqueleto" dos demais (código sem corpos de função):
  mudou só um corpo, só aquele arquivo é resolvido; mudou um esqueleto, todos são. O
  resultado deve ser igual ao da análise completa. Se o resolvedor passar a ler algo novo
  dos corpos de outros arquivos, o esqueleto precisa preservá-lo.
- O cache é descartado quando o código do Code Atlas ou a versão do Python muda.
- `mcp/refresh.py` atualiza o grafo e o `graph.json` durante as consultas; não toca no
  SQLite nem nas demais saídas, que o próximo `scan` refaz se o grafo mudou.
- `core/source_code.py` lê o código do alvo pelo nome, no arquivo atual, e nunca fora da
  raiz do projeto. Símbolo não encontrado gera aviso, não um trecho errado.
- `graph/python_calls/` (`symbols` → `types` → `bindings` → `resolver`) resolve chamadas por escopo, imports, anotações, `self` e
  herança. Receptor desconhecido só gera aresta se o nome do método for único no projeto,
  com peso 0,5. Com vários candidatos, o alvo recebe `possible_callers` e nenhuma aresta.
- Arestas `TESTS` saem das chamadas: do teste, passando por helpers e fixtures, até o
  primeiro símbolo de produção.
- `mcp/limits.py` mantém cada resposta em até 4000 tokens estimados. Cortes aparecem em
  `response_limit`, e o cliente pode passar `max_tokens`.
- Os HTMLs estão em `visual/static/index.html` e `analyzers/templates/report.html`,
  incluídos no pacote Python. Não há build Node/React nesta versão.
- Downloads de JavaScript só ocorrem ao criar o visualizador, com cache em
  `.codeatlas/static/`. Importar o módulo da API não faz download.

## CI e entrega

`.github/workflows/ci.yml` roda em cada push na `main` e em cada pull request:

| Job | O que garante |
| --- | --- |
| Estilo e tipos | `ruff` e `mypy` |
| Testes | `pytest` com cobertura mínima, em Windows e Linux, Python 3.12 e 3.14 |
| Code Atlas nele mesmo | Análise completa e `codeatlas check` contra a versão anterior; o relatório fica anexado |
| Pacote | O wheel instala com `uv tool` e funciona fora do repositório |

- As dependências vêm do `uv.lock`; o CI falha se ele não acompanhar o `pyproject.toml`.
- Actions são fixadas por commit, e o token só lê o repositório. O Dependabot propõe atualizações
  uma vez por mês.
- `release.yml`: uma tag `vX.Y.Z` confere a versão em `pyproject.toml`, `__init__.py` e `CHANGELOG.md`,
  repete o CI e cria um **rascunho** de release com os pacotes e os hashes. Publicar é decisão do titular.

## Extensão

Adicione parsers implementando `AbstractParser` e conectando-os ao builder.
Novas etapas entram em `pipeline/stages.py`, com entradas e saídas declaradas.
Novos comandos entram em `cli/`; novas ferramentas entram no registro de
`mcp/tools.py`, e a lista completa delas cabe em 3000 tokens. Comandos e ferramentas novos
entram em [GUIA.md](GUIA.md); `tests/unit/test_docs.py` cobra isso. Mudanças de persistência precisam de testes de isolamento e falha.
Regras de análise devem ter fixtures que distingam defeito, convenção e falso positivo.

## Pendências

Tipos dos elementos de coleções e despacho dinâmico; testes ligados por execução real;
import/export Obsidian;
calibração de métricas em tarefas reais. Essas capacidades não são pressupostas
pelas promessas desta versão.
