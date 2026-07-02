"""ITR-1 (Sahaj) emitter: Canonical IR -> ITR-1 JSON (AY 2026-27).

ITR-1 is the flat single-page form (salary + one house property + other sources, total
income up to the Sahaj ceiling). Income heads are computed with the shared ``income``
helpers; tax figures come from the firm's computation. Capital gains beyond LTCG-112A are
not representable here (use ITR-2).
"""
from __future__ import annotations

from ..core.ir import TaxFacts
from ..core.pathset import rupees
from . import income
from .common import (
    build_filing_status_flat, build_personal_info_flat, build_refund, build_verification,
    creation_info, flat_tds_other, schedule_it, schedule_tds1, tax_figures, via_dicts,
)


def emit(facts: TaxFacts) -> dict:
    facts.filing.filing_due_date = facts.filing.filing_due_date or "2026-07-31"
    c = income.compute_salary(facts)
    hp_props, hp_total = income.compute_hp(facts)
    o = income.compute_os(facts)
    usr, ded, via_total = via_dicts(facts)
    income_sal = c.total
    gti = income_sal + hp_total + o.gross
    total_income = max(gti - via_total, 0)
    tf = tax_figures(facts)

    body = {
        "CreationInfo": creation_info(),
        "Form_ITR1": {
            "FormName": "ITR-1", "Description": "For Indl - salary, one house property and"
            " other sources", "AssessmentYear": "2026",
            "SchemaVer": "Ver1.0", "FormVer": "Ver1.0",
        },
        "PersonalInfo": build_personal_info_flat(facts, "ITR1"),
        "FilingStatus": build_filing_status_flat(facts),
        "ITR1_IncomeDeductions": {
            "GrossSalary": c.gross, "Salary": c.base_salary,
            "PerquisitesValue": c.perquisites, "ProfitsInSalary": c.profits_in_lieu,
            "AllwncExemptUs10": {
                "AllwncExemptUs10Dtls": [
                    {"SalNatureDesc": s, "SalOthAmount": a} for s, a in c.exempt_items],
                "TotalAllwncExemptUs10": c.exempt,
            },
            "NetSalary": c.net, "DeductionUs16": c.ded16, "DeductionUs16ia": c.std_ded,
            "EntertainmentAlw16ii": c.entertainment, "ProfessionalTaxUs16iii": c.professional_tax,
            "IncomeFromSal": c.total,
            "PropertyDetails": [_hp_property(p) for p in hp_props],
            "TotalIncomeChargeableUnHP": hp_total,
            "IncomeOthSrc": o.gross,
            "OthersInc": {"OthersIncDtlsOthSrc": income.others_inc_details(o)},
            "GrossTotIncome": gti, "GrossTotIncomeIncLTCG112A": gti,
            "UsrDeductUndChapVIA": usr, "DeductUndChapVIA": ded,
            "TotalIncome": total_income,
        },
        "ITR1_TaxComputation": {
            "TotalTaxPayable": tf["tax"], "Rebate87A": tf["rebate"],
            "TaxPayableOnRebate": tf["after_rebate"], "EducationCess": tf["cess"],
            "GrossTaxLiability": tf["gross_liab"], "Section89": tf["sec89"],
            "NetTaxLiability": tf["net_liab"], "TotalIntrstPay": tf["int_total"],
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
        "Verification": build_verification(facts, with_date=False),
    }
    for key, val in (("TDSonSalaries", schedule_tds1(facts)),
                     ("TDSonOthThanSals", flat_tds_other(facts)),
                     ("TaxPayments", schedule_it(facts))):
        if val:
            body[key] = val
    return {"ITR": {"ITR1": body}}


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
