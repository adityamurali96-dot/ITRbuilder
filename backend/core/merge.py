"""Merge the source IRs (prefill + computation) into one TaxFacts with clear precedence.

Two adapters produce overlapping facts:
  * PrefillAdapter — authoritative for *identity* (name/PAN/DOB/address/bank), the salary
    *scaffold* (employer name/TAN/address, exempt-u/s-10 breakup), TDS + challans (from
    26AS) and disclosure flags. Carries last-year Schedule AL as a starting point.
  * ComputationAdapter — authoritative for the *income heads* and the firm's *tax totals*.

Precedence rule of thumb: identity/taxes-paid/AL come from prefill; income amounts and the
tax summary come from the computation; each falls back to the other when one side is silent.
The whole pipeline is "fill it or flag it" — nothing is dropped silently; gaps become
warnings. Uploaded AL / FA workbooks (parsed separately) override their prefill seeds.
"""
from __future__ import annotations

from .ir import Regime, Salary, TaxFacts


def _prefer(primary, fallback):
    """Return ``primary`` if it is truthy (non-empty / non-zero), else ``fallback``."""
    return primary if primary else fallback


def merge(prefill: TaxFacts | None, comp: TaxFacts | None,
          *, form: str, regime: Regime) -> TaxFacts:
    pf = prefill or TaxFacts()
    cp = comp or TaxFacts()
    out = TaxFacts(form=form)
    out.filing = cp.filing if comp else pf.filing
    out.filing.regime = regime

    _merge_personal(pf, cp, out)
    _merge_filing_flags(pf, out)
    _merge_salary(pf, cp, out)
    _merge_house(pf, cp, out)
    _merge_other_sources(pf, cp, out)
    _merge_business(pf, cp, out)
    _merge_deductions(pf, cp, out)
    _merge_taxes_paid(pf, cp, out)
    _merge_tax_summary(cp, out)
    _merge_disclosures(pf, cp, out)

    # provenance: keep both audit trails
    out.line_items = pf.line_items + cp.line_items
    out.warnings = pf.warnings + cp.warnings
    return out


def _merge_personal(pf, cp, out) -> None:
    # Identity from prefill (matches PAN database); fill any gaps from the computation header.
    p, c = pf.personal, cp.personal
    o = out.personal
    o.pan = _prefer(p.pan, c.pan)
    o.first_name = _prefer(p.first_name, c.first_name)
    o.middle_name = _prefer(p.middle_name, c.middle_name)
    o.surname = _prefer(p.surname, c.surname)
    o.dob = _prefer(p.dob, c.dob)
    o.aadhaar = _prefer(p.aadhaar, c.aadhaar)
    o.father_name = _prefer(p.father_name, c.father_name)
    o.status = _prefer(p.status, c.status) or "I"
    o.residential_status = _prefer(p.residential_status, c.residential_status) or "RES"
    o.mobile = _prefer(p.mobile, c.mobile)
    o.email = _prefer(p.email, c.email)
    o.bank_accounts = _prefer(p.bank_accounts, c.bank_accounts)
    pa, ca, oa = p.address, c.address, o.address
    oa.residence_no = _prefer(pa.residence_no, ca.residence_no)
    oa.residence_name = _prefer(pa.residence_name, ca.residence_name)
    oa.road_street = _prefer(pa.road_street, ca.road_street)
    oa.locality = _prefer(pa.locality, ca.locality)
    oa.city = _prefer(pa.city, ca.city)
    oa.state_code = _prefer(pa.state_code, ca.state_code)
    oa.country_code = _prefer(pa.country_code, ca.country_code) or "91"
    oa.pincode = _prefer(pa.pincode, ca.pincode)


def _merge_filing_flags(pf, out) -> None:
    f, o = pf.filing, out.filing
    o.seventh_proviso_139 = _prefer(o.seventh_proviso_139, f.seventh_proviso_139) or "N"
    if f.held_unlisted_shares and f.held_unlisted_shares != "N":
        o.held_unlisted_shares = f.held_unlisted_shares
    if f.is_director and f.is_director != "N":
        o.is_director = f.is_director


