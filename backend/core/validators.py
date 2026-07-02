"""Cross-field validation: the CBDT Category-A / defect checks layered on JSON-schema.

JSON-schema validation (``schema_loader.validate``) catches *structural* defects. This
module encodes the *semantic* cross-field rules from the CBDT "Validation Rules" PDFs —
GTI = Σ heads, Total income = GTI − VI-A, the Chapter VI-A statutory caps and the 80C/80CCC/
80CCD(1) ₹1.5L ceiling, new-regime suppression, TDS ≤ gross, form-suitability — the same
rules Winman / the e-Filing portal enforce on upload.

Findings are tagged by severity so the UI can show them without blocking:
  * ``error``   — would be rejected on upload (Category A) — fix before filing.
  * ``warning`` — likely a data/scope issue to review.
  * ``info``    — informational (e.g. a deduction suppressed by the new regime).

Nothing here blocks generation: the JSON is always produced (the firm's "fill it or flag
it" rule); these findings are surfaced for the preparer.
"""
from __future__ import annotations

import re

from ..emitters import income
from . import dependencies as dep
from .ir import Regime, TaxFacts

_PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")

# Statutory ceilings (gross claim) checked for an explicit over-claim warning.
_CAPS = {"80C": 150000, "80CCC": 150000, "80CCD1B": 50000, "80TTA": 10000,
         "80TTB": 50000, "80GG": 60000, "80U": 125000, "80DD": 125000, "80DDB": 100000}

# Presumptive thresholds (AY 2026-27).
_44AD_TURNOVER_CAP = 30000000      # ₹3 Cr (≤5% cash); ₹2 Cr otherwise
_44ADA_RECEIPTS_CAP = 7500000      # ₹75 L (≤5% cash); ₹50 L otherwise

# Chapter VI-A sections whose own detail schedule is mandatory (CBDT rules) but cannot be
# auto-derived from the firm computation / prefill — the preparer completes them in Winman.
_DETAIL_REQUIRED = {
    "80G": "donee details in Schedule 80G (name, PAN, address, amount, 100%/50% category)",
    "80GGA": "donee details in Schedule 80GGA",
    "80GGC": "the political-party contribution details",
    "80DDB": "the disease category and Self/Dependent flag",
    "80DD": "the disability type and Form 10-IA details",
    "80U": "the disability type and certificate details",
}


def _f(sev, code, msg):
    return {"severity": sev, "code": code, "message": msg}


def validate_facts(facts: TaxFacts, form: str) -> list[dict]:
    """Return cross-field + conditional-dependency findings for the merged IR + chosen form."""
    out: list[dict] = []
    ctx = dep.context(facts)
    sal = income.compute_salary(facts)
    _hp, hp_total = income.compute_hp(facts)
    os_ = income.compute_os(facts)
    biz = round(facts.business_income + sum(p.presumptive_income for p in facts.presumptive))
    # GTI after the HP-loss set-off — the same figure the emitters put in the JSON (a raw
    # sum would false-flag GTI_MISMATCH whenever home-loan interest produces an HP loss).
    gti = income.head_totals(facts).gti

    _identity(facts, out)
    _deductions(facts, ctx, gti, out)
    _residency_age(facts, ctx, form, gti, out)
    _presumptive(facts, ctx, form, biz, out)
    _disclosure_flags(facts, ctx, out)
    _income_consistency(facts, sal.total, hp_total, os_.gross, biz, gti, out)
    _taxes(facts, gti, out)
    _form_suitability(facts, form, gti, biz, out)
    _disclosures(facts, gti, out)
    return out


# -- identity -------------------------------------------------------------------
def _identity(facts: TaxFacts, out) -> None:
    p = facts.personal
    if not p.pan:
        out.append(_f("error", "PAN_MISSING", "PAN is missing — required for upload."))
    elif not _PAN_RE.match(p.pan.upper()):
        out.append(_f("error", "PAN_FORMAT", f"PAN '{p.pan}' is not a valid format (AAAAA9999A)."))
    if not (p.first_name or p.surname):
        out.append(_f("error", "NAME_MISSING", "Assessee name is missing."))
    if not p.dob:
        out.append(_f("warning", "DOB_MISSING", "Date of birth not found — verify."))
    if not p.aadhaar:
        out.append(_f("warning", "AADHAAR_MISSING",
                      "Aadhaar number not found — mandatory for resident individuals."))
    if not p.bank_accounts:
        out.append(_f("warning", "BANK_MISSING",
                      "No bank account found — at least one is required (refund/validation)."))
    elif not any(b.use_for_refund for b in p.bank_accounts):
        out.append(_f("warning", "BANK_REFUND",
                      "No bank account is flagged for refund."))


