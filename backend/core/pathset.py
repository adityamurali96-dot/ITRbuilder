"""Tiny helpers to build nested JSON at dotted paths and to fan one value to many.

Emitters describe output as flat ``"A.B.C"`` assignments; these helpers materialise the
nested dict. ``[]`` is not handled here (arrays are built explicitly by emitters); paths
are plain object keys.
"""
from __future__ import annotations

from typing import Any


def set_path(root: dict, dotted: str, value: Any) -> None:
    """Set ``root[a][b][c] = value`` for ``dotted = "a.b.c"``, creating dicts as needed."""
    parts = dotted.split(".")
    node = root
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


def fan_out(root: dict, paths: list[str], value: Any) -> None:
    """Assign the same value to several paths (the one-line -> many-fields pattern)."""
    for p in paths:
        set_path(root, p, value)


def rupees(value: float | int | None) -> int:
    """Round to the nearest rupee (ITR JSON carries integer amounts)."""
    if value is None:
        return 0
    return int(round(float(value)))
