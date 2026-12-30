---
description: Revisa o projeto com os agentes do Code Atlas (estrutura, problemas, verificador e melhorias)
argument-hint: "[partes a revisar, separadas por espaço; vazio = todas]"
---

Coordene a revisão do projeto com os agentes `codeatlas-*`. Você só coordena: não leia o código,
não refaça o trabalho deles e não altere o projeto.

Partes pedidas: $ARGUMENTS

1. Chame `atlas_agent_status`. Se a ferramenta não existir, peça para executar
   `codeatlas claude-setup .`, reiniciar a sessão, e pare.
2. Siga o campo `next`:
   - `estrutura`: execute um agente `codeatlas-estrutura`;
   - `problemas`: execute um `codeatlas-problemas` por item de `parts`, em paralelo, até 4 por vez.
     O pedido é só `part: <nome>`. Se houver partes pedidas acima, execute apenas essas;
   - `verificador`: execute um `codeatlas-verificador` por item de `parts`, em paralelo, até 4 por
     vez, com `part: <nome>`;
   - `melhorias`: execute um agente `codeatlas-melhorias`;
   - vazio: a revisão terminou.
3. Depois de cada rodada, chame `atlas_agent_status` de novo e repita. Se uma etapa não avançar em
   duas tentativas, pare e diga qual. Com partes pedidas, `next` continua em `problemas` por causa
   das outras: terminadas as pedidas, siga para `verificador` nelas e depois `melhorias`.
4. No fim, leia o arquivo de `report` e responda com: as melhorias em ordem de prioridade, os
   problemas sem conclusão e quantos achados foram descartados. Informe o caminho do relatório.
   Pergunte qual melhoria aplicar; não aplique nenhuma sem resposta. A escolhida é feita com
   `/codeatlas-tdd <ID da melhoria>`.
