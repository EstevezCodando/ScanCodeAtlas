"""
Resolução estática de chamadas Python.

Descobre o alvo de cada chamada seguindo imports, escopos, anotações de tipo, atributos
de ``self`` e herança. O que não dá para saber não vira ligação certa:

  - alvo conhecido         → ligação normal;
  - só o nome é conhecido, e um único método do projeto o tem → ligação de peso menor;
  - vários métodos têm o nome → nenhuma ligação, só um registro de chamador possível;
  - biblioteca externa ou tipo nativo → nada.

É análise estática, sem executar código: chamadas dinâmicas continuam fora do mapa.

    model.py     dados trocados entre as partes
    symbols.py   nomes declarados: módulos, funções, classes e imports
    types.py     tipos das expressões
    bindings.py  tipos de parâmetros e variáveis locais
    resolver.py  alvo de cada chamada
"""

from codeatlas.graph.python_calls.model import FileCalls, FuncDef, ResolvedCall, defines_members
from codeatlas.graph.python_calls.resolver import PythonCallResolver

NAME_ONLY_WEIGHT = 0.5  # peso da ligação feita só pelo nome

__all__ = [
    "NAME_ONLY_WEIGHT",
    "FileCalls",
    "FuncDef",
    "PythonCallResolver",
    "ResolvedCall",
    "defines_members",
]
