import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

import cli
import rag
from evaluator import Assessment, AssessmentError
from rag import GeneratedAnswer

EXAMPLE = json.loads((cli.FIXTURES / "rag_example.json").read_text(encoding="utf-8"))
ARGS = ["--llm", "--rag", EXAMPLE["question"], "--model", "demo-model"]


@pytest.fixture
def provider(monkeypatch):
    client = Mock()
    client.generate.return_value = GeneratedAnswer.model_validate(EXAMPLE["generation"])
    client.assess.return_value = Assessment.model_validate(EXAMPLE["assessment"])
    monkeypatch.setattr(cli, "getenv", lambda *args: "fake-key-for-tests")
    monkeypatch.setattr(cli, "OpenAIJudge", lambda model, api_key: client)
    return client


def read_pair(directory):
    assert {p.name for p in directory.iterdir()} == {"report.json", "report.md"}
    data = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    markdown = (directory / "report.md").read_text(encoding="utf-8")
    return data, markdown


def test_report_pair_uses_one_rag_run(tmp_path, provider, capsys, monkeypatch):
    destination = tmp_path / "reports" / "garden"
    retrieve = Mock(wraps=rag.retrieve)
    monkeypatch.setattr(rag, "retrieve", retrieve)
    assert cli.main([*ARGS, "--report-dir", str(destination)]) == 0
    out, err = capsys.readouterr()
    assert not err
    retrieve.assert_called_once()
    provider.generate.assert_called_once()
    provider.assess.assert_called_once()

    data, md = read_pair(destination)
    assert json.loads(out).items() <= data.items()
    assert data["status"] == "completed" and data["failed_stage"] is None
    assert data["summary"] == {
        "cases": 1, "completed": 1, "errors": 0, "verdict_counts": {"supported": 1},
        "retrieved": 2, "citations": 2,
    }
    assert datetime.fromisoformat(data["created_at_utc"]).utcoffset() == timedelta(0)
    assert data["case_id"] and data["case_id"] in md
    assert data["created_at_utc"] in md
    assert data["question"] == EXAMPLE["question"]
    assert data["answer"] == EXAMPLE["generation"]["answer"]
    assert data["verdict"] == "supported"
    assert data["reason"] == EXAMPLE["assessment"]["reason"]
    for field in ("question", "answer", "reason", "model", "category"):
        assert data[field] in md
    assert "| 1 | 1 | 0 | 2 | 2 |" in md
    assert "`supported`" in md
    for source_id in ("balcony-log", "watering-card"):
        assert md.count(f"`{source_id}` line 1") == 2
    for p in data["retrieved"]:
        assert p["text"] in md and p["score"] == 3
    for c in data["citations"]:
        assert c["quote"] in md
    assert "fake-key-for-tests" not in md + str(data)


