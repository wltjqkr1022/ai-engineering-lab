import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cases():
    return json.loads((PROJECT / "fixtures" / "cases.json").read_text(encoding="utf-8"))


def run_cli(*args):
    return subprocess.run(
        [sys.executable, PROJECT / "src" / "cli.py", *args],
        capture_output=True,
        text=True,
        env={},
    )


def test_demo_without_credentials():
    run = run_cli()

    assert run.returncode == 0, run.stderr
    assert run.stderr == ""
    assert "7/7 matched" in run.stdout
    for case, verdict in [
        ("striped-pot", "supported"),
        ("unlisted-notebook", "unknown_source"),
        ("changed-day", "invalid_quote"),
        ("unrelated-quote", "unsupported"),
        ("uncited-height", "missing_evidence"),
        ("unknown-height", "abstained"),
        ("diary-entry", "blocked"),
    ]:
        assert f"PASS {case} | {verdict} | " in run.stdout


def test_wrong_label_does_not_change_the_verdict_or_stop_the_run(tmp_path, cases):
    cases["striped-pot"]["expected"] = "blocked"
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")

    run = run_cli("--cases", path)

    assert run.returncode == 1
    assert "FAIL striped-pot | supported (expected blocked)" in run.stdout
    assert "PASS diary-entry" in run.stdout
    assert "6/7 matched" in run.stdout


def test_custom_corpus_replaces_default_sources(tmp_path):
    path = tmp_path / "sources.json"
    path.write_text('{"balcony-log": "The striped pot is empty."}', encoding="utf-8")

    run = run_cli("--sources", path)

    assert run.returncode == 1
    assert "FAIL striped-pot | invalid_quote" in run.stdout
    assert "FAIL changed-day | unknown_source" in run.stdout


@pytest.mark.parametrize(
    "option,content",
    [
        ("--cases", b"{"),
        ("--cases", b"\xff"),
        ("--cases", b"{}"),
        ("--cases", b'{"no-candidate": {"expected": "blocked"}}'),
        ("--sources", b"[]"),
        ("--sources", b"{}"),
        ("--sources", b'{"pot": "   "}'),
        ("--sources", b'{"pot": "Mint", "pot": "Chives"}'),
        ("--sources", b'{"": "Mint"}'),
    ],
)
def test_invalid_input_reports_path_without_partial_results(tmp_path, option, content):
    path = tmp_path / "invalid.json"
    path.write_bytes(content)

    run = run_cli(option, path)

    assert run.returncode == 2
    assert str(path) in run.stderr
    assert "Traceback" not in run.stderr
    assert run.stdout == ""


def test_missing_file_reports_path(tmp_path):
    path = tmp_path / "missing.json"

    run = run_cli("--cases", path)

    assert run.returncode == 2
    assert str(path) in run.stderr
    assert "Traceback" not in run.stderr


@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("expected", "wrong-label"),
        ("category", "unspecified"),
        ("question", "  "),
        ("answer", 42),
        ("answer", None),  # Cannot cite evidence for an absent answer.
        ("citation", {"source_id": "balcony-log"}),
        ("citation", {"source_id": "balcony-log", "quote": "  "}),
        ("citation", {"source_id": "bad id", "quote": "Mint"}),
        ("unexpected_field", True),
    ],
)
def test_invalid_later_case_prevents_partial_output(tmp_path, cases, field, bad_value):
    case = cases["changed-day"]
    target = case if field == "expected" else case["candidate"]
    target[field] = bad_value
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")

    run = run_cli("--cases", path)

    assert run.returncode == 2
    assert "changed-day" in run.stderr
    assert "Traceback" not in run.stderr
    assert run.stdout == ""


def test_bad_source_identifies_field_without_printing_contents(tmp_path):
    path = tmp_path / "sources.json"
    path.write_text('{"window": ["Mint by the window."]}', encoding="utf-8")

    run = run_cli("--sources", path)

    assert run.returncode == 2
    assert "window" in run.stderr
    assert "Mint by the window." not in run.stderr
