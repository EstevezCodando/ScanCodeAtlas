---
description: Faz uma mudança em ciclo de TDD, provando que o teste falha antes e passa depois (Code Atlas)
argument-hint: "<comportamento desejado, ou o ID de uma melhoria: i-...>"
---

Faça esta mudança em um ciclo de TDD guiado por `codeatlas tdd`: $ARGUMENTS

1. **Início.** Se o pedido traz um ID `i-...`, execute `codeatlas tdd start --improvement <id>`.
   Senão, ache o alvo com `atlas_search` e execute
   `codeatlas tdd start "<comportamento>" --target <ID ou arquivo>`. Acrescente `--refactor` só se
   o comportamento não muda. Leia a memória que vier na resposta e respeite as decisões atuais.
2. **Red.** Entenda o alvo com `atlas_context_pack` (`task="test"`). Escreva um teste pequeno para um
   comportamento, em um dos arquivos sugeridos, sem mexer no código. Execute
   `codeatlas tdd check -- <comando que roda só esse teste>` e leia a falha: ela precisa ser pelo
   motivo esperado, não por erro de digitação. Em uma melhoria, escreva agora todos os testes
   sugeridos que falham hoje e use um comando que rode todos: depois da correção eles já passariam,
   e a falha não teria prova.
3. **Green.** Faça a menor mudança que resolva, sem tocar no teste, e execute `codeatlas tdd check`.
   Se o teste estiver errado, corrija-o com o código de volta ao que era e prove a falha de novo.
   `--accept-test-change` é para exceções e fica registrado.
4. **Refactor.** Melhore nomes e repetição se valer a pena, com `codeatlas tdd check` a cada passo.
5. **Fim.** Execute `codeatlas tdd finish -- <comando da suíte inteira>`. Se houve uma escolha que o
   código não explica, acrescente `--decision "<o que e por quê>"`. Se `untested` listar funções,
   diga isso ao usuário.

Mais de um comportamento pede mais de um ciclo. Não altere nem apague um teste existente só para ele
passar. Se um passo for recusado duas vezes pelo mesmo motivo, pare e explique.
Siga as regras do projeto para commits. No fim, diga o que mudou, qual teste prova e os avisos.
