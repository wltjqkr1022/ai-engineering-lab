"""Decode fixture and provider JSON without silently overwriting duplicate keys."""

import json


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def parse_json(data: str | bytes):
    return json.loads(data, object_pairs_hook=_unique_keys)
