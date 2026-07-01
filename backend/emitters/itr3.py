"""ITR-3 emitter: Canonical IR -> ITR-3 JSON (AY 2026-27) — BEST-EFFORT.

ITR-3 carries full business books (Balance Sheet, P&L, depreciation, the detailed
ScheduleBP). Those are out of scope for this tool: the income schedules (S / HP / OS / VIA),
the net business income (into PartB-TI ``ProfBusGain``), taxes paid and the disclosure
schedules are emitted; the books schedules (PARTA_BS / PARTA_PL / ITR3ScheduleBP /
depreciation) are left as schema-default skeletons for the preparer to complete in Winman.
A prominent warning is always emitted so this is never mistaken for a complete ITR-3.
"""
from __future__ import annotations

from ..core.ir import TaxFacts
from ..core.pathset import rupees
from . import income
from .common import (
    apply_old_regime_10iea, build_filing_status, build_personal_info, build_verification,
    chapter_via, creation_info, schedule_it, schedule_tds1, schedule_tds2, tax_figures,
)


def emit(facts: TaxFacts) -> dict:
    facts.filing.filing_due_date = facts.filing.filing_due_date or "2026-08-31"
    sched_s, _ = income.schedule_s(facts)
    sched_hp, _ = income.schedule_hp(facts)
    sched_os, _ = income.schedule_os(facts)
    sched_via, via_total = chapter_via(facts)
    ht = income.head_totals(facts)
    bp_income = ht.business

    gti = ht.gti
    total_income = max(gti - via_total, 0)
    if bp_income or facts.regular_business:
        facts.warnings.append(
            "ITR-3 business books (Balance Sheet, P&L, ScheduleBP, depreciation) are NOT"
            " generated — only the net business income is carried. Complete the books"
            " schedules in Winman before filing.")

    filing_status = build_filing_status(facts)
    apply_old_regime_10iea(filing_status, facts, itr3=True)

    body: dict = {
        "CreationInfo": creation_info(),
        "Form_ITR3": {
            "FormName": "ITR-3", "Description": "For indl & HUFs having business or"
            " profession income", "AssessmentYear": "2026",
            "SchemaVer": "Ver1.0", "FormVer": "Ver1.0",
        },
        "PartA_GEN1": {
            "PersonalInfo": build_personal_info(facts, form="ITR3"),
            "FilingStatus": filing_status,
        },
        "PartA_GEN2": {
            "AuditInfo": {
                "LiableSec44AAflg": "N", "IncDclrdUs": "N", "LiableSec44ABflg": "N",
                "LiableSec92Eflg": "N", "AccountAuditFlag": "N",
            },
        },
        "ScheduleS": sched_s,
        "ScheduleHP": sched_hp,
        "ScheduleOS": sched_os,
        "ScheduleVIA": sched_via,
        "ScheduleCYLA": income.schedule_cyla(ht),
        "ScheduleBFLA": income.schedule_bfla(ht),
        "PartB-TI": {
            "Salaries": ht.salary_after, "IncomeFromHP": ht.hp_after,
            "ProfBusGain": {
                "ProfGainNoSpecBus": bp_income, "ProfGainSpecBus": 0,
                "ProfGainSpecifiedBus": 0, "ProfIncome115BBF": 0, "TotProfBusGain": bp_income,
            },
            "IncFromOS": {"OtherSrcThanOwnRaceHorse": ht.os_after, "TotIncFromOS": ht.os_after},
            "GrossTotalIncome": gti, "TotalTI": total_income, "TotalIncome": total_income,
        },
        "PartB_TTI": _partb_tti3(facts),
        "Verification": build_verification(facts),
    }
    for key, val in (("ScheduleIT", schedule_it(facts)), ("ScheduleTDS1", schedule_tds1(facts)),
                     ("ScheduleTDS2", schedule_tds2(facts))):
        if val:
            body[key] = val
    if facts.schedule_al:
        body["ScheduleAL"] = facts.schedule_al
    if facts.schedule_fa:
        body["ScheduleFA"] = facts.schedule_fa
    return {"ITR": {"ITR3": body}}


def _partb_tti3(facts: TaxFacts) -> dict:
    """ITR-3 Part B-TTI. ComputationOfTaxLiability nests rebate/surcharge/cess inside
    TaxPayableOnTI (left to skeleton); the head-line liability/relief/interest are set here.
    Tax is best-effort and should be recomputed in Winman after the business books are added."""
    tf = tax_figures(facts)
    return {
        "ComputationOfTaxLiability": {
            "GrossTaxPayable": tf["gross_liab"], "NetTaxLiability": tf["net_liab"],
            "TaxRelief": {"Section89": tf["sec89"], "TotTaxRelief": tf["sec89"]},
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
