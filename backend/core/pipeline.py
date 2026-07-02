"""Build pipeline: source files -> merged IR -> ITR JSON + validation + review summary.

This is the spine the API and CLI call. Every input is optional — the return is always
produced (the firm's "fill it or flag it" rule): missing uploads become warnings, not
errors, and the JSON comes out with whatever could be populated.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..adapters.assets import AssetsAdapter
from ..adapters.computation import ComputationAdapter
from ..adapters.prefill import PrefillAdapter
from ..emitters import emit
from ..emitters import income
from . import schema_loader as sl
from . import skeleton, validators
from .ir import MapStatus, Regime, TaxFacts


def _regime(value) -> Regime:
    if isinstance(value, Regime):
        return value
    return Regime.OLD if str(value).upper() in ("OLD", "O", "Y") else Regime.NEW


def build(form: str, regime, *, prefill_path: Optional[str | Path] = None,
          computation_path: Optional[str | Path] = None,
          al_path: Optional[str | Path] = None,
          fa_path: Optional[str | Path] = None) -> dict:
    form = form.upper()
    reg = _regime(regime)

    prefill_facts = PrefillAdapter().parse(prefill_path) if prefill_path else None
    comp_facts = ComputationAdapter(reg).parse(computation_path) if computation_path else None

    from .merge import merge
    facts = merge(prefill_facts, comp_facts, form=form, regime=reg)

    # Standalone AL / FA uploads override the prefill seed / computation tab.
    if al_path:
        AssetsAdapter().parse_al_upload(al_path, facts)
    if fa_path:
        AssetsAdapter().parse_fa_upload(fa_path, facts)

    # Missing-input warnings (the flashing banners on screen) — never block.
    if not prefill_path:
        facts.warnings.insert(0, "⚠ No PREFILL JSON uploaded — personal details, TDS, challans,"
                              " bank and last-year AL are NOT populated.")
    if not computation_path:
        facts.warnings.insert(0, "⚠ No COMPUTATION uploaded — income heads and tax figures are"
                              " blank; the ITR will generate with zeros.")
    if not al_path and not facts.schedule_al:
        facts.warnings.append("⚠ No Assets & Liabilities schedule uploaded — Schedule AL is empty.")
    if not fa_path and not facts.schedule_fa:
        facts.warnings.append("⚠ No Foreign Assets schedule uploaded — Schedule FA is empty"
                              " (complete in Winman if foreign assets are held).")

    instance = emit(form, facts)
    completed, prune_warnings = skeleton.complete(instance, form)
    schema_errors = sl.validate(completed, form)
    findings = validators.validate_facts(facts, form)

    return {
        "form": form,
        "regime": reg.value,
        "json": completed,
        "schema_errors": schema_errors,
        "validation": findings,
        "warnings": facts.warnings,
        "prune_warnings": prune_warnings,
        "review": _review(facts, form),
        "sources": {
            "prefill": bool(prefill_path), "computation": bool(computation_path),
            "assets_liabilities": bool(al_path) or bool(facts.schedule_al),
            "foreign_assets": bool(fa_path) or bool(facts.schedule_fa),
        },
    }


def _review(facts: TaxFacts, form: str) -> dict:
    """Human-facing summary for the review screen: heads, deductions, taxes, audit lines."""
    sal = income.compute_salary(facts)
    hp_props, hp_total = income.compute_hp(facts)
    os_ = income.compute_os(facts)
    biz = round(facts.business_income + sum(p.presumptive_income for p in facts.presumptive))
    via = sum(facts.deductions.items.values())
    # GTI after the HP-loss set-off (same arithmetic the emitters use), so the review
    # figure matches the generated JSON when a home-loan interest loss is present.
    gti = income.head_totals(facts).gti
    p = facts.personal
    return {
        "assessee": {
            "name": " ".join(x for x in (p.first_name, p.middle_name, p.surname) if x),
            "pan": p.pan, "dob": p.dob, "aadhaar": bool(p.aadhaar),
            "status": p.status, "residential_status": p.residential_status,
            "address": ", ".join(x for x in (p.address.city, p.address.state_code) if x),
            "bank_accounts": [{"bank": b.bank_name, "ifsc": b.ifsc, "type": b.account_type,
                               "refund": b.use_for_refund} for b in p.bank_accounts],
        },
        "income": {
            "salary": sal.total, "house_property": hp_total, "other_sources": os_.gross,
            "business": biz, "gross_total_income": gti,
            "salary_detail": {
                "gross": sal.gross, "exempt_us10": sal.exempt, "std_deduction": sal.std_ded,
                "employers": [s.employer_name for s in sal.sources],
            },
            "other_sources_detail": {
                "savings_interest": os_.sb, "deposit_interest": os_.fd,
                "dividend": os_.dividend, "refund_interest": os_.refund, "other": os_.other,
            },
        },
        "deductions": {k: round(v) for k, v in facts.deductions.items.items()},
        "deductions_total": round(via),
        "taxes_paid": {
            "tds": round(sum(t.tax_claimed for t in facts.taxes_paid.tds)),
            "advance_tax": round(sum(c.amount for c in facts.taxes_paid.challans if c.kind == "ADV")),
            "self_assessment": round(sum(c.amount for c in facts.taxes_paid.challans if c.kind == "SAT")),
            "challans": len(facts.taxes_paid.challans), "tds_entries": len(facts.taxes_paid.tds),
        },
        "schedule_al": facts.schedule_al or None,
        "schedule_fa": facts.schedule_fa or None,
        "unmapped": [
            {"label": li.raw_label[:60], "amount": round(li.amount or 0),
             "head": li.head, "source": li.source}
            for li in facts.line_items if li.status == MapStatus.UNMAPPED and li.amount
        ],
    }
