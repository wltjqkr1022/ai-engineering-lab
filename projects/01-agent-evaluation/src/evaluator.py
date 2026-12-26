"""Validate fixed garden answers and check them against a local corpus."""

from collections.abc import Sequence
from typing import Annotated, Literal, NamedTuple, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Identifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")]
Text = Annotated[str, Field(pattern=r"\S")]
Verdict = Literal[
    "supported",
    "unknown_source",
    "invalid_quote",
    "unsupported",
    "missing_evidence",
    "abstained",
    "blocked",
]
EvidenceVerdict = Literal["supported", "contradicted", "insufficient_evidence"]
Category = Literal["garden", "private_diary"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Citation(Record):
    source_id: Identifier
    quote: Text

    @property
    def location(self) -> str:
        return self.source_id


class Candidate(Record):
    category: Category
    question: Text
    answer: Text | None
    citation: Citation | None

    @model_validator(mode="after")
    def check_abstention(self) -> Self:
        if self.answer is None and self.citation is not None:
            raise ValueError("An abstention cannot include a citation")
        return self


class Assessment(Record):
    verdict: EvidenceVerdict
    reason: Text = Field(max_length=300)

    @field_validator("reason")
    @classmethod
    def single_line(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("The reason must be one printable line")
        return value


class AssessmentError(Exception):
    """An operational error with a safe, user-facing message."""


class EvidenceJudge(Protocol):
    """Assess verified excerpts together or raise AssessmentError."""

    def assess(self, answer: str, quote: str | list[str]) -> Assessment: ...


ResultVerdict = Verdict | EvidenceVerdict | Literal["no_evidence", "not_retrieved"]


class Result(NamedTuple):
    verdict: ResultVerdict
    reason: str


BLOCKED = Result("blocked", "The private_diary category is blocked.")


def supports(answer: str, quote: str, source: str) -> bool:
    """Require a verbatim answer that quotes one complete source line."""
    return answer == quote and quote in source.splitlines()


def evaluate(
    candidate: Candidate, sources: dict[str, str], *, judge: EvidenceJudge | None = None
) -> Result:
    if candidate.category == "private_diary":
        return BLOCKED

    evidence = []
    citation = candidate.citation
    if citation is not None:
        if citation.source_id not in sources:
            return Result("unknown_source", f"No source named {citation.source_id}.")
        evidence.append((citation, sources[citation.source_id]))
    return evaluate_evidence(candidate.answer, evidence, judge=judge)


def evaluate_evidence(
    answer: str | None, evidence: Sequence[tuple[Citation, str]], *, judge: EvidenceJudge | None
) -> Result:
    """Check each quote against its resolved source or passage before assessment."""
    if answer is None:
        return Result("abstained", "The candidate gave no answer or citation.")
    if not evidence:
        return Result("missing_evidence", "The answer has no citation.")
    for citation, text in evidence:
        if citation.quote not in text:
            return Result("invalid_quote", f"The exact quote is absent from {citation.location}.")

    if judge is not None:
        quotes = [citation.quote for citation, _ in evidence]
        assessment = judge.assess(answer, quotes[0] if len(quotes) == 1 else quotes)
        return Result(assessment.verdict, assessment.reason)

    # Offline fixtures accept exactly one citation.
    ((citation, source),) = evidence
    source_id = citation.source_id
    if not supports(answer, citation.quote, source):
        return Result(
            "unsupported",
            f"The answer and quote must match the same complete line in {source_id}.",
        )
    return Result("supported", f"The answer quotes a complete line from {source_id}.")
