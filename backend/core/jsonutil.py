"""Helpers for introspecting ITR JSON instances: leaf flattening + PAN extraction."""
from __future__ import annotations

import re
from typing import Iterator

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
PAN_ANY = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")


def iter_leaves(obj, path: str = "") -> Iterator[tuple[str, object]]:
    """Yield (dotted_path, value) for every scalar leaf. Arrays use ``[i]``."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            child = f"{path}.{k}" if path else k
            yield from iter_leaves(v, child)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from iter_leaves(v, f"{path}[{i}]")
    else:
        yield path, obj


def numeric_leaves(obj, *, nonzero: bool = True) -> dict[str, float]:
    """All numeric leaves -> value. Booleans excluded; zeros optionally excluded."""
    out: dict[str, float] = {}
    for path, val in iter_leaves(obj):
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            if nonzero and val == 0:
                continue
            out[path] = float(val)
    return out


def generalize_path(path: str) -> str:
    """Replace array indices with ``[]`` so paths aggregate across clients."""
    return re.sub(r"\[\d+\]", "[]", path)


def assessee_pan(itr_json: dict) -> str | None:
    """Best-effort assessee PAN: prefer one under a *PersonalInfo* path, else most common."""
    candidates: dict[str, int] = {}
    personalinfo_pan = None
    for path, val in iter_leaves(itr_json):
        if isinstance(val, str) and PAN_RE.match(val):
            candidates[val] = candidates.get(val, 0) + 1
            if "PersonalInfo" in path and path.endswith(".PAN"):
                personalinfo_pan = val
    if personalinfo_pan:
        return personalinfo_pan
    if candidates:
        return max(candidates, key=candidates.get)
    return None


def form_of(itr_json: dict) -> str | None:
    itr = itr_json.get("ITR")
    if isinstance(itr, dict) and itr:
        return next(iter(itr.keys()))
    return None
