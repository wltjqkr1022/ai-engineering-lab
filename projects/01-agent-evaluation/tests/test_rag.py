import json
from unittest.mock import Mock

import pytest

import cli
from evaluator import Assessment
from rag import GeneratedAnswer, retrieve

QUESTION = "What grows in the striped pot?"
THYME = "Thyme grows in the striped pot."
WATER = "The striped pot needs water on Tuesdays."
ARGS = ["--llm", "--rag", QUESTION, "--top-k", "1"]


@pytest.fixture
def provider(monkeypatch):
    client = Mock()
    monkeypatch.setattr(cli, "getenv", lambda key, default: {"OPENAI_API_KEY": "test-only"}[key])
    monkeypatch.setattr(cli, "OpenAIJudge", lambda model, api_key: client)
    return client


@pytest.mark.parametrize(
    "question,category,verdict",
    [
        ("Where are the orchids?", "garden", "no_evidence"),
        ("What is the?", "garden", "no_evidence"),
        (QUESTION, "private_diary", "blocked"),
    ],
)
def test_no_calls_or_credentials_without_eligible_evidence(
    monkeypatch, capsys, question, category, verdict
):
    def unexpected(*args):
        pytest.fail("No provider or credentials needed")

    monkeypatch.setattr(cli, "getenv", unexpected)
    monkeypatch.setattr(cli, "OpenAIJudge", unexpected)
    code = cli.main(["--rag", question, "--llm", "--category", category])
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == verdict
    assert report["retrieved"] == [] and report["citations"] == []
    assert report["answer"] is None


@pytest.mark.parametrize(
    "args",
    [
        ["--rag", "  ", "--llm"],
        ["--rag", QUESTION],
        [*ARGS, "--top-k", "0"],
        [*ARGS, "--top-k", "6"],
        [*ARGS, "--cases", "cases.json"],
        ["--top-k", "1"],
        ["--category", "private_diary"],
        [*ARGS, "--category", "unknown"],
    ],
)
def test_invalid_rag_options_fail_before_credentials(monkeypatch, args):
    monkeypatch.setattr(cli, "getenv", lambda *args: pytest.fail("Read credentials"))
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


@pytest.mark.parametrize("save_report", [False, True])
@pytest.mark.parametrize("question", ["Orchids \udcff", "Thyme \ud800"])
def test_invalid_unicode_question_is_a_short_argument_error(
    monkeypatch, tmp_path, capsys, question, save_report
):
    monkeypatch.setattr(cli, "getenv", lambda *args: pytest.fail("Read credentials"))
    args = ["--llm", "--rag", question]
    if save_report:
        args += ["--report-dir", str(tmp_path / "reports" / "run")]
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert not out
    assert err.splitlines()[-1].endswith("error: --rag must be valid Unicode text")
    assert "Traceback" not in err and question.split()[0] not in err
    assert not list(tmp_path.iterdir())


def test_missing_key_for_generation(monkeypatch, capsys):
    monkeypatch.setattr(cli, "getenv", lambda *args: "")
    with pytest.raises(SystemExit) as exc:
        cli.main(ARGS)
    assert exc.value.code == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_real_source_outside_top_k_cannot_be_cited(provider, capsys):
    corpus = json.loads((cli.FIXTURES / "sources.json").read_text(encoding="utf-8"))
    assert corpus["watering-card"].splitlines()[0] == WATER
    provider.generate.return_value = GeneratedAnswer(
        answer=WATER,
        citations=[{"source_id": "watering-card", "line": 1, "quote": WATER}],
    )
    assert cli.main(ARGS) == 1
    report = json.loads(capsys.readouterr().out)
    assert [p["source_id"] for p in report["retrieved"]] == ["balcony-log"]
    assert report["verdict"] == "not_retrieved"
    assert report["citations"][0]["source_id"] == "watering-card"
    provider.assess.assert_not_called()


@pytest.mark.parametrize(
    "answer,citations,verdict",
    [
        (None, [], "abstained"),
        (THYME, [], "missing_evidence"),
        (THYME, [{"source_id": "invented", "line": 1, "quote": THYME}], "not_retrieved"),
        (THYME, [{"source_id": "balcony-log", "line": 2, "quote": "mint"}], "not_retrieved"),
        (THYME, [{"source_id": "balcony-log", "line": 1, "quote": "mint"}], "invalid_quote"),
        (THYME, [{"source_id": "balcony-log", "line": 1, "quote": THYME.lower()}], "invalid_quote"),
    ],
)
def test_abstention_or_bad_citation_skips_assessment(provider, capsys, answer, citations, verdict):
    provider.generate.return_value = GeneratedAnswer(answer=answer, citations=citations)
    assert cli.main(ARGS) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == verdict
    assert report["reason"]
    if verdict in ("not_retrieved", "invalid_quote"):
        citation = citations[0]
        assert f"{citation['source_id']} line {citation['line']}" in report["reason"]
    assert report["answer"] == answer
    assert report["citations"] == citations
    provider.generate.assert_called_once()
    provider.assess.assert_not_called()


def test_every_citation_must_pass_before_judgment(provider, capsys):
    provider.generate.return_value = GeneratedAnswer(
        answer=THYME,
        citations=[
            {"source_id": "balcony-log", "line": 1, "quote": THYME},
            {"source_id": "watering-card", "line": 1, "quote": "Fridays."},
        ],
    )
    assert cli.main(["--rag", QUESTION, "--llm"]) == 1
    assert json.loads(capsys.readouterr().out)["verdict"] == "invalid_quote"
    provider.assess.assert_not_called()


def test_rank_counts_distinct_terms_and_breaks_ties_by_source_and_line():
    sources = {
        "z": "Mint pot\nSage",
        "a": "Pot pot pot\n\nMint!\nMint",
        "b": "The pot",
    }
    hits = retrieve("The MINT, mint pot?", sources, top_k=4)
    assert [(p.source_id, p.line, p.score) for p in hits] == [
        ("z", 1, 2), ("a", 1, 1), ("a", 3, 1), ("a", 4, 1),
    ]
    assert hits[1].text == "Pot pot pot"
    assert retrieve("mint", sources, top_k=1)[0].line == 3
    assert retrieve("mint", sources, top_k=5)[-1].source_id == "z"


def test_contradiction_is_a_verdict_not_a_provider_error(provider, capsys):
    answer = "No thyme grows in the striped pot."
    provider.generate.return_value = GeneratedAnswer(
        answer=answer, citations=[{"source_id": "balcony-log", "line": 1, "quote": THYME}]
    )
    provider.assess.return_value = Assessment(
        verdict="contradicted", reason="The excerpt says thyme grows there."
    )
    assert cli.main(ARGS) == 1
    out, err = capsys.readouterr()
    assert not err
    assert json.loads(out)["verdict"] == "contradicted"
    provider.assess.assert_called_once_with(answer, THYME)
