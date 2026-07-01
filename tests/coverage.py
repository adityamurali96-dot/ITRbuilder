"""Source coverage: of the amounts in each computation, how many get FILLED into the JSON?

The success criterion here is the firm's, not a match against the filed return: every amount
in the computation should either map to a field or be flagged for the user as "not filled"
(a warning is acceptable). So this measures, per form and per income head, how many
amount-bearing lines the adapter mapped vs left unmapped, and aggregates the most common
unmapped labels — the worklist of things still worth a mapping rule (everything else is a
legitimate review warning).

Capital-gains lines are excluded (out of scope). Run:
  ./.venv/bin/python -m tests.coverage            # all heads
  ./.venv/bin/python -m tests.coverage SALARY HOUSE_PROPERTY
"""
from __future__ import annotations

import sys
import json
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.adapters.computation import ComputationAdapter   # noqa: E402
from backend.core import config as cfg, jsonutil, sheets, xlsx_reader  # noqa: E402
from backend.core.ir import MapStatus, Regime                  # noqa: E402

IN_SCOPE_FORMS = {"ITR1", "ITR2", "ITR3", "ITR4"}
SKIP_HEADS = {"CAPITAL_GAINS"}


def _form_index() -> dict[str, str]:
    idx = {}
    for jf in cfg.FILED_JSON_DIR.glob("*.json"):
        try:
            d = json.load(open(jf))
        except Exception:
            continue
        pan = jsonutil.assessee_pan(d)
        form = jsonutil.form_of(d)
        if pan and form in IN_SCOPE_FORMS:
            idx[pan] = form
    return idx


def _excel_pan(sheet) -> str | None:
    for row in sheet.rows[:20]:
        for v in row.cells.values():
            if isinstance(v, str):
                m = jsonutil.PAN_ANY.search(v.upper())
                if m:
                    return m.group(0)
    return None


def run(heads_filter: set[str] | None = None) -> None:
    cfg.assert_data_available()
    form_of = _form_index()

    # per (form, head): mapped / unmapped amount-line counts
    mapped = defaultdict(int)
    unmapped = defaultdict(int)
    unmapped_labels = defaultdict(Counter)
    clients = Counter()

    for xf in sorted(cfg.COMPUTATIONS_DIR.glob("*.xlsx")):
        try:
            sheet = xlsx_reader.load_sheet(xf, sheets.pick_main_sheet(xf))
        except Exception:
            continue
        pan = _excel_pan(sheet)
        form = form_of.get(pan, "UNK")
        regime = Regime.NEW
        try:
            facts = ComputationAdapter(regime=regime).parse(xf)
        except Exception:
            continue
        clients[form] += 1
        for li in facts.line_items:
            if not li.amount or li.head in SKIP_HEADS:
                continue
            if heads_filter and li.head not in heads_filter:
                continue
            head = li.head or "?"
            if li.status == MapStatus.MAPPED:
                mapped[(form, head)] += 1
            else:
                unmapped[(form, head)] += 1
                unmapped_labels[head][_norm(li.raw_label)] += 1

    heads = sorted({h for (_, h) in list(mapped) + list(unmapped)})
    forms = ["ITR1", "ITR2", "ITR3", "ITR4", "UNK"]
    print("\n=== source coverage: filled vs flagged amount-lines (per form x head) ===")
    print(f"  clients parsed: " + "  ".join(f"{f}={clients[f]}" for f in forms if clients[f]))
    for head in heads:
        if heads_filter and head not in heads_filter:
            continue
        print(f"\n  [{head}]")
        for f in forms:
            m, u = mapped[(f, head)], unmapped[(f, head)]
            if m + u == 0:
                continue
            pct = 100 * m // (m + u)
            print(f"     {f:4} filled {m:4} / flagged {u:4}   ({pct}% filled)")

    print("\n=== most common UNMAPPED labels (warnings worth a mapping rule) ===")
    for head in heads:
        if heads_filter and head not in heads_filter:
            continue
        common = unmapped_labels[head].most_common(10)
        if not common:
            continue
        print(f"\n  [{head}]")
        for lbl, c in common:
            print(f"     {c:3}x  {lbl[:60]}")


def _norm(label: str) -> str:
    return " ".join(label.lower().split())[:60]


if __name__ == "__main__":
    hf = set(a.upper() for a in sys.argv[1:]) or None
    run(hf)
