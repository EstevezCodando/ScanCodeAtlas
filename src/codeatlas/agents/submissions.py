"""Confere e grava as respostas dos agentes.

Cada item é avaliado sozinho: os válidos são gravados e os demais voltam com o motivo,
para o agente corrigir só o que falta.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from codeatlas.agents.contracts import (
    FORMATS,
    ROLES,
    Deferral,
    Dismissal,
    Evidence,
    Finding,
    Improvement,
    Structure,
    Verdict,
)
from codeatlas.agents.review import REST, Review, ReviewError, clean_path, covers, record_id, slug

Model = TypeVar("Model", bound=BaseModel)


def submit(review: Review, role: str, data: Any) -> dict[str, Any]:
    """Grava o que for válido. ``left`` diz quantos itens do agente ainda faltam."""
    if role not in ROLES:
        raise ReviewError(f"role desconhecido: {role!r}. Use: {', '.join(ROLES)}")
    if not isinstance(data, dict):
        return _Batch(review, {}).failed("a resposta deve ser um objeto JSON")
    batch = _Batch(review, data)
    if unknown := sorted(set(data) - set(FORMATS[role])):
        return batch.failed(f"campos desconhecidos: {', '.join(unknown)}")
    return _HANDLERS[role](batch)


class _Batch:
    """Uma resposta em avaliação."""

    def __init__(self, review: Review, data: dict[str, Any]) -> None:
        self.review = review
        self.data = data
        self.saved: list[str] = []
        self.errors: list[str] = []

    def failed(self, message: str) -> dict[str, Any]:
        self.errors.append(message)
        return self.result()

    def result(self, left: int | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {"saved": self.saved, "errors": self.errors}
        return data if left is None else {**data, "left": left}

    def each(self, name: str, model: type[Model], accept: Callable[[Model], None]) -> None:
        """Valida cada item da lista ``name`` e chama ``accept`` com os válidos."""
        items = self.data.get(name, [])
        if not isinstance(items, list):
            self.errors.append(f"{name}: esperada uma lista")
            return
        for position, raw in enumerate(items):
            try:
                accept(model.model_validate(raw))
            except ValidationError as exc:
                self.errors.append(f"{name}[{position}]: {_explain(exc)}")
            except ReviewError as exc:
                self.errors.append(f"{name}[{position}]: {exc}")

    def check_evidence(self, evidence: list[Evidence]) -> list[dict[str, Any]]:
        """Trechos prontos para gravar, ou ReviewError se algum não estiver no código."""
        checked = []
        for item in evidence:
            file = clean_path(item.file)
            if file not in self.review.files:
                raise ReviewError(f"evidence: {file} está fora do mapa do projeto")
            data = {"file": file, "quote": item.quote, "line": item.line}
            place = self.review.locate(data)
            if place is None:
                raise ReviewError(
                    f"evidence: trecho não encontrado em {file}; copie-o do arquivo, "
                    "sem reticências nem números de linha"
                )
            checked.append({**data, "line": place[0]})
        return checked


def _explain(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, error['loc'])) or 'item'}: {error['msg']}" for error in exc.errors()
    )


# ── Um tratamento por agente ─────────────────────────────────────────────────


def _structure(batch: _Batch) -> dict[str, Any]:
    review = batch.review
    try:
        structure = Structure.model_validate(batch.data)
    except ValidationError as exc:
        return batch.failed(_explain(exc))
    names: set[str] = set()
    for module in structure.modules:
        name = slug(module.name)
        if not name or name == REST or name in names:
            batch.errors.append(f"modules: nome repetido, reservado ou vazio: {module.name!r}")
        names.add(name)
        module.paths = [clean_path(path) for path in module.paths]
        for path in module.paths:
            if not any(covers(path, file) for file in review.files):
                batch.errors.append(f"modules: nenhum arquivo do mapa em {path!r}")
    if not batch.errors:
        review.save("structure", "structure", structure.model_dump())
        batch.saved = list(review.parts)
    return batch.result()


def _problems(batch: _Batch) -> dict[str, Any]:
    review = batch.review
    try:
        part = review.check_part(batch.data.get("part"))
    except ReviewError as exc:
        return batch.failed(str(exc))

    def known(candidate: str) -> str:
        if candidate not in review.candidates:
            raise ReviewError(f"candidato desconhecido: {candidate}")
        return candidate

    def add_finding(finding: Finding) -> None:
        candidates = [known(key) for key in finding.candidates]
        data = finding.model_dump(exclude={"candidates"})
        data["evidence"] = batch.check_evidence(finding.evidence)
        quotes = [(e["file"], " ".join(e["quote"].split())) for e in data["evidence"]]
        key = record_id("f", finding.title, finding.claim, quotes)
        review.save("findings", key, data)
        for candidate in candidates:
            review.save("triage", candidate, {"finding": key})
        batch.saved.append(key)

    def dismiss(item: Dismissal) -> None:
        review.save("triage", known(item.candidate), {"dismissed": item.reason})
        batch.saved.append(item.candidate)

    batch.each("findings", Finding, add_finding)
    batch.each("dismissed", Dismissal, dismiss)
    left = len(review.open_candidates(part))
    if not left and not batch.errors:
        review.save("reviews", part, {"part": part})
    return batch.result(left)


def _verdicts(batch: _Batch) -> dict[str, Any]:
    review = batch.review
    parts: set[str] = set()  # partes julgadas nesta resposta; ``left`` conta só o que é delas

    def add(item: Verdict) -> None:
        if item.finding not in review.findings:
            raise ReviewError(f"achado desconhecido ou desatualizado: {item.finding}")
        data = item.model_dump()
        data["evidence"] = batch.check_evidence(item.evidence)
        review.save("verdicts", item.finding, data)
        parts.add(review.part_of(review.findings[item.finding]["evidence"][0]["file"]))
        batch.saved.append(item.finding)

    batch.each("verdicts", Verdict, add)
    return batch.result(sum(len(review.findings_with("to_verify", part)) for part in parts))


def _improvements(batch: _Batch) -> dict[str, Any]:
    review = batch.review

    def confirmed(finding: str) -> None:
        status = review.findings.get(finding, {}).get("status", "desconhecido")
        if status != "confirmed":
            raise ReviewError(f"achado sem confirmação: {finding} ({status})")

    def add(item: Improvement) -> None:
        for finding in item.findings:
            confirmed(finding)
        item.files = [clean_path(file) for file in item.files]
        if missing := [file for file in item.files if not (review.ctx.root / file).exists()]:
            raise ReviewError(f"files: não existem no projeto: {', '.join(missing)}")
        key = record_id("i", item.title, sorted(item.findings))
        review.save("improvements", key, item.model_dump())
        batch.saved.append(key)

    def defer(item: Deferral) -> None:
        confirmed(item.finding)
        review.save("deferred", item.finding, {"reason": item.reason})
        batch.saved.append(item.finding)

    batch.each("improvements", Improvement, add)
    batch.each("deferred", Deferral, defer)
    return batch.result(len(review.uncovered()))


_HANDLERS: dict[str, Callable[[_Batch], dict[str, Any]]] = {
    "estrutura": _structure,
    "problemas": _problems,
    "verificador": _verdicts,
    "melhorias": _improvements,
}
