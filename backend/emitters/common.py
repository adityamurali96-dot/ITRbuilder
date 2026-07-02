"""Emitter helpers shared across ITR-1..4: personal info, filing status, Chapter VI-A,
TDS/IT schedules, verification. Chapter VI-A applies the new-regime suppression and the
common statutory caps (80C 1.5L, 80TTA 10k, 80TTB 50k, 80CCD1B 50k)."""
from __future__ import annotations

from ..core import dependencies as dep
from ..core.ir import Regime, TaxFacts
from ..core.pathset import rupees

# Sections allowed even under the new regime (115BAC) — employer NPS contribution.
_NEW_REGIME_ALLOWED = {"80CCD2", "80CCH", "80JJAA"}

_CAPS = {"80C": 150000, "80CCC": 150000, "80CCD1B": 50000, "80TTA": 10000,
         "80TTB": 50000, "80GG": 60000, "80U": 125000, "80DD": 125000,
         "80D": 100000, "80DDB": 100000}

# IR section code -> ITR JSON Section key (the schema uses e.g. Section80CCDEmployeeOrSE)
_SECTION_KEY = {
    "80C": "Section80C", "80CCC": "Section80CCC", "80CCD1": "Section80CCDEmployeeOrSE",
    "80CCD1B": "Section80CCD1B", "80CCD2": "Section80CCDEmployer", "80D": "Section80D",
    "80DD": "Section80DD", "80DDB": "Section80DDB", "80E": "Section80E", "80EE": "Section80EE",
    "80EEA": "Section80EEA", "80EEB": "Section80EEB", "80G": "Section80G", "80GG": "Section80GG",
    "80GGA": "Section80GGA", "80GGC": "Section80GGC", "80TTA": "Section80TTA",
    "80TTB": "Section80TTB", "80U": "Section80U", "80QQB": "Section80QQB", "80RRB": "Section80RRB",
}


def creation_info() -> dict:
    # SWCreatedBy/JSONCreatedBy must match [S][W][0-9]{8}; Digest must be "-" or 44 chars.
    return {"SWVersionNo": "1.0", "SWCreatedBy": "SW10000000", "JSONCreatedBy": "SW10000000",
            "JSONCreationDate": "2026-06-25", "IntermediaryCity": "Bengaluru", "Digest": "-"}


def build_personal_info(facts: TaxFacts, form: str) -> dict:
    p = facts.personal
    name = {"FirstName": p.first_name or "", "SurNameOrOrgName": p.surname or p.first_name or ""}
    if p.middle_name:
        name["MiddleName"] = p.middle_name
    addr = p.address
    info = {
        "AssesseeName": name,
        "PAN": p.pan or "",
        "DOB": p.dob or "",
        "Status": p.status,
        "Address": {
            "ResidenceNo": addr.residence_no or "NA",
            "LocalityOrArea": addr.locality or "NA",
            "CityOrTownOrDistrict": addr.city or "NA",
            "StateCode": addr.state_code or "99",
            "CountryCode": addr.country_code or "91",
            "PinCode": addr.pincode or 0,
            "CountryCodeMobile": 91,
            "MobileNo": int(p.mobile) if (p.mobile or "").isdigit() else 0,
            "EmailAddress": p.email or "",
        },
    }
    if p.aadhaar:
        info["AadhaarCardNo"] = p.aadhaar
    return info


# IR nature-of-employment -> ITR-1/4 PersonalInfo.EmployerCategory enum.
_EMPLOYER_CATEGORY = {"GOVT": "CGOV", "PSU": "PSU", "PEPSUEMP": "PE",
                      "PENSIONERS": "PEO", "OTH": "OTH"}