def test_reporting_is_opt_in_and_keeps_original_stdout(tmp_path, monkeypatch, provider, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(ARGS) == 0
    original = capsys.readouterr()
    assert not list(tmp_path.iterdir())
    assert "summary" not in json.loads(original.out)
    assert cli.main([*ARGS, "--report-dir", "run-a"]) == 0
    assert capsys.readouterr() == original
    assert cli.main([*ARGS, "--report-dir", "run-b"]) == 0
    first, _ = read_pair(tmp_path / "run-a")
    second, _ = read_pair(tmp_path / "run-b")
    assert first["case_id"] == second["case_id"]


@pytest.mark.parametrize("stage", ["generation", "assessment"])
def test_provider_failure_saves_incomplete_run_without_raw_errors(tmp_path, provider, capsys, stage):
    destination = tmp_path / stage
    method = provider.generate if stage == "generation" else provider.assess
    method.side_effect = AssessmentError("raw provider error Authorization: Bearer private-token")
    assert cli.main([*ARGS, "--report-dir", str(destination)]) == 3
    out, err = capsys.readouterr()
    assert not out and f"ERROR {stage}" in err

    data, md = read_pair(destination)
    assert data["status"] == "error" and data["failed_stage"] == stage
    assert data["verdict"] is None and data["summary"]["verdict_counts"] == {}
    assert data["summary"]["completed"] == 0 and data["summary"]["errors"] == 1
    assert data["summary"]["retrieved"] == 2
    assert stage in md and data["reason"] in md
    if stage == "generation":
        assert data["answer"] is None and not data["citations"]
        provider.assess.assert_not_called()
    else:
        assert data["answer"] == EXAMPLE["generation"]["answer"]
        assert data["citations"] == EXAMPLE["generation"]["citations"]
    for secret in ("raw provider error", "Authorization", "private-token", "fake-key-for-tests"):
        assert secret not in str(data) + md


@pytest.mark.parametrize("verdict", ["no_evidence", "blocked", "abstained", "not_retrieved"])
def test_non_supported_decision_is_complete(tmp_path, provider, verdict):
    destination = tmp_path / verdict
    args = ARGS.copy()
    if verdict == "no_evidence":
        args[2] = "Orchids?"
    elif verdict == "blocked":
        args.extend(["--category", "private_diary"])
    elif verdict == "abstained":
        provider.generate.return_value = GeneratedAnswer(answer=None, citations=[])
    else:
        args.extend(["--top-k", "1"])

    assert cli.main([*args, "--report-dir", str(destination)]) == 1

    data, md = read_pair(destination)
    assert data["status"] == "completed" and data["verdict"] == verdict
    assert data["summary"]["verdict_counts"] == {verdict: 1}
    assert data["summary"]["completed"] == 1 and data["summary"]["errors"] == 0
    assert verdict in md and data["reason"] in md
    provider.assess.assert_not_called()


def test_unicode_and_multiline_text_stay_inside_markdown_blocks(tmp_path, provider):
    destination = tmp_path / "보고서"
    question = "Thyme?\n```\n## 가짜 제목 | <b>허브</b>"
    answer = "타임 🌱\n````\n![image](dummy)\n\x1b[31m"
    provider.generate.return_value = GeneratedAnswer(
        answer=answer, citations=EXAMPLE["generation"]["citations"][:1]
    )
    provider.assess.return_value = Assessment(verdict="contradicted", reason="내용 | 불일치")
    assert cli.main(["--llm", "--rag", question, "--report-dir", str(destination)]) == 1
    data, md = read_pair(destination)
    assert data["answer"] == answer and data["question"] == question
    assert "타임 🌱" in (destination / "report.json").read_text(encoding="utf-8")
    assert "`" * 4 + "text\n" + question + "\n" + "`" * 4 in md
    assert "`" * 5 + "text\n" + answer.replace("\x1b", "\\x1b") + "\n" + "`" * 5 in md
    assert "\x1b" not in md
    assert "내용 | 불일치" in md and "contradicted" in md


def test_report_destination_requires_rag(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["--report-dir", str(tmp_path / "unused")])
    assert error.value.code == 2
    assert "--report-dir requires --rag" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("kind", ["old-run", "file", "file-parent", "empty-dir", "symlink"])
def test_bad_destination_fails_before_provider(tmp_path, provider, capsys, kind):
    destination = tmp_path / "run"
    if kind == "old-run":
        destination.mkdir()
        (destination / "report.json").write_text("original JSON")
        (destination / "report.md").write_text("original Markdown")
    elif kind == "empty-dir":
        destination.mkdir()
    elif kind == "symlink":
        destination.symlink_to(tmp_path / "missing")
    else:
        destination.write_text("keep")
        if kind == "file-parent":
            destination /= "nested"
    assert cli.main([*ARGS, "--report-dir", str(destination)]) == 4
    out, err = capsys.readouterr()
    assert not out and "ERROR report" in err and str(destination) in err
    provider.generate.assert_not_called()
    provider.assess.assert_not_called()
    if kind == "old-run":
        assert (destination / "report.json").read_text() == "original JSON"
        assert (destination / "report.md").read_text() == "original Markdown"
    elif kind == "symlink":
        assert destination.is_symlink() and not (tmp_path / "missing").exists()
    elif kind == "empty-dir":
        assert not list(destination.iterdir())
    else:
        assert (tmp_path / "run").read_text() == "keep"


@pytest.mark.parametrize("failure", ["report.json", "report.md", "rename"])
def test_failed_write_or_publish_leaves_no_partial_pair(
    tmp_path, provider, monkeypatch, capsys, failure
):
    destination = tmp_path / "attempt"
    original_write = Path.write_text

    def write(path, *args, **kwargs):
        if path.name == failure:
            original_write(path, "truncated")
            raise OSError("disk full")
        return original_write(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write)
    if failure == "rename":
        monkeypatch.setattr(Path, "rename", Mock(side_effect=OSError("rename failed")))

    assert cli.main([*ARGS, "--report-dir", str(destination)]) == 4
    out, err = capsys.readouterr()
    assert not out and "ERROR report" in err
    assert not list(tmp_path.iterdir())
    provider.generate.assert_called_once()
    provider.assess.assert_called_once()


def test_another_run_finishing_first_is_preserved(tmp_path, provider):
    destination = tmp_path / "shared"

    def finish_first(*args):
        destination.mkdir()
        (destination / "report.json").write_text("first")
        return Assessment(verdict="supported", reason="The notes agree.")

    provider.assess.side_effect = finish_first
    assert cli.main([*ARGS, "--report-dir", str(destination)]) == 4
    assert (destination / "report.json").read_text() == "first"
    assert not (destination / "report.md").exists()
    assert list(tmp_path.iterdir()) == [destination]


def test_missing_configuration_cleans_staging_before_exit(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "getenv", lambda *args: "")
    with pytest.raises(SystemExit) as error:
        cli.main([*ARGS, "--report-dir", str(tmp_path / "run")])
    assert error.value.code == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