# -- Chapter VI-A (with conditional dependencies) -------------------------------
def _deductions(facts: TaxFacts, ctx, gti: int, out) -> None:
    items = facts.deductions.items
    # over-claim vs statutory cap (we cap on emit; flag that the firm claimed more)
    for sec, amt in items.items():
        cap = _CAPS.get(sec)
        if cap and amt > cap:
            out.append(_f("warning", f"CAP_{sec}",
                          f"{sec}: claimed ₹{amt:,.0f} exceeds the ₹{cap:,} limit — capped."))
    # 80C + 80CCC + 80CCD(1) combined ≤ ₹1,50,000 (CBDT Category A)
    combined = sum(items.get(s, 0) for s in ("80C", "80CCC", "80CCD1"))
    if ctx.regime == Regime.OLD and combined > 150000:
        out.append(_f("error", "CAP_80CCE",
                      f"80C + 80CCC + 80CCD(1) = ₹{combined:,.0f} exceeds the ₹1,50,000 ceiling."))
    if items.get("80TTA") and items.get("80TTB"):
        out.append(_f("warning", "TTA_TTB",
                      "Both 80TTA and 80TTB are claimed — only one is allowed "
                      f"({'senior → 80TTB' if ctx.is_senior else 'non-senior → 80TTA'})."))
    # conditional dependencies: report every section disallowed by regime / NR / age
    regime_supp, nr_supp, age_supp = [], [], []
    for sec, amt in items.items():
        if not amt:
            continue
        ok, reason = dep.deduction_eligibility(sec, ctx)
        if ok:
            continue
        if "new regime" in (reason or ""):
            regime_supp.append(sec)
        elif "non-resident" in (reason or ""):
            nr_supp.append(sec)
        else:
            age_supp.append((sec, reason))
    if regime_supp:
        out.append(_f("info", "VIA_SUPPRESSED_REGIME",
                      "New regime: " + ", ".join(sorted(regime_supp)) + " set to nil."))
    if nr_supp:
        out.append(_f("warning", "VIA_SUPPRESSED_NR",
                      "Non-resident: " + ", ".join(sorted(nr_supp))
                      + " are not allowed and have been set to nil."))
    for sec, reason in age_supp:
        out.append(_f("warning", f"VIA_AGE_{sec}", reason + " — set to nil."))
    total_via = sum(amt for sec, amt in items.items()
                    if dep.deduction_eligibility(sec, ctx)[0])
    if total_via > gti:
        out.append(_f("error", "VIA_GT_GTI",
                      "Chapter VI-A deductions cannot exceed Gross Total Income."))
    # deductions whose own detail schedule is mandatory but isn't derivable from the sources
    for sec, detail in _DETAIL_REQUIRED.items():
        if items.get(sec) and dep.deduction_eligibility(sec, ctx)[0]:
            out.append(_f("warning", f"DETAIL_{sec}",
                          f"{sec} is claimed — {detail} must be completed in Winman "
                          "(not derivable from the computation/prefill)."))


# -- residential status & age dependencies --------------------------------------
def _residency_age(facts: TaxFacts, ctx, form: str, gti: int, out) -> None:
    form = form.upper()
    if not facts.personal.dob:
        out.append(_f("warning", "AGE_UNKNOWN",
                      "DOB missing — senior-citizen rules (80TTB / higher exemption) can't be"
                      " applied; provide DOB."))
    ts = facts.tax_summary
    # Rebate 87A: not available to non-residents (CBDT rule 533)
    if ctx.is_nr and (ts.rebate_87a or 0) > 0:
        out.append(_f("error", "REBATE87A_NR",
                      "Rebate u/s 87A is not allowed to a non-resident."))
    # Schedule FA / FSI / TR not applicable to non-residents
    if ctx.is_nr and facts.schedule_fa:
        out.append(_f("warning", "FA_NR",
                      "Schedule FA (foreign assets) is not applicable to non-residents."))
    # ITR-1 / ITR-4 are for residents only
    if form in ("ITR1", "ITR4") and ctx.is_nr:
        out.append(_f("error", "FORM_NR",
                      f"{form} cannot be filed by a non-resident — use ITR-2 / ITR-3."))
    if form == "ITR1" and ctx.is_rnor:
        out.append(_f("error", "ITR1_RNOR",
                      "ITR-1 cannot be filed by a 'resident but not ordinarily resident' — use ITR-2."))