def build_personal_info_flat(facts: TaxFacts, form: str) -> dict:
    """PersonalInfo for the flat forms (ITR-1 / ITR-4): adds SecondaryAdd + EmployerCategory
    and the integer mobile fields the flat schema requires."""
    p = facts.personal
    name = {"FirstName": p.first_name or "", "SurNameOrOrgName": p.surname or p.first_name or ""}
    if p.middle_name:
        name["MiddleName"] = p.middle_name
    a = p.address
    addr: dict = {
        "ResidenceNo": a.residence_no or "NA",
        "LocalityOrArea": a.locality or "NA",
        "CityOrTownOrDistrict": a.city or "NA",
        "CountryCode": a.country_code or "91",
        "CountryCodeMobile": 91,
        "MobileNo": int(p.mobile) if (p.mobile or "").isdigit() else 0,
        "EmailAddress": p.email or "",
    }
    if a.state_code:
        addr["StateCode"] = a.state_code
    if a.residence_name:
        addr["ResidenceName"] = a.residence_name
    if a.road_street:
        addr["RoadOrStreet"] = a.road_street
    if a.pincode:
        addr["PinCode"] = a.pincode
    emp_type = facts.salary.sources[0].employer_type if facts.salary.sources else "NA"
    info: dict = {
        "AssesseeName": name, "PAN": p.pan or "", "Address": addr,
        "SecondaryAdd": "N", "DOB": p.dob or "",
        "EmployerCategory": _EMPLOYER_CATEGORY.get(emp_type, "OTH" if facts.salary.sources else "NA"),
    }
    if p.aadhaar:
        info["AadhaarCardNo"] = p.aadhaar
    return info


def build_filing_status(facts: TaxFacts) -> dict:
    f = facts.filing
    return {
        "ReturnFileSec": int(f.return_section) if (f.return_section or "").isdigit() else 11,
        "OptOutNewTaxRegime": "Y" if f.regime == Regime.OLD else "N",
        "ItrFilingDueDate": f.filing_due_date or "2026-08-31",
        "ResidentialStatus": dep.normalize_residential_status(facts.personal.residential_status),
        "SeventhProvisio139": f.seventh_proviso_139 or "N",
        "HeldUnlistedEqShrPrYrFlg": f.held_unlisted_shares,
        "CompDirectorPrvYrFlg": f.is_director,
        "PortugeseCC5A": f.portuguese_cc_5a,
        "FiiFpiFlag": f.fii_fpi,
    }


def via_dicts(facts: TaxFacts) -> tuple[dict, dict, int]:
    """Return (UsrDeductUndChapVIA, DeductUndChapVIA, total). The *claimed* (Usr) figure is
    clamped to the statutory cap; the *eligible* (Deduct) figure additionally applies the
    conditional dependencies — new-regime suppression, non-resident disallowance, and the
    senior-citizen 80TTA/80TTB rule — via ``core.dependencies``."""
    ctx = dep.context(facts)
    usr, ded = {}, {}
    claimed_total = 0
    total = 0
    for sec, amt in facts.deductions.items.items():
        key = _SECTION_KEY.get(sec)
        if not key:
            continue
        gross = rupees(amt)
        # Clamp the claimed figure to the statutory cap so the JSON is schema-valid (several
        # schema fields enforce a maximum). The over-claim itself is flagged by the validator.
        claimed = min(gross, _CAPS.get(sec, gross))
        usr[key] = claimed
        claimed_total += claimed
        allowed_ok, _reason = dep.deduction_eligibility(sec, ctx)
        allowed = claimed if allowed_ok else 0
        ded[key] = allowed
        total += allowed
    # Each block's total must equal the sum of its own rows (CBDT cross-field rule): the
    # claimed (Usr) total is the sum of the capped claims, the eligible (Deduct) total is
    # the sum of what survives the conditional dependencies.
    usr["TotalChapVIADeductions"] = claimed_total
    ded["TotalChapVIADeductions"] = total
    return usr, ded, total


def chapter_via(facts: TaxFacts) -> tuple[dict, int]:
    """ITR-2/3 ScheduleVIA wrapper around :func:`via_dicts`."""
    usr, ded, total = via_dicts(facts)
    return {"UsrDeductUndChapVIA": usr, "DeductUndChapVIA": ded}, total


def build_filing_status_flat(facts: TaxFacts) -> dict:
    """FilingStatus for ITR-1 / ITR-4 (flat forms)."""
    f = facts.filing
    return {
        "ReturnFileSec": int(f.return_section) if (f.return_section or "").isdigit() else 11,
        "OptOutNewTaxRegime": "Y" if f.regime == Regime.OLD else "N",
        "SeventhProvisio139": f.seventh_proviso_139 or "N",
        "AsseseeRepFlg": "N",
        "ItrFilingDueDate": f.filing_due_date or "2026-08-31",
    }


# TDS section codes the flat-form schema accepts (subset we map to); others fall back to 94A.
_FLAT_TDS_SECTIONS = {
    "92A", "92B", "92C", "192A", "193", "194", "94A", "94B", "94C", "94D", "94E", "94H",
    "94I", "94J-A", "94J-B", "94K", "94M", "94N", "94O", "94Q", "94R", "94S", "195",
}


