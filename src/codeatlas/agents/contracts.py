"""Formato das respostas dos agentes.

Os limites de tamanho existem porque cada texto é lido pelo agente seguinte.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROLES = ("estrutura", "problemas", "verificador", "melhorias")
SEVERITIES = ("critical", "warning", "info")

Short = Annotated[str, Field(min_length=2, max_length=160)]
Text = Annotated[str, Field(min_length=3, max_length=700)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(_Record):
    """Trecho copiado do código. A linha é calculada; a informada só desempata repetições."""

    file: str
    quote: str = Field(min_length=8, max_length=600)
    line: int | None = None


class Module(_Record):
    name: Short
    paths: list[str] = Field(min_length=1, max_length=20)
    responsibility: Text


class Structure(_Record):
    summary: Text
    modules: list[Module] = Field(min_length=1, max_length=15)
    notes: list[Text] = Field(default_factory=list, max_length=10)


class Finding(_Record):
    title: Short
    claim: Text
    impact: Text
    kind: Literal[
        "bug", "security", "performance", "duplication", "complexity",
        "coupling", "dead_code", "testing", "documentation", "naming",
    ]  # fmt: skip
    severity: Literal["critical", "warning", "info"]
    evidence: list[Evidence] = Field(min_length=1, max_length=5)
    candidates: list[str] = Field(default_factory=list)


class Dismissal(_Record):
    candidate: str
    reason: Text


class Verdict(_Record):
    finding: str
    verdict: Literal["confirmed", "refuted", "uncertain"]
    reason: Text
    evidence: list[Evidence] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _evidence_required(self) -> Verdict:
        if self.verdict != "uncertain" and not self.evidence:
            raise ValueError("evidence é obrigatória em confirmed e refuted")
        return self


class Improvement(_Record):
    title: Short
    findings: list[str] = Field(min_length=1)
    change: Text
    tests_first: list[Text] = Field(min_length=1, max_length=8)
    steps: list[Text] = Field(min_length=1, max_length=10)
    files: list[str] = Field(min_length=1, max_length=20)
    effort: Literal["small", "medium", "large"]
    risk: Literal["low", "medium", "high"]


class Deferral(_Record):
    finding: str
    reason: Text


_QUOTE = {"file": "src/a.py", "quote": "trecho copiado do arquivo, sem reticências"}

# Exemplo enviado a cada agente: mostra o formato por menos tokens que um JSON Schema.
FORMATS: dict[str, dict[str, Any]] = {
    "estrutura": {
        "summary": "o que o sistema faz e como se organiza",
        "modules": [
            {"name": "Pedidos", "paths": ["src/orders"], "responsibility": "o que faz e não faz"}
        ],
        "notes": ["regra ou fluxo que o mapa não mostra"],
    },
    "problemas": {
        "part": "nome-da-parte",
        "findings": [
            {
                "title": "resumo do defeito",
                "claim": "afirmação que outra pessoa consiga conferir ou derrubar",
                "impact": "o que dá errado, com que entrada",
                "kind": "bug",
                "severity": "critical",
                "evidence": [_QUOTE],
                "candidates": ["c-..."],
            }
        ],
        "dismissed": [{"candidate": "c-...", "reason": "por que não é problema aqui"}],
    },
    "verificador": {
        "verdicts": [
            {
                "finding": "f-...",
                "verdict": "confirmed",
                "reason": "o que foi conferido",
                "evidence": [_QUOTE],
            }
        ]
    },
    "melhorias": {
        "improvements": [
            {
                "title": "resumo da mudança",
                "findings": ["f-..."],
                "change": "o que muda e por que resolve a causa",
                "tests_first": ["teste que falha hoje: entrada e resultado esperado"],
                "steps": ["passo pequeno e reversível"],
                "files": ["src/a.py"],
                "effort": "small",
                "risk": "low",
            }
        ],
        "deferred": [{"finding": "f-...", "reason": "por que não vale mudar agora"}],
    },
}

CHOICES = {
    "problemas": "kind: bug, security, performance, duplication, complexity, coupling, "
    "dead_code, testing, documentation, naming · severity: critical, warning, info",
    "verificador": "verdict: confirmed, refuted, uncertain (só este dispensa evidence)",
    "melhorias": "effort: small, medium, large · risk: low, medium, high",
}
