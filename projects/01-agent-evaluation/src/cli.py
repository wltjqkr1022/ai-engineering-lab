"""Evaluate fixed answers or retrieve, generate and assess an answer to one question."""

import argparse
import json
import sys
from os import getenv
from pathlib import Path
from typing import Annotated, get_args

from pydantic import Field, ValidationError

from evaluator import (
    AssessmentError,
    Candidate,
    Category,
    EvidenceVerdict,
    Identifier,
    Record,
    Verdict,
    evaluate,
)
from inputs import FIXTURES, Sources, load
from openai_judge import DEFAULT_MODEL, OpenAIJudge
from rag import MAX_PASSAGES, RagQuery, run_rag
from reports import report_directory, write_reports


class Case(Record):
    candidate: Candidate
    expected: Verdict
    expected_llm: EvidenceVerdict | None = None


Cases = Annotated[dict[Identifier, Case], Field(min_length=1)]


def _provider(parser: argparse.ArgumentParser, model: str) -> OpenAIJudge:
    api_key = getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        parser.error("--llm requires OPENAI_API_KEY")
    return OpenAIJudge(model, api_key)


def _run_rag(
    query: RagQuery, model: str, sources: Sources, parser: argparse.ArgumentParser
) -> tuple[dict, str | None]:
    report, failure = run_rag(query, sources, model, lambda: _provider(parser, model))
    if failure:
        print(f"ERROR {failure.stage} | {failure.message}", file=sys.stderr)
        return report, failure.stage
    return report, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--sources", type=Path, default=FIXTURES / "sources.json",
        help="JSON source map (defaults to fixtures/sources.json)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--cases", type=Path, default=FIXTURES / "cases.json",
        help="JSON evaluation cases (defaults to fixtures/cases.json)",
    )
    mode.add_argument(
        "--rag", metavar="QUESTION",
        help="With --llm, send a question and retrieved passages to OpenAI, then judge the answer",
    )
    parser.add_argument(
        "--report-dir", type=Path,
        help="Save report.json and report.md for --rag in a new directory",
    )
    parser.add_argument(
        "--top-k", type=int, choices=range(1, MAX_PASSAGES + 1),
        help="Maximum passages to retrieve for --rag (default 2)",
    )
    parser.add_argument(
        "--category", choices=get_args(Category), help="Request category for --rag (default garden)",
    )
    parser.add_argument(
        "--llm", action="store_true",
        help="Send eligible answers and verified quotes to OpenAI for assessment",
    )
    parser.add_argument("--model", help=f"OpenAI model for --llm (default {DEFAULT_MODEL})")
    args = parser.parse_args(argv)
    if args.model is not None and (not args.llm or not args.model.strip()):
        parser.error("--model requires --llm and a nonblank model name")
    args.model = (args.model or DEFAULT_MODEL).strip()
    if args.rag is not None:
        if not args.rag.strip() or not args.llm:
            parser.error("--rag requires --llm and a nonblank question")
        try:
            query = RagQuery(
                question=args.rag, category=args.category or "garden", top_k=args.top_k or 2,
            )
        except ValidationError:
            # Undecodable argument bytes arrive as lone surrogates. Do not echo them.
            parser.error("--rag must be valid Unicode text")
    elif args.report_dir is not None:
        parser.error("--report-dir requires --rag")
    elif args.top_k is not None or args.category is not None:
        parser.error("--top-k and --category require --rag")

    try:
        sources = load(args.sources, Sources)
        cases = load(args.cases, Cases) if args.rag is None else None
    except ValueError as exc:
        parser.error(str(exc))

    if cases is None:
        if args.report_dir is None:
            report, failed_stage = _run_rag(query, args.model, sources, parser)
        else:
            try:
                with report_directory(args.report_dir) as staging:
                    report, failed_stage = _run_rag(query, args.model, sources, parser)
                    write_reports(staging, report, failed_stage)
            except (OSError, UnicodeError) as exc:
                print(f"ERROR report | {args.report_dir} | {exc}", file=sys.stderr)
                return 4
        if failed_stage:
            return 3
        print(json.dumps(report, indent=2))
        return 0 if report["verdict"] == "supported" else 1

    judge = _provider(parser, args.model) if args.llm else None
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