# -- presumptive section dependencies ("44ADA must be opted first") --------------
def _presumptive(facts: TaxFacts, ctx, form: str, biz: int, out) -> None:
    form = form.upper()
    if form != "ITR4" or not ctx.has_business:
        return
    if not facts.presumptive:
        out.append(_f("info", "PRESUMPTIVE_DEFAULT",
                      "Business income was routed to 44ADA by default (the computation named no"
                      " section). Confirm the section (44AD/44ADA/44AE) and business code in Winman."))
    for pb in facts.presumptive:
        if pb.section == "44ADA":
            if pb.gross_receipts and pb.presumptive_income < 0.5 * pb.gross_receipts:
                out.append(_f("error", "PI_44ADA_MIN",
                              "44ADA presumptive income must be ≥ 50% of gross receipts."))
            if pb.gross_receipts > _44ADA_RECEIPTS_CAP:
                out.append(_f("warning", "PI_44ADA_CAP",
                              "44ADA gross receipts exceed ₹75L — presumptive may not apply (use ITR-3)."))
        if pb.section == "44AD":
            turn = pb.turnover_bank + pb.turnover_cash
            if turn and pb.presumptive_income < 0.06 * turn:
                out.append(_f("warning", "PI_44AD_MIN",
                              "44AD presumptive income should be ≥ 6%/8% of turnover."))
            if turn > _44AD_TURNOVER_CAP:
                out.append(_f("warning", "PI_44AD_CAP",
                              "44AD turnover exceeds ₹3 Cr — presumptive may not apply (use ITR-3)."))
    # business income but no business code at all → the section isn't "enabled"
    if biz and not facts.presumptive:
        out.append(_f("warning", "BP_CODE_MISSING",
                      "Business income is present but no presumptive section/business code is set"
                      " — declare it in ScheduleBP (mandatory when income u/s 44AD/ADA/AE is offered)."))


# -- disclosure-flag dependencies (flag = Yes -> details mandatory) --------------
def _disclosure_flags(facts: TaxFacts, ctx, out) -> None:
    if ctx.held_unlisted_shares:
        out.append(_f("info", "UNLISTED_DETAILS",
                      "Flag 'held unlisted equity shares' is Yes — the unlisted-shares holding"
                      " details (company, PAN, opening/closing) must be completed in Winman."))
    if ctx.is_director:
        out.append(_f("info", "DIRECTOR_DETAILS",
                      "Flag 'director in a company' is Yes — directorship details (company name,"
                      " PAN, DIN, listed/unlisted) must be completed in Winman."))


# -- income consistency ---------------------------------------------------------
def _income_consistency(facts, sal, hp, os_, biz, gti, out) -> None:
    ts = facts.tax_summary
    if ts.gross_total_income is not None and abs(ts.gross_total_income - gti) > 1:
        out.append(_f("warning", "GTI_MISMATCH",
                      f"Computed GTI ₹{gti:,.0f} differs from the computation's stated GTI "
                      f"₹{ts.gross_total_income:,.0f} — review the income mapping."))
    if ts.total_income is not None:
        via = sum(facts.deductions.items.values()) if facts.filing.regime == Regime.OLD else 0
        comp_ti = max(gti - via, 0)
        if abs(ts.total_income - comp_ti) > 100:
            out.append(_f("warning", "TI_MISMATCH",
                          f"Computed total income ≈ ₹{comp_ti:,.0f} differs from the stated "
                          f"₹{ts.total_income:,.0f} — review."))


# -- taxes paid -----------------------------------------------------------------
def _taxes(facts: TaxFacts, gti: int, out) -> None:
    for t in facts.taxes_paid.tds:
        if t.gross_amount and t.tax_claimed > t.gross_amount:
            out.append(_f("warning", "TDS_GT_GROSS",
                          f"TDS claimed (₹{t.tax_claimed:,.0f}) exceeds the gross amount "
                          f"(₹{t.gross_amount:,.0f}) for {t.tan or t.deductor_name or 'a deductor'}."))
    paid = (sum(t.tax_claimed for t in facts.taxes_paid.tds)
            + sum(c.amount for c in facts.taxes_paid.challans))
    if paid and gti == 0:
        out.append(_f("warning", "TAX_NO_INCOME",
                      "Taxes paid (TDS/challans) are present but Gross Total Income is zero —"
                      " upload the computation so income heads are populated."))


# -- form suitability -----------------------------------------------------------
def _form_suitability(facts, form, gti, biz, out) -> None:
    form = form.upper()
    if form in ("ITR1", "ITR4") and gti > 5_000_000:
        out.append(_f("warning", "FORM_CEILING",
                      f"{form} is for total income up to ₹50L; computed GTI is ₹{gti:,.0f}"
                      " — ITR-2/ITR-3 may be required."))
    if form == "ITR1" and biz:
        out.append(_f("error", "ITR1_BUSINESS",
                      "Business/profession income is present — ITR-1 cannot be used (use ITR-3/4)."))
    if form == "ITR2" and biz:
        out.append(_f("error", "ITR2_BUSINESS",
                      "Business/profession income is present — ITR-2 cannot be used (use ITR-3)."))
    if form in ("ITR1", "ITR2") and len(facts.house_properties) > 1 and form == "ITR1":
        out.append(_f("warning", "ITR1_HP",
                      "More than one house property — ITR-1 allows only one; use ITR-2."))


# -- disclosure schedules -------------------------------------------------------
def _disclosures(facts, gti, out) -> None:
    if gti > 5_000_000 and not facts.schedule_al:
        out.append(_f("warning", "AL_REQUIRED",
                      "Total income exceeds ₹50L but Schedule AL (Assets & Liabilities) is empty"
                      " — upload the A&L schedule (it is mandatory)."))
