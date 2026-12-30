# Histórico de mudanças

## Não lançado

- Memória: decisões e notas gravadas por `atlas_memory_store` aparecem em `atlas_search`,
  com um trecho do conteúdo, na mesma sessão e nas seguintes.
- Busca: nomes compostos são encontrados por palavras (`token index` → `TokenIndex`) e
  acentos são ignorados.
- Grafo: chamadas Python resolvidas por escopo, imports, tipos e herança, não só pelo nome.
- Testes: relações `TESTS` passam a existir. **O fator de testes e o AI Readiness podem
  cair**, porque deixam de usar a proporção de arquivos de teste.
- MCP: respostas limitadas a 4000 tokens estimados (`max_tokens`), em JSON compacto.
  Mudanças de formato: `atlas_get_wiki` devolve índice e aceita `section`;
  `atlas_get_clusters` omite `members` e dados de desenho; `atlas_quality_issues` traz 20
  itens por padrão, críticos primeiro, e `total` conta todos.
- Pacote de contexto: `atlas_context_pack` traz o código atual do alvo, localizado pelo
  nome. Função grande é cortada com marca; classe grande vira lista de assinaturas.
- Análise incremental: `scan` relê só os arquivos alterados e não refaz nada quando nada
  mudou. O grafo é igual ao da análise completa; `scan --full` ignora o cache.
- MCP: o servidor acompanha edições no código sem reiniciar.
- `symbols.json` passa a ser gerado também por `codeatlas` (análise completa) e pelo rescan.
- Etapas: a análise foi dividida em 9 etapas com entradas e saídas declaradas.
  `codeatlas run <etapa>` executa uma etapa e o que ela precisa; `codeatlas run` lista todas;
  `--json`, `--snapshot` e `--force` servem à automação. Cada etapa só repete quando algo que
  ela lê ou grava mudou, inclusive em `codeatlas analyze`.
- Novos arquivos em `.codeatlas/`: `issues.json` (problemas encontrados) e `stages/`.
  `graph.json` passa a guardar os metadados das arestas.
- `scan --no-export` passa a gravar também o `graph.json`; `scan` mantém o nome e a descrição
  dados em `codeatlas init`; mensagens de `mcp serve` antes da conexão vão para o stderr.
- Agentes de revisão: `estrutura`, `problemas`, `verificador` e `melhorias`.
  `codeatlas agents install` grava as definições e o comando `/codeatlas-revisar` em
  `.claude/`; `agents brief`, `submit` e `status` servem a outros clientes. No MCP, três
  ferramentas novas: `atlas_agent_status`, `atlas_agent_brief` e `atlas_agent_submit`.
- Memória ligada ao código: `atlas_memory_store` aceita `about` e `replaces`. A nota chega sozinha
  em `atlas_context_pack` e no material dos agentes, e a busca avisa quando o código dela mudou
  (`status`). `atlas_memory_update` e `codeatlas memory` confirmam ou aposentam notas. O
  `notes.jsonl` existente continua valendo.
- TDD guiado: `codeatlas tdd start`, `check` e `finish` executam os testes e só avançam se o teste
  falhar antes e passar depois, sem ter sido alterado. Pode partir de uma melhoria dos agentes.
  `agents install` grava também o comando `/codeatlas-tdd`.
- MCP no Windows: textos com acento enviados pelo cliente eram lidos com a codificação errada.
  Notas gravadas antes por `atlas_memory_store` podem ter ficado com os acentos trocados.
- Problemas `A002` trazem o caminho completo do arquivo e não juntam mais arquivos de mesmo
  nome; `D001` lista os caminhos em `extra.paths`.
- `scan` recria `.mcp.json` e `CLAUDE.md` da raiz se forem apagados.
- Instalação documentada com `uv tool install`; a `.venv` fica só para desenvolvimento.
  Mensagens de dependência ausente mostram o comando do uv para a instalação em uso.
- Regra `D001` compara o corpo das funções, não o nome: homônimos deixam de ser "críticos", e cópias com
  nomes diferentes passam a aparecer. **O Tech-Debt pode cair.**
- Regra que falha durante a análise aparece como `X001`, em vez de sumir sem aviso.
- Revisão do Code Atlas por ele mesmo: defeitos confirmados e corrigidos. Os que mudam resultados:
  - grafo: chamadores sem repetição e pelo caminho mais curto; wikilinks e tipos Java sem adivinhação;
    inclusão de arestas sem custo quadrático;
  - `query --type` e filtro por tags não perdem resultados; `context` separa chamadas das outras
    relações; `mcp config --client vscode` funciona;
  - `.gitignore`: padrões ancorados (`/x`) e negações (`!x`);
  - `tdd finish` recusa teste alterado depois da última prova; `replaces` vale mesmo se a nota nova já existia;
  - visualizador: outra página aberta no navegador não consegue mais disparar ações.
- `codeatlas check`: reprova problemas graves no CI; com `--against`, só os novos.
- CI refeito com uv e `uv.lock`: tipos (`mypy`), autoanálise e teste do pacote instalado. Uma tag de
  versão cria um rascunho de release.
- README enxuto e novo [guia de uso](docs/GUIA.md), com todos os comandos e ferramentas MCP.

## 0.2.0 — 2026-10-18

- Contagem de ferramentas MCP dinâmica.

## 0.1.1 — 2026-10-12

- Distribuição reorganizada em uma pasta independente, com código, testes, docs e CI.
- Autoria de J. Estevez Alvarez, repositório oficial e licença de uso pessoal com aviso.
- HTML da interface e template do relatório extraídos do código Python.
- Normalização de caminhos compartilhada em `core/paths.py`.
- Snapshot SQLite substituído atomicamente, removendo resíduos de scans anteriores.
- Configuração MCP inválida preservada, com erro explícito.
- Orçamento estimado de contexto inclui separadores e informa seções omitidas.
- Contexto deixa de declarar segurança de mudança a partir de poucos chamadores.
- Caminhos de issues de documentação corrigidos e agrupados por caminho completo.
- Downloads removidos da importação da API; cache dos scripts fica no atlas local.
- ChromaDB passa a ser extra opcional; busca BM25 continua na instalação básica.
- Imports e variáveis sem uso removidos; formatação padronizada.
- Testes de regressão e de integração do pipeline adicionados.

## 0.1.0

Base local anterior: análise estrutural, persistência, visualização, qualidade,
contexto e integração MCP. A documentação anterior declarava MIT; consulte NOTICE.md.
