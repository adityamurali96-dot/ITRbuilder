"""ITR-4 (Sugam) emitter: Canonical IR -> ITR-4 JSON (AY 2026-27).

The presumptive form (44AD / 44ADA / 44AE) for small business / profession. Salary, HP and
OS use the shared ``income`` helpers; business income flows from the firm's computation into
``IncomeFromBusinessProf`` and a best-effort ``ScheduleBP``. Presumptive turnover splits and
nature-of-business codes are rarely in the computation, so they are flagged for completion.
"""
from __future__ import annotations

from ..core.ir import TaxFacts
from ..core.pathset import rupees
from . import income
from .common import (
    apply_old_regime_10iea, build_filing_status_flat, build_personal_info_flat, build_refund,
    build_verification, creation_info, schedule_it, schedule_tds1, tax_figures,
    tds_other_itr4, via_dicts,
)

# A generic 44ADA professional nature code used when the computation names no business code.
_DEFAULT_44ADA_CODE = "14001"


def emit(facts: TaxFacts) -> dict:
    facts.filing.filing_due_date = facts.filing.filing_due_date or "2026-08-31"
    c = income.compute_salary(facts)
    hp_props, hp_total = income.compute_hp(facts)
    o = income.compute_os(facts)
    usr, ded, via_total = via_dicts(facts)
    sched_bp, bp_income = _schedule_bp(facts)

    gti = c.total + hp_total + o.gross + bp_income
    total_income = max(gti - via_total, 0)
    tf = tax_figures(facts)
    filing_status = build_filing_status_flat(facts)
    apply_old_regime_10iea(filing_status, facts)

    body = {
        "CreationInfo": creation_info(),
        "Form_ITR4": {
            "FormName": "ITR-4", "Description": "For presumptive income from business &"
            " profession u/s 44AD, 44ADA, 44AE", "AssessmentYear": "2026",
            "SchemaVer": "Ver1.0", "FormVer": "Ver1.0",
        },
        "PersonalInfo": build_personal_info_flat(facts, "ITR4"),
        "FilingStatus": filing_status,
        "IncomeDeductions": {
            "IncomeFromBusinessProf": bp_income,
            "GrossSalary": c.gross, "Salary": c.base_salary,
            "PerquisitesValue": c.perquisites, "ProfitsInSalary": c.profits_in_lieu,
            "AllwncExemptUs10": {
                "AllwncExemptUs10Dtls": [
                    {"SalNatureDesc": s, "SalOthAmount": a} for s, a in c.exempt_items],
                "TotalAllwncExemptUs10": c.exempt,
            },
            "NetSalary": c.net, "DeductionUs16": c.ded16, "DeductionUs16ia": c.std_ded,
            "EntertainmntalwncUs16ii": c.entertainment, "ProfessionalTaxUs16iii": c.professional_tax,
            "IncomeFromSal": c.total,
            "PropertyDetails": [_hp_property(p) for p in hp_props],
            "TotalIncomeChargeableUnHP": hp_total,
            "IncomeOthSrc": o.gross,
            "OthersInc": {"OthersIncDtlsOthSrc": income.others_inc_details(o)},
            "GrossTotIncome": gti, "GrossTotIncomeIncLTCG112A": gti,
            "UsrDeductUndChapVIA": usr, "DeductUndChapVIA": ded,
            "TotalIncome": total_income,
        },
        "TaxComputation": {
            "TotalTaxPayable": tf["tax"], "Rebate87A": tf["rebate"],
            "TaxPayableOnRebate": tf["after_rebate"], "EducationCess": tf["cess"],
            "GrossTaxLiability": tf["gross_liab"], "Section89": tf["sec89"],
            "NetTaxLiability": tf["net_liab"],
            "IntrstPay": {
                "IntrstPayUs234A": tf["i234a"], "IntrstPayUs234B": tf["i234b"],
                "IntrstPayUs234C": tf["i234c"], "LateFilingFee234F": 0,
            },
            "TotTaxPlusIntrstPay": tf["tot_plus_int"],
        },
        "TaxPaid": {
            "TaxesPaid": {
                "AdvanceTax": tf["adv"], "TDS": tf["tds"], "TCS": 0,
                "SelfAssessmentTax": tf["sat"], "TotalTaxesPaid": tf["total_paid"],
            },
            "BalTaxPayable": tf["bal_payable"],
        },
        "Refund": build_refund(facts, tf["refund"]),
        "ScheduleBP": sched_bp,
        "Verification": build_verification(facts, with_date=False),
    }
    for key, val in (("ScheduleIT", schedule_it(facts)),
                     ("TDSonSalaries", schedule_tds1(facts)),
                     ("TDSonOthThanSals", tds_other_itr4(facts))):
        if val:
            body[key] = val
    return {"ITR": {"ITR4": body}}


