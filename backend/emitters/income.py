"""Shared income computation + schedule builders used by every form emitter.

The arithmetic of each head (salary net, HP income, OS gross) is identical across forms;
only the JSON shape differs. So the ``compute_*`` helpers return plain numbers (reused by
the flat ITR-1/4 IncomeDeductions block) and the ``schedule_*`` helpers wrap them into the
ITR-2/3 nested schedule objects. Capital gains are intentionally absent (imported into
Winman separately).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..core.ir import Regime, TaxFacts
from ..core.pathset import rupees

NEW_REGIME_STD_DED = 75000
OLD_REGIME_STD_DED = 50000


@dataclass
class SalaryCalc:
    gross: int = 0          # salary + perquisites + profits in lieu
    perquisites: int = 0
    profits_in_lieu: int = 0
    base_salary: int = 0    # salary component only (17(1))
    exempt: int = 0
    std_ded: int = 0
    entertainment: int = 0
    professional_tax: int = 0
    ded16: int = 0
    net: int = 0
    total: int = 0
    exempt_items: list[tuple[str, int]] = field(default_factory=list)
    sources: list = field(default_factory=list)


def compute_salary(facts: TaxFacts) -> SalaryCalc:
    s = facts.salary
    base = sum(src.gross_salary for src in s.sources)
    perq = sum(src.perquisites for src in s.sources)
    pil = sum(src.profits_in_lieu for src in s.sources)
    gross = base + perq + pil
    exempt = abs(sum(a.amount for src in s.sources for a in src.exempt_allowances))
    # Deduction components may be parsed with a "less:" sign — take magnitude (JSON wants ≥0).
    # Standard deduction u/s 16(ia) is statutorily capped: ₹75,000 under the new regime,
    # ₹50,000 under the old (the schema maximum of 75,000 alone would let an old-regime
    # over-claim through).
    std_cap = NEW_REGIME_STD_DED if facts.filing.regime == Regime.NEW else OLD_REGIME_STD_DED
    std = min(abs(s.standard_deduction_16ia), std_cap)
    if facts.filing.regime == Regime.NEW and gross and not std:
        std = min(NEW_REGIME_STD_DED, gross)
    ent = abs(s.entertainment_16ii) if facts.filing.regime == Regime.OLD else 0
    ptax = abs(s.professional_tax_16iii) if facts.filing.regime == Regime.OLD else 0
    ded16 = std + ent + ptax
    net = max(gross - exempt, 0)
    total = max(net - ded16, 0)
    exempt_items = [(a.section, rupees(a.amount))
                    for src in s.sources for a in src.exempt_allowances]
    return SalaryCalc(
        gross=rupees(gross), perquisites=rupees(perq), profits_in_lieu=rupees(pil),
        base_salary=rupees(base), exempt=rupees(exempt), std_ded=rupees(std),
        entertainment=rupees(ent), professional_tax=rupees(ptax), ded16=rupees(ded16),
        net=rupees(net), total=rupees(total), exempt_items=exempt_items, sources=s.sources,
    )


def compute_hp(facts: TaxFacts) -> tuple[list[dict], int]:
    """Per-property number bundle (form-agnostic) + total HP income."""
    out, total = [], 0
    for i, hp in enumerate(facts.house_properties, start=1):
        alv, muni = hp.annual_letable_value, hp.municipal_tax
        balance = max(alv - muni, 0)
        thirty = round(balance * 0.30)
        interest = hp.interest_on_borrowed
        income = round(balance - thirty - interest)
        total += income
        out.append({
            "sno": i, "hp": hp, "alv": rupees(alv), "muni": rupees(muni),
            "balance": rupees(balance), "thirty": rupees(thirty),
            "interest": rupees(interest), "income": rupees(income),
        })
    return out, rupees(total)


@dataclass
class OsCalc:
    sb: int = 0
    fd: int = 0
    refund: int = 0
    dividend: int = 0
    family_pension: int = 0
    other: int = 0
    interest_gross: int = 0
    gross: int = 0           # total OS chargeable at applicable rate


def compute_os(facts: TaxFacts) -> OsCalc:
    os = facts.other_sources
    interest_gross = (os.savings_bank_interest + os.term_deposit_interest
                      + os.income_tax_refund_interest + os.other)
    gross = interest_gross + os.dividend + os.family_pension
    return OsCalc(
        sb=rupees(os.savings_bank_interest), fd=rupees(os.term_deposit_interest),
        refund=rupees(os.income_tax_refund_interest), dividend=rupees(os.dividend),
        family_pension=rupees(os.family_pension), other=rupees(os.other),
        interest_gross=rupees(interest_gross), gross=rupees(gross),
    )


def others_inc_details(o: OsCalc) -> list[dict]:
    """OthersIncDtlsOthSrc rows for the flat ITR-1/4 OS block (nature code + amount)."""
    rows = []
    for nature, amt in (("SAV", o.sb), ("IFD", o.fd), ("TAX", o.refund),
                        ("DIV", o.dividend), ("FAP", o.family_pension), ("OTH", o.other)):
        if amt:
            rows.append({"OthSrcNatureDesc": nature, "OthSrcOthAmount": amt})
    return rows


@dataclass
class HeadTotals:
    """Head incomes with the current-year house-property loss set off against other heads.

    A self-occupied property's home-loan interest produces a HP loss; the ITR sets it off
    against salary / other sources (capped at ₹2,00,000) and the head schedules (CYLA / BFLA /
    Part B-TI) must show non-negative post-set-off figures. When HP income is non-negative
    this is a no-op (``*_after`` == raw head).
    """
    salary: int = 0
    hp: int = 0                # raw (signed) HP income
    os: int = 0
    business: int = 0
    hp_loss: int = 0           # magnitude of the HP loss (0 if none)
    setoff_sal: int = 0
    setoff_os: int = 0
    salary_after: int = 0
    hp_after: int = 0          # max(hp, 0)
    os_after: int = 0
    gti: int = 0

    @property
    def total_setoff(self) -> int:
        return self.setoff_sal + self.setoff_os


HP_LOSS_SETOFF_CAP = 200000


def head_totals(facts: TaxFacts) -> HeadTotals:
    sal = compute_salary(facts).total
    _props, hp = compute_hp(facts)
    os_ = compute_os(facts).gross
    biz = round(facts.business_income + sum(p.presumptive_income for p in facts.presumptive))
    hp_loss = max(-hp, 0)
    setoff = min(hp_loss, HP_LOSS_SETOFF_CAP)
    from_sal = min(setoff, sal)
    from_os = min(setoff - from_sal, os_)
    sal_after = sal - from_sal
    os_after = os_ - from_os
    hp_after = max(hp, 0)
    gti = sal_after + hp_after + os_after + biz
    return HeadTotals(
        salary=sal, hp=hp, os=os_, business=biz, hp_loss=hp_loss,
        setoff_sal=from_sal, setoff_os=from_os, salary_after=sal_after,
        hp_after=hp_after, os_after=os_after, gti=gti,
    )


# --- ITR-2 / ITR-3 nested schedule objects --------------------------------------

def _employer_address(src) -> dict:
    """AddressDetail for a ScheduleS salary row (required: AddrDetail, City, StateCode)."""
    a = src.employer_address
    out = {
        "AddrDetail": a.residence_no or a.locality or "NA",
        "CityOrTownOrDistrict": a.city or "NA",
        "StateCode": a.state_code or "99",
    }
    if a.pincode:
        out["PinCode"] = a.pincode
    return out


def schedule_s(facts: TaxFacts) -> tuple[dict, int]:
    c = compute_salary(facts)
    salaries_arr = [{
        "NameOfEmployer": src.employer_name or "", "NatureOfEmployment": src.employer_type,
        "AddressDetail": _employer_address(src),
        "Salarys": {
            "Salary": rupees(src.gross_salary), "ValueOfPerquisites": rupees(src.perquisites),
            "ProfitsinLieuOfSalary": rupees(src.profits_in_lieu),
            "GrossSalary": rupees(src.gross_salary + src.perquisites + src.profits_in_lieu),
        },
    } for src in c.sources]
    return {
        "TotalGrossSalary": c.gross, "Salaries": salaries_arr,
        "AllwncExtentExemptUs10": c.exempt, "NetSalary": c.net,
        "DeductionUS16": c.ded16, "DeductionUnderSection16ia": c.std_ded,
        "EntertainmntalwncUs16ii": c.entertainment, "ProfessionalTaxUs16iii": c.professional_tax,
        "TotIncUnderHeadSalaries": c.total,
    }, c.total


def schedule_hp(facts: TaxFacts) -> tuple[dict, int]:
    props, total = compute_hp(facts)
    out = []
    for p in props:
        hp = p["hp"]
        a = hp.address
        out.append({
            "HPSNo": p["sno"], "PropertyOwner": hp.owner_type, "ifLetOut": hp.let_out,
            "PropCoOwnedFlg": hp.co_owned, "AsseseeShareProperty": rupees(hp.owner_share_pct),
            "AddressDetailWithZipCode": {
                "AddrDetail": a.residence_no or a.locality or "NA",
                "CityOrTownOrDistrict": a.city or "NA",
                "StateCode": a.state_code or "99", "CountryCode": a.country_code or "91",
                **({"PinCode": a.pincode} if a.pincode else {}),
            },
            "Rentdetails": {
                "AnnualLetableValue": p["alv"], "AnnualOfPropOwned": p["alv"],
                "LocalTaxes": p["muni"], "TotalUnrealizedAndTax": p["muni"],
                "BalanceALV": p["balance"], "ThirtyPercentOfBalance": p["thirty"],
                "TotalDeduct": rupees(p["thirty"] + p["interest"]),
                "IntOnBorwCap": p["interest"], "IncomeOfHP": p["income"],
            },
        })
    return {"PropertyDetails": out, "TotalIncomeChargeableUnHP": total}, total


def schedule_os(facts: TaxFacts) -> tuple[dict, int]:
    o = compute_os(facts)
    return {
        "IncOthThanOwnRaceHorse": {
            "GrossIncChrgblTaxAtAppRate": o.gross, "DividendGross": o.dividend,
            "InterestGross": o.interest_gross, "IntrstFrmSavingBank": o.sb,
            "IntrstFrmTermDeposit": o.fd, "IntrstFrmIncmTaxRefund": o.refund,
            "IntrstFrmOthers": o.other, "FamilyPension": o.family_pension,
        },
        "TotOthSrcNoRaceHorse": o.gross, "IncChargeable": o.gross,
    }, o.gross


def schedule_cyla(ht: HeadTotals) -> dict:
    """Current-year loss adjustment — sets off any HP loss against salary / other sources."""
    return {
        "Salary": {"IncCYLA": {
            "IncOfCurYrUnderThatHead": ht.salary, "HPlossCurYrSetoff": ht.setoff_sal,
            "IncOfCurYrAfterSetOff": ht.salary_after}},
        "HP": {"IncCYLA": {
            "IncOfCurYrUnderThatHead": ht.hp_after, "IncOfCurYrAfterSetOff": ht.hp_after}},
        "OthSrcExclRaceHorse": {"IncCYLA": {
            "IncOfCurYrUnderThatHead": ht.os, "HPlossCurYrSetoff": ht.setoff_os,
            "IncOfCurYrAfterSetOff": ht.os_after}},
        "TotalCurYr": {"TotHPlossCurYr": ht.hp_loss, "TotOthSrcLossNoRaceHorse": 0},
        "TotalLossSetOff": {"TotHPlossCurYrSetoff": ht.total_setoff,
                            "TotOthSrcLossNoRaceHorseSetoff": 0},
    }


def schedule_bfla(ht: HeadTotals) -> dict:
    """Brought-forward loss adjustment — pass-through (no b/f losses carried) of post-CYLA."""
    def blk(v):
        return {"IncBFLA": {"IncOfCurYrUndHeadFromCYLA": v, "IncOfCurYrAfterSetOffBFLosses": v}}
    return {
        "Salary": blk(ht.salary_after), "HP": blk(ht.hp_after),
        "OthSrcExclRaceHorse": blk(ht.os_after),
        "TotalBFLossSetOff": {"TotBFLossSetoff": 0},
        "IncomeOfCurrYrAftCYLABFLA": ht.gti,
    }
