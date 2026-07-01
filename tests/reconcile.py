"""Full-corpus reconciliation: every computation vs its filed JSON, field by field.

Where ``regression.py`` scores four head totals, this validates the whole in-scope fact
set (salary gross+net, HP, the Other-Sources split, Chapter VI-A, and the firm's stated
GTI / total income) for every paired ITR-1..4 client, then aggregates:

  * per-fact accuracy (how often we reproduce the filed value), and
  * per-fact worst mismatches (file / got / want) to drive the next mapping fix.

This is the feedback loop for pushing mapping accuracy up across the corpus. Capital gains
and prefill-only fields stay out of scope. Run:  ./.venv/bin/python -m tests.reconcile
"""
from __future__ import annotations

import sys
import json
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.adapters.computation import ComputationAdapter   # noqa: E402
from backend.core import config as cfg, jsonutil, sheets, xlsx_reader  # noqa: E402
from backend.core.ir import Regime                             # noqa: E402
from backend.emitters.common import chapter_via                # noqa: E402
from backend.emitters.itr2 import NEW_REGIME_STD_DED           # noqa: E402

IN_SCOPE_FORMS = {"ITR1", "ITR2", "ITR3", "ITR4"}


# ---- filed-JSON value lookup ----------------------------------------------------
def _get(body: dict, *paths: str):
    """First present numeric value among candidate dotted paths (form variants)."""
    for p in paths:
        node = body
        ok = True
        for part in p.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                ok = False
                break
        if ok and isinstance(node, (int, float)) and not isinstance(node, bool):
            return float(node)
    return None


# ---- IR-derived values (computed the way the emitter would) ---------------------
def _ir_salary_net(f) -> float:
    sal = 0.0
    for s in f.salary.sources:
        gross = s.gross_salary + s.perquisites + s.profits_in_lieu
        exempt = sum(a.amount for a in s.exempt_allowances)
        sal += max(gross - exempt, 0)
    std = f.salary.standard_deduction_16ia
    if f.filing.regime == Regime.NEW and sal and not std:
        std = min(NEW_REGIME_STD_DED, sal)
    ptax = f.salary.professional_tax_16iii if f.filing.regime == Regime.OLD else 0
    return max(sal - std - ptax, 0)


def _ir_hp(f) -> float:
    total = 0.0
    for p in f.house_properties:
        bal = max(p.annual_letable_value - p.municipal_tax, 0)
        total += bal - round(bal * 0.30) - p.interest_on_borrowed
    return total


def _ir_os_total(f) -> float:
    o = f.other_sources
    return (o.savings_bank_interest + o.term_deposit_interest + o.income_tax_refund_interest
            + o.other + o.dividend + o.family_pension)


# fact name -> (ir extractor, [filed path variants])
FACTS = {
    "salary_gross": (
        lambda f: sum(s.gross_salary + s.perquisites + s.profits_in_lieu for s in f.salary.sources),
        ["ScheduleS.TotalGrossSalary", "ITR1_IncomeDeductions.GrossSalary",
         "IncomeDeductions.GrossSalary"]),
    "salary_net": (
        _ir_salary_net,
        ["PartB-TI.Salaries", "ITR1_IncomeDeductions.IncomeFromSal",
         "IncomeDeductions.IncomeFromSal"]),
    "hp": (
        _ir_hp,
        ["PartB-TI.IncomeFromHP", "ITR1_IncomeDeductions.TotalIncomeOfHP",
         "IncomeDeductions.TotalIncomeOfHP"]),
    "business": (
        lambda f: f.business_income,
        ["PartB-TI.ProfBusGain.TotProfBusGain", "PartB-TI.ProfBusGain",
         "IncomeDeductions.IncomeFromBusinessProf",
         "ITR1_IncomeDeductions.IncomeFromBusinessProf"]),
    "os_total": (
        _ir_os_total,
        ["PartB-TI.IncFromOS.TotIncFromOS", "ITR1_IncomeDeductions.IncomeOthSrc",
         "IncomeDeductions.IncomeOthSrc"]),
    "os_sb": (
        lambda f: f.other_sources.savings_bank_interest,
        ["ScheduleOS.IncOthThanOwnRaceHorse.IntrstFrmSavingBank"]),
    "os_fd": (
        lambda f: f.other_sources.term_deposit_interest,
        ["ScheduleOS.IncOthThanOwnRaceHorse.IntrstFrmTermDeposit"]),
    "os_dividend": (
        lambda f: f.other_sources.dividend,
        ["ScheduleOS.IncOthThanOwnRaceHorse.DividendInc",
         "ScheduleOS.IncOthThanOwnRaceHorse.DividendGross"]),
    "deductions": (
        lambda f: chapter_via(f)[1],
        ["ScheduleVIA.DeductUndChapVIA.TotalChapVIADeductions",
         "ITR1_IncomeDeductions.DeductUndChapVIA.TotalChapVIADeductions",
         "IncomeDeductions.DeductUndChapVIA.TotalChapVIADeductions"]),
    "gti": (
        lambda f: f.tax_summary.gross_total_income,
        ["PartB-TI.GrossTotalIncome", "ITR1_IncomeDeductions.GrossTotIncome",
         "IncomeDeductions.GrossTotIncome"]),
    "total_income": (
        lambda f: f.tax_summary.total_income,
        ["PartB-TI.TotalIncome", "ITR1_IncomeDeductions.TotalIncome",
         "IncomeDeductions.TotalIncome"]),
}
ORDER = ["salary_gross", "salary_net", "hp", "business", "os_total", "os_sb", "os_fd",
         "os_dividend", "deductions", "gti", "total_income"]


