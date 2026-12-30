"""
TDD guiado: um ciclo por mudança, em que cada passo é provado executando os testes.

    red       o teste novo falha                (em refatoração: baseline, os testes passam)
    green     o mesmo teste passa, sem ter sido alterado
    refactor  livre para arrumar o código, com os testes passando
    finish    a suíte inteira passa e o ciclo vai para o histórico

    command.py  executa o comando de teste e interpreta o resultado
    cycle.py    fases, regras e registro em ``.codeatlas/tdd/``
"""

from codeatlas.tdd.cycle import Cycle, TddError

__all__ = ["Cycle", "TddError"]
