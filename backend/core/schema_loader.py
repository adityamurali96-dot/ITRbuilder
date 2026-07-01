"""Load the AY26-27 ITR JSON Schemas and use them as the source of truth.

Two jobs:
  1. validate(instance, form)  -> list of schema violations (Draft-04).
  2. field_index(form)         -> resolved {dotted_path: {type, enum, ...}} so emitters
     can target real paths and map firm values onto the schema's enums (state codes,
     account types, nature-of-employment, ...).
"""
from __future__ import annotations

import functools
import json
from typing import Any, Iterator

import jsonschema
from jsonschema import Draft4Validator

from . import config as cfg


@functools.lru_cache(maxsize=None)
def load_schema(form: str) -> dict:
    path = cfg.SCHEMA_FILES[form.upper()]
    with open(path) as fh:
        return json.load(fh)


@functools.lru_cache(maxsize=None)
def _validator(form: str) -> Draft4Validator:
    return Draft4Validator(load_schema(form))


def validate(instance: dict, form: str) -> list[dict]:
    """Return a list of {path, message, validator} for each schema violation."""
    errors = []
    for err in sorted(_validator(form).iter_errors(instance), key=lambda e: list(e.path)):
        errors.append(
            {
                "path": "/".join(str(p) for p in err.path),
                "message": err.message,
                "validator": err.validator,
            }
        )
    return errors


def is_valid(instance: dict, form: str) -> bool:
    return _validator(form).is_valid(instance)


# --- Ref resolution & field/enum index ------------------------------------------

def _resolve(schema: dict, node: dict) -> dict:
    """Resolve a single ``$ref`` against the schema's local definitions."""
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < 50:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            break
        target: Any = schema
        for part in ref.lstrip("#/").split("/"):
            target = target[part]
        node = target
        seen += 1
    return node


def walk(form: str, max_depth: int = 12) -> Iterator[tuple[str, dict]]:
    """Yield (dotted_path, resolved_subschema) for every object property / array item.

    Refs are resolved; recursion is depth-bounded and cycle-guarded so self-referential
    schemas terminate. Array elements are addressed with ``[]``.
    """
    schema = load_schema(form)

    def _walk(node: dict, path: str, depth: int, stack: frozenset[int]) -> Iterator[tuple[str, dict]]:
        node = _resolve(schema, node)
        if not isinstance(node, dict) or depth > max_depth:
            return
        nid = id(node)
        if nid in stack:
            return
        stack = stack | {nid}
        props = node.get("properties")
        if isinstance(props, dict):
            for name, sub in props.items():
                child = f"{path}.{name}" if path else name
                rsub = _resolve(schema, sub)
                yield child, rsub
                yield from _walk(rsub, child, depth + 1, stack)
        items = node.get("items")
        if isinstance(items, dict):
            child = f"{path}[]"
            ritems = _resolve(schema, items)
            yield from _walk(ritems, child, depth + 1, stack)

    yield from _walk(schema, "", 0, frozenset())


@functools.lru_cache(maxsize=None)
def field_index(form: str) -> dict[str, dict]:
    """Best-effort flattened index: dotted_path -> {type, enum?}.

    First occurrence wins (shallowest). Useful for emitter targeting and enum mapping.
    """
    index: dict[str, dict] = {}
    for path, node in walk(form):
        if path in index:
            continue
        entry: dict = {}
        if "type" in node:
            entry["type"] = node["type"]
        if "enum" in node:
            entry["enum"] = node["enum"]
        if "maxLength" in node:
            entry["maxLength"] = node["maxLength"]
        index[path] = entry
    return index


def enum_for(form: str, dotted_path: str) -> list | None:
    return field_index(form).get(dotted_path, {}).get("enum")