def _merge_salary(pf, cp, out) -> None:
    """Computation amounts win; prefill supplies employer identity, address, exempt breakup."""
    if cp.salary.sources:
        out.salary = cp.salary
        for i, cs in enumerate(out.salary.sources):
            ps = pf.salary.sources[i] if i < len(pf.salary.sources) else None
            if not ps:
                continue
            cs.employer_name = _prefer(cs.employer_name, ps.employer_name)
            cs.employer_tan = _prefer(cs.employer_tan, ps.employer_tan)
            cs.employer_type = _prefer(cs.employer_type, ps.employer_type)
            cs.perquisites = _prefer(cs.perquisites, ps.perquisites)
            cs.profits_in_lieu = _prefer(cs.profits_in_lieu, ps.profits_in_lieu)
            if not cs.employer_address.city:
                cs.employer_address = ps.employer_address
            if not cs.exempt_allowances:
                cs.exempt_allowances = ps.exempt_allowances
        out.salary.standard_deduction_16ia = _prefer(
            out.salary.standard_deduction_16ia, pf.salary.standard_deduction_16ia)
        out.salary.professional_tax_16iii = _prefer(
            out.salary.professional_tax_16iii, pf.salary.professional_tax_16iii)
        out.salary.entertainment_16ii = _prefer(
            out.salary.entertainment_16ii, pf.salary.entertainment_16ii)
    elif pf.salary.sources:
        out.salary = pf.salary
        out.warnings.append("Salary taken from prefill (computation had no salary head)")
    else:
        out.salary = Salary()


def _merge_house(pf, cp, out) -> None:
    out.house_properties = _prefer(cp.house_properties, pf.house_properties)


def _merge_other_sources(pf, cp, out) -> None:
    co, po, o = cp.other_sources, pf.other_sources, out.other_sources
    comp_total = (co.savings_bank_interest + co.term_deposit_interest
                  + co.income_tax_refund_interest + co.dividend + co.family_pension + co.other)
    if comp_total:
        # The firm's computation is the authoritative OS figure — take it wholesale rather than
        # adding prefill components (the computation may lump interest into `other`, so adding
        # the prefill SB/FD split on top would double-count).
        o.savings_bank_interest = co.savings_bank_interest
        o.term_deposit_interest = co.term_deposit_interest
        o.income_tax_refund_interest = co.income_tax_refund_interest
        o.dividend = co.dividend
        o.family_pension = co.family_pension
        o.other = co.other
    else:
        o.savings_bank_interest = po.savings_bank_interest
        o.term_deposit_interest = po.term_deposit_interest
        o.income_tax_refund_interest = po.income_tax_refund_interest
        o.dividend = po.dividend
        o.family_pension = po.family_pension
        o.other = po.other
    o.breakdown = co.breakdown + po.breakdown


def _merge_business(pf, cp, out) -> None:
    out.business_income = _prefer(cp.business_income, pf.business_income)
    out.presumptive = _prefer(cp.presumptive, pf.presumptive)
    out.regular_business = _prefer(cp.regular_business, pf.regular_business)


def _merge_deductions(pf, cp, out) -> None:
    # union; the computation's figure wins for a section claimed in both.
    for sec, amt in pf.deductions.items.items():
        out.deductions.items[sec] = amt
    for sec, amt in cp.deductions.items.items():
        out.deductions.items[sec] = amt


def _merge_taxes_paid(pf, cp, out) -> None:
    # 26AS prefill is authoritative for TDS + challans; fall back to whatever the firm typed.
    out.taxes_paid.tds = _prefer(pf.taxes_paid.tds, cp.taxes_paid.tds)
    out.taxes_paid.challans = _prefer(pf.taxes_paid.challans, cp.taxes_paid.challans)
    out.taxes_paid.tcs = _prefer(pf.taxes_paid.tcs, cp.taxes_paid.tcs)


def _merge_tax_summary(cp, out) -> None:
    out.tax_summary = cp.tax_summary   # firm-computed totals drive Part B-TTI


def _merge_disclosures(pf, cp, out) -> None:
    # AL: computation's dedicated tab beats prefill last-year seed (FA upload handled later).
    out.schedule_al = _prefer(cp.schedule_al, pf.schedule_al)
    out.schedule_fa = _prefer(cp.schedule_fa, pf.schedule_fa)
