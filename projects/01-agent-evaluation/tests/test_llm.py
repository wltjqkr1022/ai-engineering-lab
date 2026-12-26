import json
import subprocess
import sys
from pathlib import Path

import pytest

import cli
import evaluator
from evaluator import Candidate, Citation, evaluate

PROJECT = Path(__file__).resolve().parents[1]
QUOTE = "Thyme grows in the striped pot."
PARAPHRASE = "The striped pot contains thyme."


class FakeJudge:
    def __init__(self):
        self.calls = []

    def assess(self, answer, quote):
        self.calls.append((answer, quote))
        verdict, reason = {
            PARAPHRASE: ("supported", "Both describe thyme in the striped pot."),
            "No thyme grows in the striped pot.": (
                "contradicted", "The excerpt says thyme grows there."
            ),
            "The thyme was planted in June.": (
                "insufficient_evidence", "The planting month is absent."
            ),
        }[answer]
        return evaluator.Assessment(verdict=verdict, reason=reason)


@pytest.mark.parametrize(
    "changes,verdict",
    [
        ({"category": "private_diary"}, "blocked"),
        ({"answer": None, "citation": None}, "abstained"),
        ({"citation": None}, "missing_evidence"),
        ({"citation": Citation(source_id="lost", quote=QUOTE)}, "unknown_source"),
        ({"citation": Citation(source_id="pot", quote=QUOTE.lower())}, "invalid_quote"),
    ],
)
def test_deterministic_gates_never_call_the_judge(changes, verdict):
    fields = dict(
        question="What is in the pot?",
        category="garden",
        answer=PARAPHRASE,
        citation=Citation(source_id="pot", quote=QUOTE),
    )
    judge = FakeJudge()
    result = evaluate(Candidate(**(fields | changes)), {"pot": QUOTE}, judge=judge)
    assert result.verdict == verdict
    assert judge.calls == []


def test_judge_receives_only_answer_and_verified_excerpt():
    candidate = Candidate(
        category="garden",
        question="What is planted?",
        answer=PARAPHRASE,
        citation=Citation(source_id="pot", quote=QUOTE),
    )
    sources = {"pot": f"An uncited sentence. {QUOTE}", "other": "Unrelated note."}
    judge = FakeJudge()
    assert evaluate(candidate, sources).verdict == "unsupported"
    result = evaluate(candidate, sources, judge=judge)
    assert result.verdict == "supported"
    assert judge.calls == [(PARAPHRASE, QUOTE)]


@pytest.mark.parametrize(
    "args,diagnostic",
    [
        (["--llm"], "OPENAI_API_KEY"),
        (["--model", "example"], "--llm"),
        (["--llm", "--model", "   "], "--model"),
    ],
)
def test_llm_configuration_errors(args, diagnostic):
    run = subprocess.run(
        [sys.executable, PROJECT / "src" / "cli.py", *args],
        capture_output=True, text=True, env={},
    )
    assert run.returncode == 2
    assert diagnostic in run.stderr
    assert "Traceback" not in run.stderr
    assert not run.stdout


def test_cli_with_fake_provider(monkeypatch, capsys):
    cases = PROJECT / "fixtures" / "llm_cases.json"
    judge = FakeJudge()
    monkeypatch.setattr(cli, "OpenAIJudge", lambda model, api_key: judge)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    assert cli.main(["--cases", str(cases), "--llm", "--model", "test-model"]) == 0
    out, err = capsys.readouterr()
    assert not err
    assert "PASS paraphrase | supported | Both describe thyme" in out
    assert "PASS negated-claim | contradicted |" in out
    assert "PASS planting-month | insufficient_evidence |" in out
    assert "3/3 matched" in out
    assert judge.calls == [
        (PARAPHRASE, QUOTE),
        ("No thyme grows in the striped pot.", QUOTE),
        ("The thyme was planted in June.", QUOTE),
    ]


def test_llm_expectation_does_not_drive_judgment(tmp_path, monkeypatch, capsys):
    cases = json.loads((PROJECT / "fixtures" / "llm_cases.json").read_text())
    cases["paraphrase"]["expected_llm"] = "contradicted"
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases))
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr(cli, "OpenAIJudge", lambda model, api_key: FakeJudge())
    assert cli.main(["--llm", "--cases", str(path)]) == 1
    out = capsys.readouterr().out
    assert "FAIL paraphrase | supported (expected contradicted)" in out
    assert "2/3 matched" in out


def test_offline_mode_never_reads_credentials_or_builds_a_judge(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected access to LLM configuration in offline mode")

    monkeypatch.setattr(cli, "getenv", unexpected)
    monkeypatch.setattr(cli, "OpenAIJudge", unexpected)
    path = PROJECT / "fixtures" / "llm_cases.json"
    assert cli.main(["--cases", str(path)]) == 0
    out = capsys.readouterr().out
    assert "PASS paraphrase | unsupported" in out
    assert "3/3 matched" in out


def test_invalid_case_file_prevents_credential_access(tmp_path, monkeypatch):
    path = tmp_path / "bad.json"
    cases = json.loads((PROJECT / "fixtures" / "llm_cases.json").read_text())
    cases["planting-month"]["expected_llm"] = "unknown_verdict"
    path.write_text(json.dumps(cases))

    monkeypatch.setattr(cli, "getenv", lambda *args: pytest.fail("Read credentials"))
    with pytest.raises(SystemExit) as error:
        cli.main(["--llm", "--cases", str(path)])
    assert error.value.code == 2
