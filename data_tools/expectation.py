"""Schema-first 'expectation' for an ITR schedule: what a correct block actually needs.

Top-down counterpart to the bottom-up parser. For a schedule (e.g. ScheduleS), it crosses
two sources of truth:
  * the official JSON Schema — every leaf, its type/enum, and whether it is `required`
    (required along the whole ancestor chain), and
  * the filed-JSON corpus — how often real returns of that form actually populate each leaf
    (and, for enums, the value distribution).

A field that is schema-required but corpus-populated ~0% is a skeleton default, not a mapping
target; a field populated often is something the Excel->IR->emitter path must produce. Use
this to build the to-do list for an area before touching the Excel side.

Run:  ./.venv/bin/python -m data_tools.expectation ITR2 ScheduleS
"""
from __future__ import annotations

import sys
import json
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core import config as cfg, jsonutil, schema_loader as sl  # noqa: E402


def _schedule_subschema(form: str, schedule: str) -> dict:
    sch = sl.load_schema(form)
    R = lambda n: sl._resolve(sch, n)
    body = R(R(R(sch)["properties"]["ITR"])["properties"][form])
    if schedule not in R(body).get("properties", {}):
        raise SystemExit(f"{schedule} not found in {form}. Available: "
                         f"{list(R(body)['properties'].keys())}")
    return sch, R(body["properties"][schedule])


def _schema_leaves(sch, node, path, req_chain, out, enums, depth=0):
    """Collect generalized leaf paths -> (type, required-along-chain); enums separately."""
    R = lambda n: sl._resolve(sch, n)
    node = R(node)
    if depth > 25:
        return
    props = node.get("properties")
    if isinstance(props, dict):
        req = set(node.get("required", []))
        for name, sub in props.items():
            _schema_leaves(sch, sub, f"{path}.{name}" if path else name,
                           req_chain and (name in req), out, enums, depth + 1)
        return
    items = node.get("items")
    if isinstance(items, dict):
        _schema_leaves(sch, items, f"{path}[]", req_chain, out, enums, depth + 1)
        return
    out[path] = (node.get("type", "?"), req_chain)
    if "enum" in node:
        enums[path] = node["enum"]


def _populated(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip() not in ("", "0")
    return bool(value)


def run(form: str, schedule: str) -> None:
    sch, sub = _schedule_subschema(form, schedule)
    leaves: dict[str, tuple] = {}
    enums: dict[str, list] = {}
    _schema_leaves(sch, sub, "", True, leaves, enums)

    # corpus population, keyed by the same generalized leaf paths
    pop = Counter()
    enum_dist: dict[str, Counter] = defaultdict(Counter)
    total = 0
    for jf in cfg.FILED_JSON_DIR.glob("*.json"):
        try:
            d = json.load(open(jf))
        except Exception:
            continue
        if jsonutil.form_of(d) != form:
            continue
        node = d["ITR"][form].get(schedule)
        if not isinstance(node, (dict, list)):
            continue
        total += 1
        seen = set()
        for p, v in jsonutil.iter_leaves(node):
            gp = jsonutil.generalize_path(p)
            if _populated(v):
                seen.add(gp)
                if gp in enums:
                    enum_dist[gp][v] += 1
        for gp in seen:
            pop[gp] += 1

    print(f"\n=== expectation: {form}.{schedule}  (corpus: {total} filings) ===")
    print(f"  {'leaf':52} {'req':4} {'type':8} {'pop%':>5}")
    rows = sorted(leaves.items(), key=lambda kv: (-pop[kv[0]], kv[0]))
    for path, (typ, req) in rows:
        c = pop.get(path, 0)
        pct = (100 * c // total) if total else 0
        flag = "REQ" if req else ""
        star = "  <-- map" if pct >= 15 else ("  (rare)" if 0 < pct < 15 else "")
        print(f"  {path:52} {flag:4} {str(typ):8} {pct:4}%{star}")
    if enums:
        print("\n  -- enum domains (corpus distribution) --")
        for path, vals in enums.items():
            dist = dict(enum_dist[path].most_common(6))
            print(f"  {path}\n      allowed={vals}\n      used={dist}")


if __name__ == "__main__":
    form = sys.argv[1] if len(sys.argv) > 1 else "ITR2"
    schedule = sys.argv[2] if len(sys.argv) > 2 else "ScheduleS"
    run(form, schedule)
