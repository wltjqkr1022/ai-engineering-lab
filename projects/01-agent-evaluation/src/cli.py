"""Evaluate fixed answers in local JSON files."""

import argparse
import json
from pathlib import Path
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from evaluator import Candidate, Identifier, Record, Text, Verdict, evaluate

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class Case(Record):
    candidate: Candidate
    expected: Verdict


Sources = Annotated[dict[Identifier, Text], Field(min_length=1)]
Cases = Annotated[dict[Identifier, Case], Field(min_length=1)]


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def load(path: Path, schema):
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        return TypeAdapter(schema).validate_python(data)
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, error["loc"])) or "root"
        raise ValueError(f"{path} ({field}): {error['msg']}") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources", type=Path, default=FIXTURES / "sources.json",
        help="JSON source map (defaults to fixtures/sources.json)",
    )
    parser.add_argument(
        "--cases", type=Path, default=FIXTURES / "cases.json",
        help="JSON evaluation cases (defaults to fixtures/cases.json)",
    )
    args = parser.parse_args()

    try:
        sources = load(args.sources, Sources)
        cases = load(args.cases, Cases)
    except ValueError as exc:
        parser.error(str(exc))

    matched = 0
    for case_id, case in cases.items():
        result = evaluate(case.candidate, sources)
        if result.verdict == case.expected:
            matched += 1
            status = f"PASS {case_id} | {result.verdict}"
        else:
            status = f"FAIL {case_id} | {result.verdict} (expected {case.expected})"
        print(f"{status} | {result.reason}")

    print(f"{matched}/{len(cases)} matched")
    return 0 if matched == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
