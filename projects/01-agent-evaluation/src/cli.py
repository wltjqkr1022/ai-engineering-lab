"""Evaluate fixed answers or retrieve, generate and assess an answer to one question."""

import argparse
import json
import sys
from os import getenv
from pathlib import Path
from typing import Annotated, get_args

from pydantic import Field, TypeAdapter, ValidationError

from evaluator import (
    BLOCKED,
    AssessmentError,
    Candidate,
    Category,
    EvidenceVerdict,
    Identifier,
    Record,
    Result,
    Text,
    Verdict,
    evaluate,
)
from json_utils import parse_json
from openai_judge import OpenAIJudge
from rag import MAX_PASSAGES, GeneratedAnswer, evaluate_generated, retrieve
from reports import report_directory, write_reports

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


def _provider(parser: argparse.ArgumentParser, model: str) -> OpenAIJudge:
    api_key = getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        parser.error("--llm requires OPENAI_API_KEY")
    return OpenAIJudge(model, api_key)


def _run_rag(
    args: argparse.Namespace, sources: Sources, parser: argparse.ArgumentParser
) -> tuple[dict, str | None]:
    category = args.category or "garden"
    top_k = args.top_k or 2
    blocked = category == "private_diary"
    passages = [] if blocked else retrieve(args.rag, sources, top_k)
    generated = GeneratedAnswer(answer=None, citations=[])
    failed_stage = None
    if blocked:
        result = BLOCKED
    elif not passages:
        result = Result("no_evidence", "No passage shares a search term with the question.")
    else:
        provider = _provider(parser, args.model)
        stage = "generation"
        try:
            generated = provider.generate(args.rag, passages)
            stage = "assessment"
            result = evaluate_generated(generated, passages, provider)
        except AssessmentError as exc:
            print(f"ERROR {stage} | {exc}", file=sys.stderr)
            failed_stage = stage
            result = None

    report = {
        "question": args.rag,
        "category": category,
        "model": args.model,
        "top_k": top_k,
        "retrieved": [p.model_dump() for p in passages],
        **generated.model_dump(),
        "verdict": result.verdict if result else None,
        "reason": result.reason if result else f"No verdict because {failed_stage} failed.",
    }
    return report, failed_stage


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
            report, failed_stage = _run_rag(args, sources, parser)
        else:
            try:
                with report_directory(args.report_dir) as staging:
                    report, failed_stage = _run_rag(args, sources, parser)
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
