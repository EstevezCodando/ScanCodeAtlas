# Guia de uso

Instale primeiro: [INSTALACAO.md](INSTALACAO.md).

- [Fluxo de trabalho](#fluxo-de-trabalho)
- [Comandos](#comandos)
- [Arquivos gerados](#arquivos-gerados)
- [Etapas da análise](#etapas-da-análise)
- [Uso no CI](#uso-no-ci)
- [Servidor MCP](#servidor-mcp)
- [Revisão por agentes](#revisão-por-agentes)
- [Memória ligada ao código](#memória-ligada-ao-código)
- [TDD guiado](#tdd-guiado)

## Fluxo de trabalho

1. **Mapear:** `codeatlas analyze . --no-serve --no-open` e `codeatlas agents install`. Reinicie a
   sessão do Claude Code.
2. **Entender:** o agente busca com `atlas_search` e pede `atlas_context_pack` do alvo, em vez de ler
   arquivos inteiros.
3. **Revisar:** `/codeatlas-revisar <parte>` encontra e confere problemas, e propõe melhorias.
4. **Mudar:** `/codeatlas-tdd <pedido ou ID da melhoria>` conduz teste, correção e refatoração.
5. **Lembrar:** grave a decisão com `--decision` no fim do ciclo, ou com `codeatlas memory add`.
6. **Atualizar:** `codeatlas scan .` depois de mudanças grandes.

## Comandos

Todos aceitam `--help`. Quando há `--path`, o padrão é a pasta atual.

### Análise e consulta

| Comando | Finalidade |
| --- | --- |
| `codeatlas analyze .` | Análise completa e visualizador; `--no-serve --no-open` só gera os arquivos |
| `codeatlas scan .` | Atualiza o grafo e as saídas, refazendo só o que mudou; `--full` refaz tudo |
| `codeatlas run` | Lista as etapas; `codeatlas run quality` executa uma e só o que ela precisa |
| `codeatlas serve . --port 3000` | Abre um atlas já gerado no navegador |
| `codeatlas report .` | Relatório HTML a partir do atlas; reanalise antes se o código mudou |
| `codeatlas check .` | Para o CI: código 1 se houver problema crítico; `--against <cópia>` conta só os novos |
| `codeatlas query login` | Busca textual; `--type` filtra e `--json` serve à automação |
| `codeatlas context "ID_DO_NO"` | Relações de um nó; copie o ID da busca |
| `codeatlas stats` | Contagens do projeto |
| `codeatlas projects` | Projetos gravados no atlas |
| `codeatlas embed .` | Busca vetorial, com o extra `semantic` |
| `codeatlas init . --name Nome` | Dá nome e descrição ao projeto |

### Agentes, memória e TDD

| Comando | Finalidade |
| --- | --- |
| `codeatlas claude-setup .` | Gera a configuração MCP e o contexto para o Claude Code |
| `codeatlas mcp serve .` | Inicia o servidor MCP por stdin/stdout |
| `codeatlas mcp config .` | Exibe a configuração de conexão |
| `codeatlas agents install` | Instala os agentes, `/codeatlas-revisar` e `/codeatlas-tdd` no Claude Code |
| `codeatlas agents status` | Andamento da revisão e próximo agente |
| `codeatlas agents brief <agente>` | Material de um agente, para outros clientes |
| `codeatlas agents submit <agente> resposta.json` | Confere e grava a resposta |
| `codeatlas memory add "texto" --about nome` | Grava uma decisão ligada ao código |
| `codeatlas memory list --stale` | Notas que o código deixou para trás; sem `--stale`, todas |
| `codeatlas memory confirm <id>` | A nota ainda vale para o código atual |
| `codeatlas memory retire <id> --reason "motivo"` | Tira a nota das consultas |
| `codeatlas tdd start "comportamento" --target nome` | Abre um ciclo |
| `codeatlas tdd check -- pytest ...` | Prova a fase atual e avança |
| `codeatlas tdd finish -- pytest` | Roda a suíte e encerra |
| `codeatlas tdd status` | Fase e próximo passo |
| `codeatlas tdd cancel` | Abandona o ciclo, sem mexer nos arquivos |

`codeatlas brain import` e `codeatlas brain export` existem na interface, mas ainda não fazem nada;
`scan --watch` também não.

## Arquivos gerados

| Em `.codeatlas/` | Conteúdo |
| --- | --- |
| `graph.json`, `atlas.db` | O mapa do código |
| `report.html`, `issues.json` | Relatório e problemas de qualidade |
| `ARCHITECTURE.md`, `CLAUDE.md` | Documentação gerada e resumo para agentes |
| `token_index.json`, `readiness.json` | Estimativa de tokens e indicadores |
| `notes.jsonl` | **Sua memória. Não é recriada pela análise: faça backup** |
| `agents/`, `tdd/` | Revisão por agentes e histórico de TDD |
| `docs/` | Documentos ingeridos |

Essa pasta é local e não deve ser versionada. A lista completa por etapa está em
[ARQUITETURA.md](ARQUITETURA.md#etapas).

## Etapas da análise

`structure` lê o código e grava o grafo. As demais trabalham sobre os arquivos já gravados em
`.codeatlas/`: `database`, `layout`, `clusters`, `docs`, `quality`, `metrics`, `report` e
`context`. `codeatlas run <etapa>` aceita várias etapas de uma vez e devolve código 1 se
alguma falhar.

Para dividir o trabalho entre processos, rode `structure` uma vez e as outras com
`--snapshot`: todas usam o mesmo grafo, mesmo que o código mude no meio.

```console
codeatlas run structure --path .
codeatlas run quality --path . --snapshot --json
codeatlas run clusters docs --path . --snapshot --json
```

`--json` informa situação, arquivos gerados, números, tempo e erro de cada etapa.

## Uso no CI

`codeatlas check` analisa o projeto e reprova (código 1) conforme a gravidade. Com `--against`, compara
com outra cópia do projeto, como a branch de destino, e só reprova o que é novo:

```console
git worktree add ../base origin/main
codeatlas check . --against ../base --summary resumo.md
```

- `--fail-on warning` é mais rígido; o padrão é `critical`.
- `--summary` acrescenta uma tabela em Markdown ao arquivo, como o `$GITHUB_STEP_SUMMARY`.
- As duas cópias são analisadas pela mesma versão do Code Atlas. Mudar a linha não torna um problema
  novo; renomear ou mover o arquivo, sim.
- As regras são heurísticas: "nenhum crítico" não quer dizer que o código está certo.

## Servidor MCP

| Ferramenta | Para que serve |
| --- | --- |
| `atlas_status` | Visão geral e protocolo de uso; chame primeiro |
| `atlas_search` | Busca por nome ou descrição, no código e nas notas |
| `atlas_context_pack` | Pacote por tarefa (`understand`, `modify`, `test`) dentro de um orçamento de tokens |
| `atlas_get_context` | Relações, resumo e riscos de um nó |
| `atlas_impact_analysis` | O que pode ser afetado por uma mudança |
| `atlas_find_callers`, `atlas_find_callees`, `atlas_find_dependents` | Quem chama, quem é chamado, quem importa |
| `atlas_get_node`, `atlas_get_file`, `atlas_list_nodes` | Um nó, os nós de um arquivo, lista com filtros |
| `atlas_get_subgraph`, `atlas_find_similar`, `atlas_get_clusters` | Vizinhança, nós parecidos, comunidades |
| `atlas_quality_issues`, `atlas_readiness`, `atlas_token_savings` | Problemas, indicadores e estimativa de tokens |
| `atlas_get_wiki` | Índice da documentação de arquitetura; peça uma seção com `section` |
| `atlas_memory_store`, `atlas_memory_update` | Grava e revisa decisões |
| `atlas_agent_status`, `atlas_agent_brief`, `atlas_agent_submit` | Revisão por agentes |

Inicie com `atlas_status`, busque o alvo com `atlas_search` e consulte
`atlas_get_context` ou `atlas_context_pack`. Confira os arquivos e execute testes
antes de alterar o projeto: o mapa não substitui essas verificações.

Cada resposta é limitada a cerca de 4000 tokens: `response_limit` informa o que foi
cortado e `max_tokens` muda o teto. `atlas_get_wiki` devolve um índice; peça uma seção
com `section`.

`atlas_context_pack` traz o código atual do alvo junto com chamadores, impactos e testes.

O servidor acompanha as edições: a cada consulta, com intervalo mínimo de 2 segundos,
relê os arquivos alterados. Clusters, métricas e relatórios só mudam com `codeatlas scan`
ou com a análise completa. Um atlas gerado por versão anterior precisa de um `scan` novo.
O visualizador pode reanalisar pela interface. Não exponha o servidor local
diretamente à internet: ele não implementa autenticação.

## Revisão por agentes

Quatro agentes dividem a revisão do projeto, cada um com uma parte:

| Agente | O que faz | Entrega |
| --- | --- | --- |
| `estrutura` | Divide o projeto em módulos | Módulos, responsabilidades e regras |
| `problemas` | Lê um módulo e tria o que a análise estática apontou; roda um por módulo, em paralelo | Achados com o trecho que os prova |
| `verificador` | Tenta refutar cada achado | Confirmado, descartado ou sem conclusão |
| `melhorias` | Propõe mudanças só para o que foi confirmado | Testes que falham hoje, passos, esforço e risco |

```console
codeatlas claude-setup .
codeatlas agents install --path .
```

Reinicie a sessão do Claude Code e use `/codeatlas-revisar`, ou `/codeatlas-revisar <parte>` para
limitar o trabalho. O resultado fica em `.codeatlas/agents/REPORT.md`.

- Os agentes só leem: não têm ferramentas de edição nem de terminal. Nenhuma melhoria é aplicada.
- Um trecho citado que não existe no código é recusado. Isso impede citação inventada, não
  conclusão errada: confira os achados antes de agir.
- Quando o código citado muda, o achado perde a validade e sai do relatório. Uma decisão de
  descartar um candidato permanece enquanto o mesmo candidato aparecer; para recomeçar, apague
  `.codeatlas/agents/`.
- O Code Atlas não chama modelo nenhum. Quem envia trechos do código a um modelo, e gasta tokens, é
  o Claude Code. Um agente por módulo tem custo relevante em projeto grande; comece por uma parte.
- `install` não troca arquivos que você editou, a menos que receba `--force`.
- Outros clientes usam `codeatlas agents brief <agente>` e
  `codeatlas agents submit <agente> resposta.json`.

## Memória ligada ao código

Uma decisão gravada com o código de que fala volta sozinha quando alguém pede contexto daquele
código, e deixa de passar por atual quando ele muda.

```console
codeatlas memory add "O total ignora o frete: ele é cobrado na entrega." --about Cart.total
codeatlas memory list --stale
```

| Situação | Quando | O que fazer |
| --- | --- | --- |
| `current` | O código é o mesmo de quando a nota foi escrita | Nada |
| `changed` | O código mudou depois | Conferir e usar `memory confirm`, ou gravar outra com `--replaces` |
| `missing` | O código não existe mais no mapa | `memory retire --reason`, ou gravar outra com `--replaces` |

- Função e método são comparados pelo código inteiro; classe Python, pelas assinaturas; arquivo,
  só por existir. Renomear ou mover um símbolo deixa a nota `missing`.
- `changed` não quer dizer que a decisão caiu, e `current` não quer dizer que ela é boa.
- Um agente usa `atlas_memory_store` (com `about` e `replaces`) e `atlas_memory_update`. Nota
  substituída ou aposentada sai das consultas, mas continua em `.codeatlas/notes.jsonl`.
- Essa pasta não é versionada: a memória é da sua cópia do projeto. Faça backup se ela importar.

## TDD guiado

```console
codeatlas tdd start "Desconto em porcentagem" --target discount
codeatlas tdd check -- pytest tests/test_shop.py -k discount
codeatlas tdd check
codeatlas tdd finish --decision "O percentual vai de 0 a 100." -- pytest
```

1. `start` mostra os testes que já existem, a memória do alvo e onde escrever o teste novo.
   `--improvement i-...` parte de uma melhoria do relatório dos agentes.
2. O primeiro `check` só avança se o teste **falhar**. Erro de sintaxe, de import na carga do arquivo
   ou nenhum teste encontrado não contam.
3. O segundo só avança se o mesmo comando **passar**. Se o teste foi alterado depois da mudança no
   código, é recusado, a menos que você explique com `--accept-test-change`; a explicação fica
   registrada.
4. `finish` recusa teste alterado depois da última prova, roda a suíte inteira, lista o que mudou sem teste no mapa e guarda a decisão na memória.

Use `--refactor` quando o comportamento não muda: o ciclo começa com os testes passando. No Claude
Code, `/codeatlas-tdd <pedido>` conduz o agente por esses passos.

- Os comandos de teste são os que você informar e rodam na raiz do projeto, sem shell. O servidor
  MCP não executa comandos.
- A prova é que o teste falhou e depois passou, não que ele é um bom teste: leia a falha. Fora do
  pytest, só o código de saída é considerado, e isso aparece como aviso.
- O histórico fica em `.codeatlas/tdd/history.jsonl`.
