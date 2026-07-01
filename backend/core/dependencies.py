"""Conditional-dependency engine — the "if X then Y" rules that gate ITR fields.

Many ITR fields are not independent: a *driver* (residential status, age from DOB, tax
regime, whether a presumptive section is opted, the unlisted-shares / director flags) decides
whether other fields are allowed or mandatory. The CBDT validation rules enforce these on
upload (e.g. "80TTB only for senior citizens", "non-residents cannot claim 80DD/80U/87A",
"Schedule FA not applicable to non-residents", "if income u/s 44ADA is declared the business
code is mandatory").

This module derives one ``Context`` from the merged IR and exposes the eligibility decisions
used in two places, so emit and validation never disagree:
  * the **emitter** suppresses a disallowed deduction to nil (so the JSON is consistent);
  * the **validator** reports *why* it was suppressed / what is inconsistent.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .ir import Regime, TaxFacts

# Senior-citizen DOB cut-offs for AY 2026-27 (CBDT ITR-1 rules 13 & 15).
SENIOR_DOB_CUTOFF = "1966-04-01"        # DOB on/before -> 60+ during FY2025-26
SUPER_SENIOR_DOB_CUTOFF = "1946-04-01"  # DOB on/before -> 80+

# Chapter VI-A sections disallowed to non-residents (CBDT validation rules 327-349).
NR_DISALLOWED = {"80TTA", "80TTB", "80DD", "80DDB", "80U", "80QQB", "80RRB"}
# Sections still allowed under the new regime (115BAC) — employer NPS etc.
NEW_REGIME_ALLOWED = {"80CCD2", "80CCH", "80JJAA"}

# Residential status normalisation -> schema enum (RES / NRI / NOR).
_RES_MAP = {
    "RES": "RES", "RESIDENT": "RES", "R": "RES", "ROR": "RES",
    "NRI": "NRI", "NR": "NRI", "NON-RESIDENT": "NRI", "NONRESIDENT": "NRI", "NON RESIDENT": "NRI",
    "NOR": "NOR", "RNOR": "NOR", "NOT ORDINARILY RESIDENT": "NOR", "RESIDENT NOR": "NOR",
}


def normalize_residential_status(raw: str | None) -> str:
    return _RES_MAP.get((raw or "RES").strip().upper(), "RES")


@dataclass
class Context:
    regime: Regime
    residential_status: str          # RES / NRI / NOR
    is_resident: bool                # RES or NOR (RNOR is a resident for deduction purposes)
    is_nr: bool                      # NRI only
    is_rnor: bool
    is_senior: bool
    is_super_senior: bool
    dob: str | None
    presumptive_sections: set = field(default_factory=set)
    has_business: bool = False
    held_unlisted_shares: bool = False
    is_director: bool = False
    has_foreign_assets: bool = False


def context(facts: TaxFacts) -> Context:
    status = normalize_residential_status(facts.personal.residential_status)
    dob = facts.personal.dob
    senior = bool(dob) and dob <= SENIOR_DOB_CUTOFF
    super_senior = bool(dob) and dob <= SUPER_SENIOR_DOB_CUTOFF
    presumptive = {pb.section for pb in facts.presumptive}
    has_business = bool(facts.business_income or facts.presumptive or facts.regular_business)
    return Context(
        regime=facts.filing.regime, residential_status=status,
        is_resident=status in ("RES", "NOR"), is_nr=status == "NRI", is_rnor=status == "NOR",
        is_senior=senior, is_super_senior=super_senior, dob=dob,
        presumptive_sections=presumptive, has_business=has_business,
        held_unlisted_shares=facts.filing.held_unlisted_shares == "Y",
        is_director=facts.filing.is_director == "Y",
        has_foreign_assets=bool(facts.schedule_fa),
    )


def deduction_eligibility(section: str, ctx: Context) -> tuple[bool, str | None]:
    """(allowed, reason_if_disallowed) for a Chapter VI-A section given the driver context."""
    if ctx.regime == Regime.NEW and section not in NEW_REGIME_ALLOWED:
        return False, "new regime (115BAC) does not allow Chapter VI-A deductions"
    if ctx.is_nr and section in NR_DISALLOWED:
        return False, f"{section} is not allowed to non-residents"
    if section == "80TTA" and ctx.is_senior:
        return False, "80TTA cannot be claimed by a senior citizen (use 80TTB)"
    if section == "80TTB" and not ctx.is_senior:
        return False, "80TTB is only for senior citizens (DOB on/before 01-04-1966)"
    return True, None
