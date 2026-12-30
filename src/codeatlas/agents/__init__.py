"""
Agentes de revisão, cada um com uma parte do trabalho.

    estrutura → problemas (um por módulo) → verificador → melhorias

O Code Atlas não chama modelo nenhum. Ele prepara o que cada agente precisa ler
(``brief``), confere e guarda o que o agente responde (``submit``) e diz o que falta
(``status``). Quem executa os agentes é o Claude Code, ou outro cliente, via MCP ou CLI.

    contracts.py  formato das respostas
    evidence.py   confere se um trecho citado existe no código atual
    review.py     situação da revisão, lida de ``.codeatlas/agents/``
    briefs.py     o que cada agente recebe
    submissions.py validação e gravação das respostas
    report.py     situação resumida e relatório final
    installer.py  definições dos agentes para o Claude Code
"""

from codeatlas.agents.briefs import brief
from codeatlas.agents.contracts import ROLES
from codeatlas.agents.installer import install
from codeatlas.agents.report import status
from codeatlas.agents.review import Review, ReviewError
from codeatlas.agents.submissions import submit

__all__ = ["ROLES", "Review", "ReviewError", "brief", "install", "status", "submit"]
