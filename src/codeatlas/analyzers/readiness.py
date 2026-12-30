"""
ReadinessAnalyzer — dois números 0–100 que resumem a saúde do código para IA.

Agrega dados que o pipeline JÁ produz (não recoleta nada do fonte):

  AI Readiness Score (0–100, maior = melhor)
    Média ponderada de cinco fatores:
      - type hints em funções públicas (TP001)
      - docstrings em funções/métodos públicos (DOC01)
      - tamanho das funções abaixo do limite (C001)
      - acoplamento controlado (grau no call graph)
      - cobertura estrutural de testes (arestas TESTS)

  Tech-Debt Score contextual (0–100, maior = mais dívida)
    Soma das Issues do CodeQualityAnalyzer ponderada por severidade E por
    centralidade do nó (grau no grafo) + exposição de API (endpoints/routers),
    de modo que um problema numa função central pesa mais que num helper isolado.

Saída típica do scan: ``.codeatlas/readiness.json``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from codeatlas.analyzers.code_quality import Issue, Severity, _parse_signature
from codeatlas.core.paths import node_file_path
from codeatlas.symbols.extractor import is_test_symbol

# Pesos dos fatores do AI Readiness (somam 1.0).
_READINESS_WEIGHTS = {
    "typed": 0.25,
    "documented": 0.25,
    "sized": 0.20,
    "coupling": 0.15,
    "tested": 0.15,
}

# Limites estruturais.
_LONG_FUNC_LINES = 75  # acima disso, função "grande" (espelha C001)
_HIGH_DEGREE = 15  # grau total acima disso = acoplamento alto

# Pesos de severidade para a dívida técnica.
_SEVERITY_WEIGHT = {
    Severity.CRITICAL: 10.0,
    Severity.WARNING: 4.0,
    Severity.INFO: 1.0,
}
# Dívida ponderada por nó que mapeia para score 100 (calibração).
_DEBT_FULL_PER_NODE = 2.0

_API_FILE_HINT = ("api.py", "router", "routes", "endpoint", "controller", "views", "handler")


@dataclass
class ReadinessReport:
    """Resultado consolidado: dois scores 0–100 + breakdown dos fatores."""

    ai_readiness: int
    tech_debt: int
    factors: dict[str, float] = field(default_factory=dict)
    debt_breakdown: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ai_readiness": self.ai_readiness,
            "tech_debt": self.tech_debt,
            "factors": self.factors,
            "debt_breakdown": self.debt_breakdown,
        }


class ReadinessAnalyzer:
    """
    Calcula AI Readiness + Tech-Debt a partir do grafo e das Issues.

    Uso:
        issues = CodeQualityAnalyzer(graph_dict).run()
        report = ReadinessAnalyzer(graph_dict, issues).run()
    """

    def __init__(self, graph: dict[str, Any], issues: Optional[list[Issue]] = None) -> None:
        """Recebe o graph.json (dict) e, opcionalmente, as Issues já calculadas.

        Se ``issues`` for None, executa o CodeQualityAnalyzer internamente.
        """
        self._nodes: list[dict] = graph.get("nodes", [])
        self._edges: list[dict] = graph.get("edges", [])
        self._nmap: dict[str, dict] = {n["id"]: n for n in self._nodes}

        if issues is None:
            from codeatlas.analyzers.code_quality import CodeQualityAnalyzer

            issues = CodeQualityAnalyzer(graph).run()
        self._issues: list[Issue] = issues

        # Grau (call graph + contains) por nó — proxy de centralidade.
        self._degree: dict[str, int] = defaultdict(int)
        # Cobertura de testes: nós com aresta TESTS de entrada.
        self._tested_targets: set[str] = set()
        for e in self._edges:
            et = e.get("type")
            src, tgt = e.get("source"), e.get("target")
            if et in ("calls", "contains", "defines", "imports", "depends_on"):
                if src:
                    self._degree[src] += 1
                if tgt:
                    self._degree[tgt] += 1
            if et == "tests" and tgt:
                self._tested_targets.add(tgt)

        self._py_funcs = [
            n
            for n in self._nodes
            if n.get("type") in ("function", "method") and node_file_path(n).endswith(".py")
        ]

    # ── Execução ─────────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        """Calcula os dois scores e retorna o dicionário serializável."""
        factors = self._readiness_factors()
        ai = sum(factors[k] * w for k, w in _READINESS_WEIGHTS.items())
        ai_readiness = int(round(100 * ai))

        tech_debt, breakdown = self._tech_debt()

        return ReadinessReport(
            ai_readiness=max(0, min(100, ai_readiness)),
            tech_debt=max(0, min(100, tech_debt)),
            factors={k: round(v, 3) for k, v in factors.items()},
            debt_breakdown=breakdown,
        ).to_dict()

    # ── AI Readiness ─────────────────────────────────────────────────────────

    def _readiness_factors(self) -> dict[str, float]:
        """Calcula cada fator de prontidão como uma fração 0..1."""
        return {
            "typed": self._factor_typed(),
            "documented": self._factor_documented(),
            "sized": self._factor_sized(),
            "coupling": self._factor_coupling(),
            "tested": self._factor_tested(),
        }

    def _factor_typed(self) -> float:
        """Fração de funções públicas top-level com alguma anotação de tipo."""
        public = [
            n
            for n in self._py_funcs
            if n.get("type") == "function"
            and not n["label"].startswith("_")
            and not n["label"].startswith("test_")
        ]
        if not public:
            return 1.0
        good = 0
        for n in public:
            sig = _parse_signature(n.get("signature"))
            if sig is None:
                continue
            if sig.has_return or sig.annotated > 0 or sig.n_params == 0:
                good += 1
        return good / len(public)

    def _factor_documented(self) -> float:
        """Fração de funções/métodos públicos com docstring."""
        public = [
            n
            for n in self._py_funcs
            if not n["label"].startswith("_") and not n["label"].startswith("test_")
        ]
        if not public:
            return 1.0
        good = sum(1 for n in public if n.get("docstring"))
        return good / len(public)

    def _factor_sized(self) -> float:
        """Fração de funções/métodos com tamanho abaixo do limite C001."""
        sized = [
            n for n in self._py_funcs if (n.get("line_start") or 0) and (n.get("line_end") or 0)
        ]
        if not sized:
            return 1.0
        good = sum(1 for n in sized if (n["line_end"] - n["line_start"]) < _LONG_FUNC_LINES)
        return good / len(sized)

    def _factor_coupling(self) -> float:
        """Fração de funções/métodos com grau total controlado (acoplamento baixo)."""
        if not self._py_funcs:
            return 1.0
        good = sum(1 for n in self._py_funcs if self._degree.get(n["id"], 0) <= _HIGH_DEGREE)
        return good / len(self._py_funcs)

    def _factor_tested(self) -> float:
        """Fração das funções públicas de produção chamadas por algum teste.

        Vem das arestas TESTS (ligação estática), não da cobertura executada. Sem
        nenhuma ligação a nota é zero, mesmo que o projeto tenha arquivos de teste.
        """
        public = [
            n
            for n in self._py_funcs
            if not n["label"].startswith("_") and not is_test_symbol(node_file_path(n), n["label"])
        ]
        if not public:
            return 1.0
        return sum(1 for n in public if n["id"] in self._tested_targets) / len(public)

    # ── Tech-Debt contextual ─────────────────────────────────────────────────

    def _tech_debt(self) -> tuple[int, dict[str, Any]]:
        """Soma ponderada das Issues por severidade × centralidade × exposição."""
        # Índice (arquivo, linha) → nó, para localizar o nó de cada issue.
        by_loc: dict[tuple[str, int], dict] = {}
        for n in self._nodes:
            ls = n.get("line_start")
            if ls:
                by_loc[(node_file_path(n), int(ls))] = n

        code_nodes = max(
            1,
            sum(1 for n in self._nodes if n.get("type") in ("function", "method", "class")),
        )

        raw = 0.0
        by_severity: dict[str, int] = defaultdict(int)
        for iss in self._issues:
            sev_w = _SEVERITY_WEIGHT.get(iss.severity, 1.0)
            by_severity[iss.severity.value] += 1
            node = by_loc.get(((iss.file_path or "").replace("\\", "/"), iss.line_start or 0))
            mult = self._context_multiplier(node, iss)
            raw += sev_w * mult

        debt_per_node = raw / code_nodes
        debt_score = int(round(min(100.0, 100.0 * debt_per_node / _DEBT_FULL_PER_NODE)))

        breakdown = {
            "weighted_debt": round(raw, 2),
            "code_nodes": code_nodes,
            "debt_per_node": round(debt_per_node, 3),
            "issues_total": len(self._issues),
            "issues_by_severity": dict(by_severity),
        }
        return debt_score, breakdown

    def _context_multiplier(self, node: Optional[dict], iss: Issue) -> float:
        """Multiplicador da dívida pela centralidade do nó e exposição de API."""
        # Centralidade: 1.0 (folha) .. 2.0 (muito conectado).
        degree = self._degree.get(node["id"], 0) if node else 0
        centrality = 1.0 + min(degree, 20) / 20.0
        # Exposição: endpoints e arquivos de rota/API pesam mais.
        exposure = 1.0
        fp = (iss.file_path or "").lower()
        if (node and node.get("type") == "endpoint") or any(h in fp for h in _API_FILE_HINT):
            exposure = 1.5
        return centrality * exposure


# ---------------------------------------------------------------------------
# Conveniência: rodar a partir de um graph.json já carregado
# ---------------------------------------------------------------------------


def analyze_readiness(
    graph: dict[str, Any], issues: Optional[list[Issue]] = None
) -> dict[str, Any]:
    """Atalho: executa o ReadinessAnalyzer e devolve o dict serializável."""
    return ReadinessAnalyzer(graph, issues).run()
