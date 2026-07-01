"""Schema-driven completion: make a partial ITR instance structurally schema-valid.

The official ITR schemas mark hundreds of numeric sub-totals as ``required``. Rather than
hand-author every one, emitters set only the *meaningful* values and this module fills the
rest with schema-appropriate defaults (0 for numbers, enum[0]/"" for strings, recursive for
objects). It also prunes keys forbidden by ``additionalProperties: false`` so a mis-named
field surfaces as a warning instead of an upload-blocking error.

This handles structural validity only; semantic correctness is the emitters' job.
"""
from __future__ import annotations

from typing import Any

from . import schema_loader as sl


def complete(instance: dict, form: str, *, prune: bool = True) -> tuple[dict, list[str]]:
    schema = sl.load_schema(form)
    warnings: list[str] = []

    def resolve(node: dict) -> dict:
        return sl._resolve(schema, node)

    def default_for(node: dict, depth: int) -> Any:
        node = resolve(node)
        if depth > 40:
            return None
        if "enum" in node:
            return node["enum"][0]
        t = node.get("type")
        if t in ("integer", "number"):
            return node.get("minimum", 0)
        if t == "boolean":
            return False
        if t == "string":
            return ""
        if t == "array":
            return []
        if t == "object" or "properties" in node:
            return _fill({}, node, depth + 1, "")
        return None

    def _fill(inst, node, depth, path) -> Any:
        node = resolve(node)
        t = node.get("type")
        if t == "array" or "items" in node:
            if not isinstance(inst, list):
                return inst
            return [_fill(el, node.get("items", {}), depth + 1, f"{path}[]") for el in inst]
        if t == "object" or "properties" in node:
            if not isinstance(inst, dict):
                inst = {}
            props = node.get("properties", {})
            addl = node.get("additionalProperties", True)
            if prune and addl is False and props:
                for k in list(inst.keys()):
                    if k not in props:
                        warnings.append(f"pruned non-schema key: {path}.{k}".lstrip("."))
                        inst.pop(k)
            for req in node.get("required", []):
                if req not in inst:
                    inst[req] = default_for(props.get(req, {}), depth + 1)
            for k, v in list(inst.items()):
                if k in props:
                    inst[k] = _fill(v, props[k], depth + 1, f"{path}.{k}")
            return inst
        return inst

    completed = _fill(instance, schema, 0, "")
    return completed, warnings
