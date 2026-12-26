"""Publish a JSON and Markdown pair for one RAG question."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory


def _require_new(path: Path) -> None:
    if path.exists() or path.is_symlink():
        raise FileExistsError("choose a new directory for each run")


@contextmanager
def report_directory(destination: Path) -> Iterator[Path]:
    """Prepare a staging directory before model calls and publish it in one rename."""
    _require_new(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".rag-") as temporary:
        staging = Path(temporary)
        yield staging
        _require_new(destination)
        staging.rename(destination)


def _block(text: str) -> str:
    """Keep untrusted multiline text inside a fence longer than any embedded fence."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c if c.isprintable() or c == "\n" else ascii(c)[1:-1] for c in text)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def _markdown(data: dict) -> str:
    counts = data["summary"]
    verdicts = ", ".join(
        f"`{name}` ({count})" for name, count in counts["verdict_counts"].items()
    )
    parts = [
        "# RAG evaluation",
        f"**Status** `{data['status']}` · **Created** {data['created_at_utc']}",
        "| Cases | Completed | Errors | Retrieved | Citations |\n"
        "| ---: | ---: | ---: | ---: | ---: |\n"
        f"| {counts['cases']} | {counts['completed']} | {counts['errors']} "
        f"| {counts['retrieved']} | {counts['citations']} |",
        f"**Verdicts** {verdicts or 'None'}",
        f"## Case `{data['case_id']}`",
        f"**Category** `{data['category']}` · **Retrieval limit** {data['top_k']}",
        "### Model", _block(data["model"]),
        "### Question", _block(data["question"]),
        "### Answer", _block(data["answer"]) if data["answer"] is not None else "None",
    ]
    if data["failed_stage"]:
        parts.append(f"**Failed stage** `{data['failed_stage']}`")
    parts.extend(["### Reason", _block(data["reason"])])
    for heading, key, field in (
        ("Retrieved passages", "retrieved", "text"),
        ("Citations", "citations", "quote"),
    ):
        parts.append(f"### {heading}")
        if not data[key]:
            parts.append("None")
        for index, item in enumerate(data[key], start=1):
            label = f"**{index}.** `{item['source_id']}` line {item['line']}"
            if "score" in item:
                label += f" · score {item['score']}"
            parts.extend([label, _block(item[field])])
    return "\n\n".join(parts) + "\n"


def write_reports(directory: Path, result: dict, failed_stage: str | None) -> None:
    identity = f"{result['category']}\n{result['question']}".encode("utf-8")
    data = {
        "schema_version": 1,
        "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "case_id": "rag-" + sha256(identity).hexdigest()[:16],
        "status": "error" if failed_stage else "completed",
        "failed_stage": failed_stage,
        "summary": {
            "cases": 1,
            "completed": int(failed_stage is None),
            "errors": int(failed_stage is not None),
            "verdict_counts": {} if failed_stage else {result["verdict"]: 1},
            "retrieved": len(result["retrieved"]),
            "citations": len(result["citations"]),
        },
        **result,
    }
    (directory / "report.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (directory / "report.md").write_text(_markdown(data), encoding="utf-8")
