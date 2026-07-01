"""ITR-2 emitter: Canonical IR -> ITR-2 JSON (AY 2026-27).

Builds the income schedules (S / HP / OS / VIA) via the shared ``income`` helpers, the
loss-adjustment pass-throughs (CYLA / BFLA) and the Part B totals. Capital-gains schedules
are emitted empty by design (imported separately into Winman). Tax figures (PartB_TTI) are
taken from the firm's computation, not recomputed.
"""
from __future__ import annotations

from ..core.ir import TaxFacts
from ..core.pathset import rupees
from . import income
from .common import (
    build_filing_status, build_personal_info, build_verification, chapter_via,
    creation_info, schedule_it, schedule_tds1, schedule_tds2, tax_figures,
)


def emit(facts: TaxFacts) -> dict:
    facts.filing.filing_due_date = facts.filing.filing_due_date or "2026-07-31"
    sched_s, _ = income.schedule_s(facts)
    sched_hp, _ = income.schedule_hp(facts)
    sched_os, _ = income.schedule_os(facts)
    sched_via, via_total = chapter_via(facts)

    ht = income.head_totals(facts)
    gti = ht.gti
    total_income = max(gti - via_total, 0)

    body: dict = {
        "CreationInfo": creation_info(),
        "Form_ITR2": {
            "FormName": "ITR-2", "Description": "For Individuals and HUFs not having income"
            " from profits and gains of business or profession",
            "AssessmentYear": "2026", "SchemaVer": "Ver1.0", "FormVer": "Ver1.0",
        },
        "PartA_GEN1": {
            "PersonalInfo": build_personal_info(facts, form="ITR2"),
            "FilingStatus": build_filing_status(facts),
        },
        "ScheduleS": sched_s,
        "ScheduleHP": sched_hp,
        "ScheduleOS": sched_os,
        "ScheduleVIA": sched_via,
        "ScheduleCYLA": income.schedule_cyla(ht),
        "ScheduleBFLA": income.schedule_bfla(ht),
        "PartB-TI": _partb_ti(ht.salary_after, ht.hp_after, ht.os_after, gti, via_total, total_income),
        "PartB_TTI": _partb_tti(facts),
        "Verification": build_verification(facts),
    }
    # Optional schedules: omit when empty (empty arrays violate the schema's minItems).
    for key, val in (("ScheduleIT", schedule_it(facts)), ("ScheduleTDS1", schedule_tds1(facts)),
                     ("ScheduleTDS2", schedule_tds2(facts))):
        if val:
            body[key] = val
    # Disclosure schedules: emit only when populated (AL above ₹50L income; FA for residents
    # holding foreign assets). Source is prefill/manual/AssetsAdapter, not income parsing.
    if facts.schedule_al:
        body["ScheduleAL"] = facts.schedule_al
    if facts.schedule_fa:
        body["ScheduleFA"] = facts.schedule_fa
    return {"ITR": {"ITR2": body}}


def _partb_ti(sal, hp, os_, gti, via, total_income) -> dict:
    return {
        "Salaries": rupees(sal), "IncomeFromHP": rupees(hp),
        "CapGain": {"ShortTerm": {"TotalShortTerm": 0}, "LongTerm": {"TotalLongTerm": 0},
                    "ShortTermLongTermTotal": 0, "TotalCapGains": 0},
        "IncFromOS": {"OtherSrcThanOwnRaceHorse": rupees(os_), "TotIncFromOS": rupees(os_)},
        "GrossTotalIncome": rupees(gti), "DeductionsUnderScheduleVIA": rupees(via),
        "TotalTI": rupees(total_income), "TotalIncome": rupees(total_income), "CurrentYearLoss": 0,
    }


def _partb_tti(facts) -> dict:
    """Part B-TTI (tax liability + taxes paid) for ITR-2/3, using the firm's tax summary."""
    tf = tax_figures(facts)
    return {
        "ComputationOfTaxLiability": {
            "TaxPayableOnTI": {
                "TaxAtNormalRatesOnAggrInc": tf["tax"], "TaxAtSpecialRates": 0,
                "RebateOnAgriInc": 0, "TaxPayableOnTotInc": tf["tax"],
            },
            "Rebate87A": tf["rebate"], "TaxPayableOnRebate": tf["after_rebate"],
            "TotalSurcharge": tf["surcharge"], "EducationCess": tf["cess"],
            "GrossTaxLiability": tf["gross_liab"], "GrossTaxPayable": tf["gross_liab"],
            "TaxRelief": {"Section89": tf["sec89"], "TotTaxRelief": tf["sec89"]},
            "NetTaxLiability": tf["net_liab"],
            "IntrstPay": {
                "IntrstPayUs234A": tf["i234a"], "IntrstPayUs234B": tf["i234b"],
                "IntrstPayUs234C": tf["i234c"], "LateFilingFee234F": 0,
                "TotalIntrstPay": tf["int_total"],
            },
            "AggregateTaxInterestLiability": tf["tot_plus_int"],
        },
        "TaxPaid": {"TaxesPaid": {
            "TDS": tf["tds"], "TCS": 0, "AdvanceTax": tf["adv"],
            "SelfAssessmentTax": tf["sat"], "TotalTaxesPaid": tf["total_paid"],
        }, "BalTaxPayable": tf["bal_payable"]},
    }
