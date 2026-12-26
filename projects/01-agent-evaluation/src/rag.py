"""Line-based retrieval and verification for one generated answer."""

import re
from typing import Self

from pydantic import Field, model_validator

from evaluator import (
    Citation,
    EvidenceJudge,
    Identifier,
    Record,
    Result,
    Text,
    evaluate_evidence,
)

MAX_PASSAGES = 5
STOP_WORDS = frozenset(
    "a an and are do does for from how in is it of on should the to what when where which who why".split()
)


class Passage(Record):
    source_id: Identifier
    line: int
    text: Text
    score: int


class PassageCitation(Citation):
    line: int = Field(ge=1)

    @property
    def location(self) -> str:
        return f"{self.source_id} line {self.line}"


class GeneratedAnswer(Record):
    answer: Text | None
    citations: list[PassageCitation] = Field(max_length=MAX_PASSAGES)

    @model_validator(mode="after")
    def check_abstention(self) -> Self:
        if self.answer is None and self.citations:
            raise ValueError("An abstention cannot include citations")
        return self


def _terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold())) - STOP_WORDS


def retrieve(question: str, sources: dict[str, str], top_k: int) -> list[Passage]:
    if not 1 <= top_k <= MAX_PASSAGES:
        raise ValueError(f"top_k must be between 1 and {MAX_PASSAGES}")
    terms = _terms(question)
    matches = []
    for source_id, source in sources.items():
        for line, text in enumerate(source.splitlines(), start=1):
            score = len(terms & _terms(text))
            if score:
                matches.append(Passage(source_id=source_id, line=line, text=text, score=score))
    matches.sort(key=lambda p: (-p.score, p.source_id, p.line))
    return matches[:top_k]


def evaluate_generated(
    generated: GeneratedAnswer, passages: list[Passage], judge: EvidenceJudge
) -> Result:
    retrieved = {(p.source_id, p.line): p.text for p in passages}
    evidence = []
    for citation in generated.citations:
        key = (citation.source_id, citation.line)
        if key not in retrieved:
            return Result("not_retrieved", f"{citation.location} was not retrieved.")
        evidence.append((citation, retrieved[key]))
    return evaluate_evidence(generated.answer, evidence, judge=judge)
