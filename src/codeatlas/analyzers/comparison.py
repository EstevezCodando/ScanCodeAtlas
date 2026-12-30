"""Compara os problemas de duas versões do projeto, para barrar só o que é novo."""

from __future__ import annotations

import re
from collections import Counter

from codeatlas.analyzers.code_quality import Issue, Severity

_RANK = {Severity.CRITICAL: 2, Severity.WARNING: 1, Severity.INFO: 0}


def _identity(issue: Issue) -> tuple[str, str, str, str]:
    """O que faz de duas ocorrências a mesma: linha e números do título podem mudar."""
    title = re.sub(r"\d+", "#", issue.title)
    return issue.rule_id, issue.severity.value, issue.file_path, title


def new_issues(current: list[Issue], base: list[Issue]) -> list[Issue]:
    """Problemas de ``current`` que ``base`` não tinha, contando repetições."""
    known = Counter(_identity(issue) for issue in base)
    found = []
    for issue in current:
        key = _identity(issue)
        if known[key]:
            known[key] -= 1
        else:
            found.append(issue)
    return found


def at_least(issues: list[Issue], level: Severity) -> list[Issue]:
    return [issue for issue in issues if _RANK[issue.severity] >= _RANK[level]]


def markdown(
    issues: list[Issue], new: list[Issue], blocking: list[Issue], metrics: dict[str, int]
) -> str:
    """Resumo para o GitHub Actions ou para um comentário de revisão."""
    total = Counter(issue.severity.value for issue in issues)
    added = Counter(issue.severity.value for issue in new)
    lines = [
        "## Code Atlas",
        "",
        "| Gravidade | Total | Novos |",
        "| --- | --- | --- |",
        *(f"| {s.value} | {total[s.value]} | {added[s.value]} |" for s in Severity),
        "",
        f"AI Readiness: {metrics['ai_readiness']}/100 · Tech-Debt: {metrics['tech_debt']}/100",
        "",
    ]
    if blocking:
        lines += ["### Impedem a aprovação", ""]
        lines += [f"- `{i.rule_id}` {i.title} — `{i.file_path}`" for i in blocking]
        lines.append("")
    return "\n".join(lines) + "\n"
