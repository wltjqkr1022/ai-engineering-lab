"""Load and validate the local source map and CLI case files."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from evaluator import Identifier, Text
from json_utils import parse_json

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
Sources = Annotated[dict[Identifier, Text], Field(min_length=1)]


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
