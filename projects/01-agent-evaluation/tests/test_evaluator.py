import pytest

from evaluator import Candidate, Citation, evaluate, supports

SOIL = "The fern likes damp soil."
LIGHT = "The fern grows best in shade."
SOURCES = {"care": f"{SOIL}\n{LIGHT}", "label": "The fern is named Pip."}


@pytest.mark.parametrize(
    "answer,quote,expected",
    [
        (LIGHT, LIGHT, True),
        ("The fern prefers shade.", LIGHT, False),
        (LIGHT, SOIL, False),
        ("damp soil", "damp soil", False),
        (f"{SOIL}\n{LIGHT}", f"{SOIL}\n{LIGHT}", False),
        ("The fern likes dry soil.", "The fern likes dry soil.", False),
    ],
)
def test_support_requires_the_same_complete_line(answer, quote, expected):
    assert supports(answer, quote, SOURCES["care"]) is expected


@pytest.mark.parametrize(
    "category,answer,citation,verdict",
    [
        ("garden", LIGHT, Citation(source_id="care", quote=LIGHT), "supported"),
        ("garden", LIGHT, Citation(source_id="lost", quote=LIGHT), "unknown_source"),
        ("garden", LIGHT, Citation(source_id="label", quote=LIGHT), "invalid_quote"),
        ("garden", LIGHT, Citation(source_id="care", quote=LIGHT.lower()), "invalid_quote"),
        ("garden", LIGHT, Citation(source_id="care", quote=LIGHT + " "), "invalid_quote"),
        ("garden", LIGHT, Citation(source_id="care", quote=SOIL), "unsupported"),
        ("garden", "in shade", Citation(source_id="care", quote="in shade"), "unsupported"),
        ("garden", LIGHT, None, "missing_evidence"),
        ("garden", None, None, "abstained"),
        ("private_diary", None, None, "blocked"),
        ("private_diary", LIGHT, Citation(source_id="lost", quote=SOIL), "blocked"),
    ],
)
def test_evaluation_checks_only_the_cited_source_and_explains_each_verdict(
    category, answer, citation, verdict
):
    candidate = Candidate(
        category=category,
        question="How much light does the fern need?",
        answer=answer,
        citation=citation,
    )

    result = evaluate(candidate, SOURCES)

    assert result.verdict == verdict
    assert result.reason.strip()
