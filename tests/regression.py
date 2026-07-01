"""Regression harness: quantify how well ComputationAdapter recovers each income head.

For every Excel paired (by PAN) to a filed JSON, parse the computation and compare the
IR-derived head numbers against the filed return's ground-truth values (with tolerance).
Capital gains are excluded (out of scope). This measures the hardest component — the
free-form Excel parser — against real outcomes, and shows where mapping coverage is weak.

Run:  ./.venv/bin/python -m tests.regression
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.adapters.computation import ComputationAdapter   # noqa: E402
from backend.core import config as cfg                          # noqa: E402
from backend.core import jsonutil, sheets, xlsx_reader          # noqa: E402
from backend.core.ir import Regime                              # noqa: E402

TOL = 2  # rupees


def _filed_index() -> dict[str, dict]:
    idx = {}
    for jf in cfg.FILED_JSON_DIR.glob("*.json"):
        try:
            d = json.load(open(jf))
        except Exception:
            continue
        pan = jsonutil.assessee_pan(d)
        if pan:
            idx[pan] = d
    return idx


def _get(d, *paths, default=0):
    """First present numeric value among candidate dotted paths."""
    for p in paths:
        node = d
        ok = True
        for part in p.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                ok = False
                break
        if ok and isinstance(node, (int, float)):
            return float(node)
    return default


def _filed_heads(body: dict) -> dict:
    """Ground-truth head numbers from a filed ITR (ITR1-3 path variants)."""
    return {
        "salary": _get(body, "PartB-TI.Salaries", "ITR1_IncomeDeductions.IncomeFromSal"),
        "hp": _get(body, "PartB-TI.IncomeFromHP", "ITR1_IncomeDeductions.TotalIncomeOfHP"),
        "sb_interest": _get(body,
                            "ScheduleOS.IncOthThanOwnRaceHorse.IntrstFrmSavingBank",
                            "ITR1_IncomeDeductions.IncomeOthSrc"),
        "deductions": _get(body, "ScheduleVIA.DeductUndChapVIA.TotalChapVIADeductions",
                           "ITR1_IncomeDeductions.DeductUndChapVIA.TotalChapVIADeductions"),
    }


NEW_REGIME_STD_DED = 75000


def _ir_heads(facts) -> dict:
    hp = 0.0
    for p in facts.house_properties:
        bal = max(p.annual_letable_value - p.municipal_tax, 0)
        hp += bal - round(bal * 0.30) - p.interest_on_borrowed
    # Net salary, mirroring the emitter, so it is comparable to PartB-TI.Salaries (which is
    # income chargeable under salary = gross - exempt - 16(ia) standard deduction).
    sal = 0.0
    for s in facts.salary.sources:
        gross = s.gross_salary + s.perquisites + s.profits_in_lieu
        exempt = sum(a.amount for a in s.exempt_allowances)
        sal += max(gross - exempt, 0)
    std = facts.salary.standard_deduction_16ia
    if facts.filing.regime == Regime.NEW and sal and not std:
        std = min(NEW_REGIME_STD_DED, sal)
    ptax = facts.salary.professional_tax_16iii if facts.filing.regime == Regime.OLD else 0
    sal = max(sal - std - ptax, 0)
    return {
        "salary": sal,
        "hp": hp,
        "sb_interest": facts.other_sources.savings_bank_interest,
        "deductions": sum(facts.deductions.items.values()),
    }


def run() -> None:
    cfg.assert_data_available()
    filed = _filed_index()
    heads = ["salary", "hp", "sb_interest", "deductions"]
    hit = defaultdict(int)
    seen = defaultdict(int)
    pairs = 0
    misses: list[str] = []

    for xf in sorted(cfg.COMPUTATIONS_DIR.glob("*.xlsx")):
        try:
            sheet = xlsx_reader.load_sheet(xf, sheets.pick_main_sheet(xf))
        except Exception:
            continue
        pan = None
        for row in sheet.rows[:20]:
            for v in row.cells.values():
                if isinstance(v, str):
                    m = jsonutil.PAN_ANY.search(v.upper())
                    if m:
                        pan = m.group(0)
                        break
            if pan:
                break
        if not pan or pan not in filed:
            continue
        body = filed[pan]["ITR"][jsonutil.form_of(filed[pan])]
        regime = Regime.OLD if body.get("PartA_GEN1", {}).get("FilingStatus", {}) \
            .get("OptOutNewTaxRegime") == "Y" else Regime.NEW
        try:
            facts = ComputationAdapter(regime=regime).parse(xf)
        except Exception:
            continue
        pairs += 1
        want = _filed_heads(body)
        got = _ir_heads(facts)
        for h in heads:
            if want[h] and want[h] > 0:        # only score heads the client actually has
                seen[h] += 1
                if abs(got[h] - want[h]) <= max(TOL, want[h] * 0.02):
                    hit[h] += 1
                elif len(misses) < 18 and h in ("hp", "sb_interest"):
                    misses.append(f"  {xf.name[:42]:42} {h}: got {got[h]:.0f} want {want[h]:.0f}")

    print(f"\n=== regression over {pairs} paired clients (tolerance {TOL}r / 2%) ===")
    for h in heads:
        s = seen[h]
        print(f"  {h:12} : {hit[h]:3}/{s:3} matched  ({(100*hit[h]/s if s else 0):.0f}%)")
    print("\nsample mismatches (hp / sb_interest):")
    print("\n".join(misses))


if __name__ == "__main__":
    run()