def _excel_pan(sheet) -> str | None:
    for row in sheet.rows[:20]:
        for v in row.cells.values():
            if isinstance(v, str):
                m = jsonutil.PAN_ANY.search(v.upper())
                if m:
                    return m.group(0)
    return None


def run(max_mismatch: int = 8, only_form: str | None = None) -> None:
    cfg.assert_data_available()
    filed = {}
    for jf in cfg.FILED_JSON_DIR.glob("*.json"):
        try:
            d = json.load(open(jf))
        except Exception:
            continue
        form = jsonutil.form_of(d)
        pan = jsonutil.assessee_pan(d)
        if pan and form in IN_SCOPE_FORMS:
            filed[pan] = d

    hit = defaultdict(int)
    seen = defaultdict(int)
    mism = defaultdict(list)
    per_client = []
    form_hit = defaultdict(lambda: defaultdict(int))
    form_seen = defaultdict(lambda: defaultdict(int))
    pairs = 0

    for xf in sorted(cfg.COMPUTATIONS_DIR.glob("*.xlsx")):
        try:
            sheet = xlsx_reader.load_sheet(xf, sheets.pick_main_sheet(xf))
        except Exception:
            continue
        pan = _excel_pan(sheet)
        if not pan or pan not in filed:
            continue
        form = jsonutil.form_of(filed[pan])
        if only_form and form != only_form:
            continue
        body = filed[pan]["ITR"][form]
        regime = (Regime.OLD if body.get("PartA_GEN1", {}).get("FilingStatus", {})
                  .get("OptOutNewTaxRegime") == "Y"
                  or body.get("FilingStatus", {}).get("OptOutNewTaxRegime") == "Y"
                  else Regime.NEW)
        try:
            facts = ComputationAdapter(regime=regime).parse(xf)
        except Exception:
            continue
        pairs += 1
        c_hit = c_seen = 0
        for name in ORDER:
            ir_fn, paths = FACTS[name]
            want = _get(body, *paths)
            if want is None or want <= 0:
                continue
            try:
                got = float(ir_fn(facts) or 0)
            except Exception:
                got = 0.0
            seen[name] += 1
            form_seen[form][name] += 1
            c_seen += 1
            if abs(got - want) <= max(2.0, want * 0.02):
                hit[name] += 1
                form_hit[form][name] += 1
                c_hit += 1
            elif len(mism[name]) < max_mismatch:
                mism[name].append(f"    {xf.name[:40]:40} got {got:>13.0f}  want {want:>13.0f}  [{form}]")
        if c_seen:
            per_client.append((c_hit / c_seen, c_hit, c_seen, xf.name[:44], form))

    # ---- report ----
    print(f"\n=== reconciliation over {pairs} paired ITR1-4 clients (tol 2r / 2%) ===\n")
    print(f"  {'fact':14} {'acc':>8}   matched")
    tot_h = tot_s = 0
    for name in ORDER:
        s = seen[name]
        h = hit[name]
        tot_h += h
        tot_s += s
        bar = "█" * int(20 * h / s) if s else ""
        print(f"  {name:14} {(100*h/s if s else 0):6.0f}%   {h:3}/{s:<3}  {bar}")
    print(f"  {'OVERALL':14} {(100*tot_h/tot_s if tot_s else 0):6.0f}%   {tot_h}/{tot_s}")

    print("\n--- per-form overall ---")
    for form in sorted(form_seen):
        h = sum(form_hit[form].values())
        s = sum(form_seen[form].values())
        print(f"  {form}: {(100*h/s if s else 0):.0f}%  ({h}/{s})")

    print("\n--- worst per-fact mismatches ---")
    for name in ORDER:
        if mism[name]:
            print(f"  [{name}]  ({seen[name]-hit[name]} misses)")
            print("\n".join(mism[name]))

    worst = sorted(per_client)[:15]
    print("\n--- lowest-coverage clients ---")
    for frac, h, s, nm, form in worst:
        print(f"    {nm:44} {h}/{s}  [{form}]")


if __name__ == "__main__":
    form = sys.argv[1] if len(sys.argv) > 1 else None
    run(only_form=form)