def flat_tds_other(facts: TaxFacts, array_key: str = "TDSonOthThanSal") -> dict | None:
    """TDSonOthThanSals for ITR-1 / ITR-4 (None when there are none). The inner array key
    differs by form: ITR-1 ``TDSonOthThanSal``, ITR-4 ``TDSonOthThanSalDtls``."""
    rows = []
    for t in facts.taxes_paid.tds:
        if t.is_salary:
            continue
        sec = t.section if t.section in _FLAT_TDS_SECTIONS else "94A"
        rows.append({
            "EmployerOrDeductorOrCollectDetl": {
                "TAN": t.tan or "", "EmployerOrDeductorOrCollecterName": t.deductor_name or ""},
            "TDSSection": sec, "DeductedYr": "2025",
            "AmtForTaxDeduct": rupees(t.gross_amount),
            "TotTDSOnAmtPaid": rupees(t.tax_claimed),
            "ClaimOutOfTotTDSOnAmtPaid": rupees(t.tax_claimed),
        })
    if not rows:
        return None
    return {array_key: rows, "TotalTDSonOthThanSals": rupees(
        sum(t.tax_claimed for t in facts.taxes_paid.tds if not t.is_salary))}


def tds_other_itr4(facts: TaxFacts) -> dict | None:
    """ITR-4 TDSonOthThanSals — its own item shape (TANOfDeductor / TDSClaimed / carry-fwd)."""
    rows = []
    for t in facts.taxes_paid.tds:
        if t.is_salary:
            continue
        sec = t.section if t.section in _FLAT_TDS_SECTIONS else "94A"
        head = t.head if t.head in {"BP", "HP", "OS", "EI"} else "OS"
        rows.append({
            "TANOfDeductor": t.tan or "", "TDSSection": sec, "HeadOfIncome": head,
            "GrossAmount": rupees(t.gross_amount), "TDSDeducted": rupees(t.tax_claimed),
            "TDSClaimed": rupees(t.tax_claimed), "TDSCreditCarriedFwd": 0,
        })
    if not rows:
        return None
    return {"TDSonOthThanSalDtls": rows, "TotalTDSonOthThanSals": rupees(
        sum(t.tax_claimed for t in facts.taxes_paid.tds if not t.is_salary))}


def build_refund(facts: TaxFacts, refund_due: int) -> dict:
    """Refund block: refund due + bank accounts (one flagged for refund)."""
    banks = []
    for i, b in enumerate(facts.personal.bank_accounts):
        banks.append({
            "IFSCCode": b.ifsc or "", "BankName": b.bank_name or "",
            "BankAccountNo": b.account_no or "", "AccountType": b.account_type or "SB",
            "UseForRefund": "true" if (b.use_for_refund or i == 0) else "false",
        })
    return {"RefundDue": rupees(refund_due),
            "BankAccountDtls": {"AddtnlBankDetails": banks}}


def schedule_it(facts: TaxFacts) -> dict | None:
    """Advance tax + self-assessment challans (None when there are none)."""
    rows = []
    for c in facts.taxes_paid.challans:
        rows.append({
            "BSRCode": c.bsr_code or "", "DateDep": c.date or "",
            "SrlNoOfChaln": int(c.serial_no) if (c.serial_no or "").isdigit() else 0,
            "Amt": rupees(c.amount),
        })
    if not rows:
        return None
    return {"TaxPayment": rows, "TotalTaxPayments": rupees(sum(c.amount for c in facts.taxes_paid.challans))}


def schedule_tds1(facts: TaxFacts) -> dict | None:
    """TDS on salary (None when there are no salary-TDS rows)."""
    rows = []
    for t in facts.taxes_paid.tds:
        if not t.is_salary:
            continue
        rows.append({
            "EmployerOrDeductorOrCollectDetl": {
                "TAN": t.tan or "", "EmployerOrDeductorOrCollecterName": t.deductor_name or ""},
            "IncChrgSal": rupees(t.gross_amount), "TotalTDSSal": rupees(t.tax_claimed),
        })
    if not rows:
        return None
    return {"TDSonSalary": rows, "TotalTDSonSalaries": rupees(
        sum(t.tax_claimed for t in facts.taxes_paid.tds if t.is_salary))}


