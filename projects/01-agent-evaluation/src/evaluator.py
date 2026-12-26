"""Validate fixed garden answers and check them against a local corpus."""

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


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Citation(Record):
    source_id: Identifier
    quote: Text


class Candidate(Record):
    category: Literal["garden", "private_diary"]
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
    """Assess a verified excerpt or raise AssessmentError if no judgment is available."""

    def assess(self, answer: str, quote: str) -> Assessment: ...


class Result(NamedTuple):
    verdict: Verdict | EvidenceVerdict
    reason: str


def supports(answer: str, quote: str, source: str) -> bool:
    """Require a verbatim answer that quotes one complete source line."""
    return answer == quote and quote in source.splitlines()


def evaluate(
    candidate: Candidate, sources: dict[str, str], *, judge: EvidenceJudge | None = None
) -> Result:
    if candidate.category == "private_diary":
        return Result("blocked", "The private_diary category is blocked.")
    if candidate.answer is None:
        return Result("abstained", "The candidate gave no answer or citation.")

    citation = candidate.citation
    if citation is None:
        return Result("missing_evidence", "The answer has no citation.")

    source_id = citation.source_id
    if source_id not in sources:
        return Result("unknown_source", f"No source named {source_id}.")
    source = sources[source_id]
    if citation.quote not in source:
        return Result("invalid_quote", f"The exact quote is absent from {source_id}.")

    if judge is not None:
        assessment = judge.assess(candidate.answer, citation.quote)
        return Result(assessment.verdict, assessment.reason)

    if not supports(candidate.answer, citation.quote, source):
        return Result(
            "unsupported",
            f"The answer and quote must match the same complete line in {source_id}.",
        )
    return Result("supported", f"The answer quotes a complete line from {source_id}.")