def _schedule_bp(facts: TaxFacts) -> tuple[dict, int]:
    """Best-effort presumptive ScheduleBP. Uses parsed presumptive entries if present,
    otherwise routes the firm's net business income to 44ADA and flags for review."""
    total = 0
    bp: dict = {}
    ad = [pb for pb in facts.presumptive if pb.section == "44AD"]
    ada = [pb for pb in facts.presumptive if pb.section == "44ADA"]
    if ad:
        turn_bank = sum(pb.turnover_bank for pb in ad)
        turn_cash = sum(pb.turnover_cash for pb in ad)
        inc = sum(pb.presumptive_income for pb in ad)
        total += inc
        bp["NatOfBus44AD"] = [{"NameOfBusiness": "Business", "CodeAD": "09028"}]
        bp["PersumptiveInc44AD"] = {
            "GrsTotalTrnOver": rupees(turn_bank + turn_cash),
            "GrsTrnOverBank": rupees(turn_bank), "GrsTotalTrnOverInCash": rupees(turn_cash),
            "TotPersumptiveInc44AD": rupees(inc),
        }
    if ada or (not ad and facts.business_income):
        inc = sum(pb.presumptive_income for pb in ada) or facts.business_income
        receipts = sum(pb.gross_receipts for pb in ada) or (round(inc / 0.5) if inc else 0)
        total += rupees(inc)
        bp["NatOfBus44ADA"] = [{"NameOfBusiness": "Profession", "CodeADA": _DEFAULT_44ADA_CODE}]
        bp["PersumptiveInc44ADA"] = {
            "GrsReceipt": rupees(receipts), "TotPersumptiveInc44ADA": rupees(inc)}
        facts.warnings.append(
            "ITR-4 ScheduleBP filled best-effort (44ADA) — verify nature-of-business code,"
            " turnover split and GSTIN turnover in Winman")
    return bp, rupees(total)


def _hp_property(p: dict) -> dict:
    hp = p["hp"]
    a = hp.address
    return {
        "HPSNo": p["sno"], "PropertyOwner": "SE", "PropCoOwnedFlg": hp.co_owned,
        "ifLetOut": hp.let_out,
        "AddressDetailWithZipCode": {
            "AddrDetail": a.residence_no or a.locality or "NA",
            "CityOrTownOrDistrict": a.city or "NA",
            "StateCode": a.state_code or "19", "CountryCode": a.country_code or "91",
            **({"PinCode": a.pincode} if a.pincode else {}),
        },
        "AsseseeShareProperty": rupees(hp.owner_share_pct),
        "Rentdetails": {
            "AnnualLetableValue": p["alv"], "AnnualOfPropOwned": p["alv"],
            "LocalTaxes": p["muni"], "TotalUnrealizedAndTax": p["muni"],
            "BalanceALV": p["balance"],
            "ThirtyPercentOfBalance": p["thirty"], "IntOnBorwCap": p["interest"],
            "TotalDeduct": rupees(p["thirty"] + p["interest"]), "IncomeOfHP": p["income"],
        },
    }
