"""PrefillAdapter: the income-tax department prefill JSON -> Canonical IR.

The prefill JSON (downloaded from the e-Filing portal) is the *scaffold* for a return:
identity, address, bank accounts, regime/disclosure flags, the salary breakup (employer
name / TAN / address, exempt allowances u/s 10, standard deduction), savings/term-deposit
interest, Chapter VI-A claims, and — from ``form26as`` — TDS (salary and non-salary) and
advance/self-assessment tax challans. Last year's ``scheduleAL`` is carried as a starting
point for the Assets & Liabilities disclosure.

The firm's computation Excel (ComputationAdapter) carries the *authoritative* income and
tax totals; ``core.merge`` decides precedence. This adapter is written so that prefill
*alone* yields a sensible IR (the user may upload only prefill), and is defensive about the
many ``null`` branches the portal emits.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Optional

from ..core.ir import (
    Address, BankAccount, Challan, ExemptAllowance, PersonalInfo, Regime,
    SalarySource, TaxDeducted, TaxFacts,
)

# Department section keys (in form24q / insights) -> IR Chapter VI-A section codes.
# Keys arrive with inconsistent casing ("Section80C" / "section80c"); we lower-case first.
_VIA_KEY_MAP = {
    "section80c": "80C", "section80ccc": "80CCC",
    "section80ccdemployeeorse": "80CCD1", "section80ccd1b": "80CCD1B",
    "section80ccdemployer": "80CCD2", "section80d": "80D", "section80dd": "80DD",
    "section80ddb": "80DDB", "section80e": "80E", "section80ee": "80EE",
    "section80eea": "80EEA", "section80eeb": "80EEB", "section80g": "80G",
    "section80gg": "80GG", "section80gga": "80GGA", "section80ggc": "80GGC",
    "section80tta": "80TTA", "section80ttb": "80TTB", "section80u": "80U",
    "section80qqb": "80QQB", "section80rrb": "80RRB", "section80cch": "80CCH",
}

# Department fiscal-year cut-off: challans deposited after 31-Mar are self-assessment tax.
_FY_END = "2026-03-31"


def _g(d: Any, *keys, default=None):
    """Safe nested get that tolerates None at any level (prefill is full of nulls)."""
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur if cur is not None else default


def _num(v) -> float:
    try:
        if v is None or v == "":
            return 0.0
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _decode_aadhaar(raw: Optional[str]) -> Optional[str]:
    """Prefill base64-encodes the Aadhaar number; the ITR JSON wants 12 plain digits."""
    if not raw:
        return None
    if re.fullmatch(r"\d{12}", raw):
        return raw
    try:
        dec = base64.b64decode(raw).decode("utf-8", "ignore")
        return dec if re.fullmatch(r"\d{12}", dec) else None
    except Exception:
        return None


class PrefillAdapter:
    """Parse a department prefill JSON file into a TaxFacts IR."""

    def parse(self, path: str | Path, facts: Optional[TaxFacts] = None) -> TaxFacts:
        facts = facts or TaxFacts()
        with open(path) as fh:
            data = json.load(fh)
        facts.warnings.append("Prefill JSON ingested from e-Filing portal")

        self._personal(data, facts)
        self._bank(data, facts)
        self._filing_flags(data, facts)
        self._salary(data, facts)
        self._other_sources(data, facts)
        self._deductions(data, facts)
        self._taxes_paid(data, facts)
        self._assets(data, facts)
        self._foreign(data, facts)
        return facts

    # -- personal / address ------------------------------------------------------
    def _personal(self, data, facts: TaxFacts) -> None:
        pi = _g(data, "personalInfo", default={})
        p: PersonalInfo = facts.personal
        p.pan = p.pan or _g(pi, "pan") or _g(pi, "assesseVerPan")
        p.first_name = p.first_name or _g(pi, "assesseeName", "firstName")
        p.surname = p.surname or _g(pi, "assesseeName", "surNameOrOrgName")
        p.dob = p.dob or _g(pi, "dob")
        p.father_name = p.father_name or _g(pi, "fatherName")
        p.aadhaar = p.aadhaar or _decode_aadhaar(_g(pi, "aadhaarCardNo"))
        p.status = _g(pi, "status") or p.status
        p.residential_status = _g(pi, "filingStatus", "residentialStatus") or p.residential_status

        a = _g(pi, "address", default={})
        addr: Address = p.address
        addr.residence_no = addr.residence_no or _g(a, "residenceNo")
        addr.residence_name = addr.residence_name or _g(a, "residenceName")
        addr.road_street = addr.road_street or _g(a, "roadOrStreet")
        addr.locality = addr.locality or _g(a, "localityOrArea")
        addr.city = addr.city or _g(a, "cityOrTownOrDistrict")
        addr.state_code = addr.state_code or _g(a, "stateCode")
        addr.country_code = _g(a, "countryCode") or addr.country_code
        pin = _g(a, "pinCode")
        if pin and not addr.pincode:
            try:
                addr.pincode = int(pin)
            except (TypeError, ValueError):
                pass
        p.mobile = p.mobile or (str(_g(a, "mobileNo")) if _g(a, "mobileNo") else None)
        p.email = p.email or _g(a, "emailAddress")

    # -- bank accounts -----------------------------------------------------------
    def _bank(self, data, facts: TaxFacts) -> None:
        if facts.personal.bank_accounts:
            return
        for grp in _g(data, "bankAccountDtls", default=[]) or []:
            for b in _g(grp, "addtnlBankDetails", default=[]) or []:
                facts.personal.bank_accounts.append(BankAccount(
                    ifsc=_g(b, "ifsccode"),
                    bank_name=_g(b, "bankName"),
                    account_no=str(_g(b, "bankAccountNo") or "") or None,
                    account_type=_g(b, "accountType") or _g(b, "AccountType"),
                    use_for_refund=str(_g(b, "useForRefund", default="")).lower() == "true",
                ))

    # -- filing / disclosure flags ----------------------------------------------
    def _filing_flags(self, data, facts: TaxFacts) -> None:
        f = facts.filing
        sp = _g(data, "filingStatus", "SeventhProvisio139")
        if sp:
            f.seventh_proviso_139 = sp
        last = _g(data, "lastFiledITR", default={})
        if _g(last, "heldUnlistedEqShrPrYrFlg"):
            f.held_unlisted_shares = _g(last, "heldUnlistedEqShrPrYrFlg")
        if _g(last, "compDirectorPrvYrFlg"):
            f.is_director = _g(last, "compDirectorPrvYrFlg")
        nat = _g(last, "natOfEmployment", default=[]) or []
        if nat and isinstance(nat, list):
            facts.warnings.append(f"Prefill nature of employment: {nat[0]}")

    # -- salary ------------------------------------------------------------------
    def _salary(self, data, facts: TaxFacts) -> None:
        if facts.salary.sources:
            return
        # form24q carries the richest employer detail (address + nature breakup); fall back
        # to insights.salaries; then to insights.cumulativeSalary as a single lump.
        rows = (_g(data, "form24q", "salaries", "salary", default=[])
                or _g(data, "insights", "salaries", "salary", default=[]) or [])
        emp_addr_default = None
        for r in rows:
            s = SalarySource()
            s.employer_name = _g(r, "nameOfEmployer")
            s.employer_tan = _g(r, "tanOfEmployer")
            s.gross_salary = _num(_g(r, "salarys", "salary"))
            s.perquisites = _num(_g(r, "salarys", "valueOfPerquisites"))
            s.profits_in_lieu = _num(_g(r, "salarys", "profitsinLieuOfSalary"))
            ad = _g(r, "addressDetail", default={})
            if ad:
                s.employer_address = Address(
                    residence_no=_g(ad, "addDetail"),
                    city=_g(ad, "cityOrTownOrDistrict"),
                    state_code=_g(ad, "stateCode"),
                    pincode=int(_g(ad, "pinCode")) if str(_g(ad, "pinCode") or "").isdigit() else None,
                )
                emp_addr_default = s.employer_address
            if s.gross_salary or s.employer_name:
                facts.salary.sources.append(s)

        # exempt allowances u/s 10 (gratuity 10(10), leave encashment 10(10AA), HRA 10(13A)...)
        exempts = _g(data, "form24q", "allwncExemptUs10DtlsType", default=[]) or []
        if exempts and facts.salary.sources:
            tgt = facts.salary.sources[0]
            for e in exempts:
                amt = _num(_g(e, "salOthAmount"))
                sec = _g(e, "salNatureDesc")
                if amt and sec:
                    tgt.exempt_allowances.append(ExemptAllowance(sec, amt))

        # standard deduction / professional tax / entertainment (16ia/16iii/16ii)
        idd = _g(data, "form24q", "incomeDeductions", default={})
        if idd:
            facts.salary.standard_deduction_16ia = (
                facts.salary.standard_deduction_16ia or _num(_g(idd, "deductionUs16Ia")))
            facts.salary.professional_tax_16iii = (
                facts.salary.professional_tax_16iii or _num(_g(idd, "professionalTaxUs16Iii")))
            facts.salary.entertainment_16ii = (
                facts.salary.entertainment_16ii or _num(_g(idd, "entertainmentAlw16Ii")))

    # -- other sources -----------------------------------------------------------
    def _other_sources(self, data, facts: TaxFacts) -> None:
        os = facts.other_sources
        sb = _num(_g(data, "insights", "intrstFrmSavingBank"))
        fd = _num(_g(data, "insights", "intrstFrmTermDeposit")
                  or _g(data, "form26as", "intrstFrmTermDeposit"))
        if sb and not os.savings_bank_interest:
            os.savings_bank_interest = sb
        if fd and not os.term_deposit_interest:
            os.term_deposit_interest = fd
        # any other-source nature lines (IFD/SAV already captured above; others -> other)
        for it in _g(data, "insights", "incomeDeductionsOthersInc", default=[]) or []:
            nature = (_g(it, "othSrcNatureDesc") or "").upper()
            amt = _num(_g(it, "othSrcOthAmount"))
            if not amt or nature in ("SAV", "IFD"):
                continue
            os.other += amt

    # -- Chapter VI-A ------------------------------------------------------------
    def _deductions(self, data, facts: TaxFacts) -> None:
        # insights is the most reliable (final) view; supplement with form24q non-zero rows.
        for src in (_g(data, "insights", "UsrDeductUndChapVIAType", default={}),
                    _g(data, "form24q", "usrDeductUndChapVIAType", default={}),
                    _g(data, "lastFiledITR", "usrDeductUndChapVIAType", default={})):
            for k, v in (src or {}).items():
                amt = _num(v)
                code = _VIA_KEY_MAP.get(k.lower())
                if code and amt and code not in facts.deductions.items:
                    facts.deductions.set(code, amt)

    # -- taxes paid (TDS + challans) ---------------------------------------------
    def _taxes_paid(self, data, facts: TaxFacts) -> None:
        tp = facts.taxes_paid
        # challans (advance / self-assessment) from form 26AS
        for c in _g(data, "form26as", "taxPayments", "taxPayment", default=[]) or []:
            date = _g(c, "dateDep")
            kind = "SAT" if (date and date > _FY_END) else "ADV"
            tp.challans.append(Challan(
                bsr_code=str(_g(c, "bsrCode") or "") or None,
                date=date, serial_no=str(_g(c, "srlNoOfChaln") or "") or None,
                amount=_num(_g(c, "amt")), kind=kind,
            ))
        # TDS on salary
        for t in _g(data, "form26as", "tdsOnSalaries", "tdsOnSalary", default=[]) or []:
            tp.tds.append(TaxDeducted(
                deductor_name=_g(t, "employerOrDeductorOrCollectDetl",
                                 "employerOrDeductorOrCollecterName"),
                tan=_g(t, "employerOrDeductorOrCollectDetl", "tan"),
                gross_amount=_num(_g(t, "grossAmount")),
                tax_claimed=_num(_g(t, "taxDeductCreditDtls", "taxClaimedOwnHands")),
                head="SAL", is_salary=True,
            ))
        # TDS on income other than salary
        for t in _g(data, "form26as", "tdsOnOthThanSals", "tdSonOthThanSal", default=[]) or []:
            tp.tds.append(TaxDeducted(
                deductor_name=_g(t, "employerOrDeductorOrCollectDetl",
                                 "employerOrDeductorOrCollecterName"),
                tan=_g(t, "employerOrDeductorOrCollectDetl", "tan"),
                section=_g(t, "sectionCode"),
                gross_amount=_num(_g(t, "grossAmount")),
                tax_claimed=_num(_g(t, "taxDeductCreditDtls", "taxClaimedOwnHands")),
                head=_g(t, "headOfIncome"), is_salary=False,
            ))

    # -- Schedule AL (last filed, as a starting point) ---------------------------
    def _assets(self, data, facts: TaxFacts) -> None:
        if facts.schedule_al:
            return
        al = _g(data, "scheduleAL") or _g(data, "lastFiledITR", "scheduleAL")
        if not isinstance(al, dict):
            return
        mov = _g(al, "MovableAsset", default={})
        if not (mov or _g(al, "ImmovableDetails")):
            return
        block: dict = {"MovableAsset": {k: int(_num(v)) for k, v in (mov or {}).items()}}
        imm = _g(al, "ImmovableDetails", default=[]) or []
        if imm:
            block["ImmovableDetails"] = imm
        if _g(al, "LiabilityInRelatAssets") is not None:
            block["LiabilityInRelatAssets"] = int(_num(_g(al, "LiabilityInRelatAssets")))
        facts.schedule_al = block
        facts.warnings.append(
            "Schedule AL seeded from LAST YEAR's prefill — verify against 31-Mar-2025 values")

    # -- Foreign assets hint -----------------------------------------------------
    def _foreign(self, data, facts: TaxFacts) -> None:
        flag = _g(data, "lastFiledITR", "assetOutIndiaFlag")
        fbank = _g(data, "lastFiledITR", "foreignBankDetails", default=[]) or []
        if (flag and str(flag).upper() not in ("NO", "N", "")) or fbank:
            facts.warnings.append(
                "Prefill indicates foreign assets last year — upload the Foreign Assets"
                " schedule (Schedule FA cannot be auto-derived)")
