"""Evaluate fixed answers in local JSON files."""

import argparse
import sys
from os import getenv
from pathlib import Path
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from evaluator import (
    AssessmentError,
    Candidate,
    EvidenceVerdict,
    Identifier,
    Record,
    Text,
    Verdict,
    evaluate,
)
from json_utils import parse_json
from openai_judge import OpenAIJudge

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DEFAULT_MODEL = "gpt-5.4-mini"


class Case(Record):
    candidate: Candidate
    expected: Verdict
    expected_llm: EvidenceVerdict | None = None


Sources = Annotated[dict[Identifier, Text], Field(min_length=1)]
Cases = Annotated[dict[Identifier, Case], Field(min_length=1)]


def load(path: Path, schema):
    try:
        data = parse_json(path.read_text(encoding="utf-8"))
        return TypeAdapter(schema).validate_python(data)
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, error["loc"])) or "root"
        raise ValueError(f"{path} ({field}): {error['msg']}") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--sources", type=Path, default=FIXTURES / "sources.json",
        help="JSON source map (defaults to fixtures/sources.json)",
    )
    parser.add_argument(
        "--cases", type=Path, default=FIXTURES / "cases.json",
        help="JSON evaluation cases (defaults to fixtures/cases.json)",
    )
    parser.add_argument(
        "--llm", action="store_true",
        help="Send eligible answers and verified quotes to OpenAI for assessment",
    )
    parser.add_argument("--model", help=f"OpenAI model for --llm (default {DEFAULT_MODEL})")
    args = parser.parse_args(argv)
    if args.model is not None and (not args.llm or not args.model.strip()):
        parser.error("--model requires --llm and a nonblank model name")

    try:
        sources = load(args.sources, Sources)
        cases = load(args.cases, Cases)
    except ValueError as exc:
        parser.error(str(exc))

    judge = None
    if args.llm:
        api_key = getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            parser.error("--llm requires OPENAI_API_KEY")
        judge = OpenAIJudge((args.model or DEFAULT_MODEL).strip(), api_key)

    matched = 0
    for case_id, case in cases.items():
        try:
            result = evaluate(case.candidate, sources, judge=judge)
        except AssessmentError as exc:
            print(f"ERROR {case_id} | {exc}", file=sys.stderr)
            return 3

        expected = case.expected_llm if args.llm and case.expected_llm else case.expected
        if result.verdict == expected:
            matched += 1
            status = f"PASS {case_id} | {result.verdict}"
        else:
            status = f"FAIL {case_id} | {result.verdict} (expected {expected})"
        print(f"{status} | {result.reason}")

    print(f"{matched}/{len(cases)} matched")
    return 0 if matched == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