def schedule_tds2(facts: TaxFacts) -> dict | None:
    """TDS on income other than salary, ITR-2/3 shape (None when there are none)."""
    rows = []
    for t in facts.taxes_paid.tds:
        if t.is_salary:
            continue
        sec = t.section if t.section in _FLAT_TDS_SECTIONS else "94A"
        # HeadOfIncome enum on TDS2 excludes SAL/BP for ITR-2; clamp non-salary TDS to OS.
        head = t.head if t.head in {"HP", "CG", "OS", "EI"} else "OS"
        rows.append({
            "TDSCreditName": "S", "TANOfDeductor": t.tan or "", "TDSSection": sec,
            "GrossAmount": rupees(t.gross_amount), "HeadOfIncome": head,
            "TaxDeductCreditDtls": {"TaxClaimedOwnHands": rupees(t.tax_claimed),
                                    "TaxDeductedOwnHands": rupees(t.tax_claimed)},
        })
    if not rows:
        return None
    return {"TDSOthThanSalaryDtls": rows, "TotalTDSonOthThanSals": rupees(
        sum(t.tax_claimed for t in facts.taxes_paid.tds if not t.is_salary))}


def apply_old_regime_10iea(filing_status: dict, facts: TaxFacts, *, itr3: bool = False) -> None:
    """ITR-3 / ITR-4 don't carry OptOutNewTaxRegime — opting for the OLD regime is signalled
    via the Form 10-IEA flags. New regime is the default (no flag needed)."""
    filing_status.pop("OptOutNewTaxRegime", None)   # not a schema key on ITR-3/4, either regime
    if facts.filing.regime != Regime.OLD:
        return
    filing_status["F10IEACurrAYOldRegime"] = "Y"
    if itr3:
        filing_status["OptOldRegimeCurrAY"] = "Y"
    facts.warnings.append(
        "OLD regime on ITR-3/4 requires Form 10-IEA — enter its acknowledgement no. in Winman")


def tax_figures(facts: TaxFacts) -> dict:
    """Compute the tax-liability / taxes-paid roll-up from the firm's tax summary.

    Everything is zero when no computation was uploaded (the warn-but-allow path) — the
    return still emits, just with blank tax figures for the preparer to complete.
    """
    ts = facts.tax_summary
    tax = rupees(ts.tax_on_total_income or 0)
    rebate = rupees(ts.rebate_87a or 0)
    after_rebate = max(tax - rebate, 0)
    surcharge = rupees(ts.surcharge or 0)
    cess = rupees(ts.cess or 0)
    gross_liab = after_rebate + surcharge + cess
    sec89 = rupees(ts.relief_89 or 0)
    net_liab = max(gross_liab - sec89, 0)
    i234a = rupees(ts.interest_234a or 0)
    i234b = rupees(ts.interest_234b or 0)
    i234c = rupees(ts.interest_234c or 0)
    int_total = i234a + i234b + i234c
    tot_plus_int = net_liab + int_total
    tds = rupees(sum(t.tax_claimed for t in facts.taxes_paid.tds))
    adv = rupees(sum(c.amount for c in facts.taxes_paid.challans if c.kind == "ADV"))
    sat = rupees(sum(c.amount for c in facts.taxes_paid.challans if c.kind == "SAT"))
    total_paid = tds + adv + sat
    return {
        "tax": tax, "rebate": rebate, "after_rebate": after_rebate, "surcharge": surcharge,
        "cess": cess, "gross_liab": gross_liab, "sec89": sec89, "net_liab": net_liab,
        "i234a": i234a, "i234b": i234b, "i234c": i234c, "int_total": int_total,
        "tot_plus_int": tot_plus_int, "tds": tds, "adv": adv, "sat": sat,
        "total_paid": total_paid, "bal_payable": max(tot_plus_int - total_paid, 0),
        "refund": max(total_paid - tot_plus_int, 0),
    }


def build_verification(facts: TaxFacts, *, with_date: bool = True) -> dict:
    """Verification block. The flat forms (ITR-1/4) have no ``Date`` field in their schema —
    pass ``with_date=False`` for them."""
    p = facts.personal
    full = " ".join(x for x in (p.first_name, p.middle_name, p.surname) if x)
    out = {"Declaration": {"AssesseeVerName": full, "AssesseeVerPAN": p.pan or "",
                           "FatherName": p.father_name or ""},
           "Capacity": "S", "Place": p.address.city or "Bengaluru"}
    if with_date:
        out["Date"] = "2026-06-25"
    return out
