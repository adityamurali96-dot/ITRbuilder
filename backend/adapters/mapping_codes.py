"""Controlled mapping-code vocabulary.

Each code is a stable semantic label for one kind of computation line. The Computation
adapter resolves a free-form Excel line to a code (using head context + keyword rules,
seeded/validated by the learned mapping_dictionary), then writes the value into the IR.
Emitters consume the IR — so the JSON paths a code ultimately feeds live in the emitters,
documented in each code's ``feeds`` note here for traceability.

Resolution is intentionally conservative: a line that does not clearly match a code is
left UNMAPPED and surfaced on the review screen rather than guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

# Income-head context produced by the section-header state machine.
HEADS = {
    "SALARY", "HOUSE_PROPERTY", "BUSINESS", "CAPITAL_GAINS", "OTHER_SOURCES",
    "CHAPTER_VIA", "GTI", "TAXABLE_INCOME", "TAX", "TDS", "TAXPAID", None,
}


@dataclass(frozen=True)
class Code:
    code: str
    head: Optional[str]                 # head context this code belongs to (None = any)
    match: Callable[[str, list[str]], bool]   # (lower_label, tokens) -> bool
    feeds: str = ""                     # human note: which IR field / JSON paths
    priority: int = 0                   # higher wins on ties


def _has(*needles: str) -> Callable[[str, list[str]], bool]:
    return lambda low, toks: all(n in low for n in needles)


def _any(*needles: str) -> Callable[[str, list[str]], bool]:
    return lambda low, toks: any(n in low for n in needles)


def _has_not(needle: str, *forbidden: str) -> Callable[[str, list[str]], bool]:
    return lambda low, toks: needle in low and not any(f in low for f in forbidden)


def _sec(key: str) -> Callable[[str, list[str]], bool]:
    """Whitespace-insensitive substring match for a section code ('80 c' matches '80c')."""
    k = key.replace(" ", "")
    return lambda low, toks: k in low.replace(" ", "")


# Chapter VI-A sections and their label keywords (longest/most-specific resolved first).
DED_SECTIONS = [
    ("80CCD1B", "80ccd(1b)"), ("80CCD2", "80ccd(2)"), ("80CCD1", "80ccd(1)"),
    ("80CCC", "80ccc"), ("80DDB", "80ddb"), ("80EEA", "80eea"), ("80EEB", "80eeb"),
    ("80GGA", "80gga"), ("80GGC", "80ggc"), ("80QQB", "80qqb"), ("80RRB", "80rrb"),
    ("80TTA", "80tta"), ("80TTB", "80ttb"), ("80DD", "80dd"), ("80EE", "80ee"),
    ("80GG", "80gg"), ("80C", "80c"), ("80D", "80d"), ("80E", "80e"), ("80G", "80g"),
    ("80U", "80u"),
]


# Order matters only via priority; resolution scans all and picks highest priority match.
CODES: list[Code] = [
    # ---- Salary ----
    Code("SAL_STD_DED", "SALARY",
         lambda low, toks: "16(ia)" in low.replace(" ", "")
         or ("deduc" in low and "stand" in low),   # tolerate "standerd"/"standars" typos
         "salary.standard_deduction_16ia", priority=8),
    Code("SAL_PROF_TAX", "SALARY", _any("professional tax", "16(iii)"),
         "salary.professional_tax_16iii", priority=8),
    Code("SAL_HRA_EXEMPT", "SALARY", _any("hra", "10(13a)", "house rent allow"),
         "salary exempt 10(13A)", priority=7),
    Code("SAL_EXEMPT_10", "SALARY", _any("exempt", "10(10", "gratuity", "leave encash"),
         "salary.exempt_allowances", priority=6),
    Code("SAL_PERQ", "SALARY", _any("perquisite", "perquisites", "17(2)", "perks"),
         "salary.perquisites (17(2))", priority=7),
    Code("SAL_PIL", "SALARY", _any("profit in lieu", "profits in lieu", "17(3)"),
         "salary.profits_in_lieu (17(3))", priority=7),
    Code("SAL_GROSS", "SALARY", _any("gross salary", "gross sal"),
         "salary gross", priority=5),
    Code("SAL_NET", "SALARY", _any("salary", "pension"),
         "salary net / source (17(1))", priority=2),

    # ---- Business / Profession (net figures the firm carries to GTI) ----
    Code("BP_PRESUMPTIVE", "BUSINESS",
         _any("income as per section 44ad", "44ada @", "44ad @", "44ae @", "@50%", "@ 50%",
              "@8%", "@ 8%", "@6%", "@ 6%", "presumptive income u/s 44", "income u/s 44ad",
              "deemed income u/s 44", "income as per 44ad"),
         "business_income (presumptive net)", priority=9),
    Code("BP_REMUN", "BUSINESS",
         _any("salaries allowed under section 40", "section 40(b)", "40(b)", "u/s 40(b)",
              "remuneration", "partner's salary", "partner salary", "salary from partnership",
              "salary from firm", "salary from the firm"),
         "business_income (partner remuneration)", priority=8),
    Code("BP_PARTNER_INT", "BUSINESS",
         _any("interest from partnership", "interest on capital", "interest from firm",
              "interest from the firm", "interest from partner"),
         "business_income (partner interest)", priority=8),
    Code("BP_NET_PROFIT", "BUSINESS",
         _any("net profit as per", "net profit", "profit as per profit", "profit & loss a",
              "income from business or profession", "income from business/profession",
              "business income", "profit from business"),
         "business_income (net profit)", priority=4),

    # ---- House property ----
    Code("HP_STD_DED_30", "HOUSE_PROPERTY", _any("24(a)", "30%", "30 %", "standard deduction"),
         "HP 30% deduction (derived)", priority=9),
    Code("HP_INT_BORROW", "HOUSE_PROPERTY", _any("24(b)", "interest on borrow", "housing loan",
                                                 "home loan", "interest on loan"),
         "houseProperty.interest_on_borrowed", priority=9),
    Code("HP_MUNI_TAX", "HOUSE_PROPERTY", _any("municipal", "property tax", "local tax",
                                               "house tax", "corporation tax", "bbmp", "muncipal"),
         "houseProperty.municipal_tax", priority=8),
    # "Net Annual Value" / "Income from HP" are derived totals — must beat HP_ALV so the
    # greedy "annual value" substring below does not capture them as gross rent.
    Code("HP_NET", "HOUSE_PROPERTY",
         _any("income from house", "net annual", "nav", "income of hp",
              "income chargeable", "annual lettable value of the prop"),
         "HP net (derived, not mapped)", priority=7),
    Code("HP_ALV", "HOUSE_PROPERTY", _any("rent received", "rental", "gross annual",
                                          "annual value", "annual letable", "annual lettable",
                                          "let out", "rent"),
         "houseProperty.annual_letable_value", priority=6),

    # ---- Other sources ----
    Code("OS_REFUND_INT", "OTHER_SOURCES", _any("refund", "income tax refund", "244a", "244 a"),
         "other_sources.income_tax_refund_interest", priority=9),
    Code("OS_FD_INT", "OTHER_SOURCES", _any(
            "fd interest", "fixed deposit", "term deposit", "time deposit",
            "recurring deposit", "rd interest", "deposit interest", "interest on fd",
            "interest on deposit", "interest on time", "interest on term",
            "interest on fixed", "interest from deposit"),
         "other_sources.term_deposit_interest", priority=8),
    Code("OS_SB_INT", "OTHER_SOURCES", _any(
            "saving bank", "savings bank", "savings account", "savings a/c", "saving a/c",
            "sb interest", "sb inerest", "sb a/c", "sb account", "interest from saving",
            "interest on saving"),
         "other_sources.savings_bank_interest", priority=8),
    Code("OS_DIVIDEND", "OTHER_SOURCES", _any("dividend"),
         "other_sources.dividend", priority=8),
    Code("OS_FAMILY_PENSION", "OTHER_SOURCES", _any("family pension"),
         "other_sources.family_pension", priority=9),
    Code("OS_OTHER", "OTHER_SOURCES", _any("interest", "other source", "commission",
                                           "misc", "annuity", "accrued", "pension"),
         "other_sources.other", priority=3),

    # ---- Chapter VI-A deductions ----
    # head=None: a line naming a section ("80C", "80TTB", ...) is unambiguously a Chapter
    # VI-A deduction whatever the section state machine thinks. Matched whitespace-insensitive
    # ("80 c" == "80c") and prioritised by key length so "80ccc"/"80ccd(2)" beat "80c".
    *[
        Code(f"DED_{sec}", None, _sec(key), f"deductions[{sec}]",
             priority=50 + len(key.replace(" ", "")))
        for sec, key in DED_SECTIONS
    ],

    # ---- TDS / taxes paid ----
    Code("TDS_SAL", "TDS", _any("tds on salary", " 192", "salary tds"),
         "taxes_paid.tds (salary)", priority=6),
    Code("TDS_OTHER", "TDS",
         lambda low, toks: not any(x in low for x in (
             "balance", "payable", "refund", "total tax", "interest", "surcharge",
             "cess", "rounded", "adjusted", "net tax", "as per 26as")),
         "taxes_paid.tds (non-salary deductor line)", priority=2),
    Code("ADV_TAX", "TAXPAID", _any("advance tax"),
         "taxes_paid.challans (ADV)", priority=8),
    Code("SAT", "TAXPAID", _any("self assessment", "self-assessment"),
         "taxes_paid.challans (SAT)", priority=8),

    # ---- Tax summary (trust firm figures) ----
    Code("TAX_GTI", "GTI", _any("gross total income"),
         "tax_summary.gross_total_income", priority=9),
    Code("TAX_TOTAL_INCOME", "TAXABLE_INCOME",
         _any("taxable total income", "total income", "adjusted total", "taxable income",
              "net taxable", "taxable total", "net total income"),
         "tax_summary.total_income", priority=8),
    Code("TAX_TOTAL_DED", "CHAPTER_VIA", _any("total deduction", "chapter via", "chapter vi-a"),
         "tax_summary.total_deductions", priority=5),
]


_HEAD_PATTERNS = [
    ("SALARY", ["salary", "salaries"]),   # NOT "pension": LIC/annuity pension is Other Sources
    ("HOUSE_PROPERTY", ["house property"]),
    ("BUSINESS", ["business", "profession", "44ad", "44ada", "44ae", "presumptive"]),
    ("CAPITAL_GAINS", ["capital gain"]),
    ("OTHER_SOURCES", ["other sources", "other source"]),
    ("CHAPTER_VIA", ["chapter vi", "deduction under chapter", "deductions under chapter",
                     "deduction u/c", "deductions u/c", "u/c.vi", "u/c vi",
                     "deduction under chapter vi"]),
    ("GTI", ["gross total income"]),
    ("TAXABLE_INCOME", ["taxable total income", "taxable income", "adjusted total income",
                        "net total income", "net taxable income", "adjusted total",
                        "total income"]),
    ("TAX", ["tax at normal", "tax on", "special rate", "surcharge", "cess"]),
    ("TDS", ["tds as per", "less:tds", "less: tds", "tax deducted", "tds"]),
    ("TAXPAID", ["self assessment", "advance tax", "tax payable", "refund"]),
]


_BY_NAME = {c.code: c for c in CODES}


def by_name(code: str) -> Optional[Code]:
    return _BY_NAME.get(code)


def ded_section(label: str) -> Optional[str]:
    """Return the Chapter VI-A section code a label names (e.g. 'U/s 80C ...' -> '80C')."""
    low = label.replace(" ", "").lower()
    for sec, key in DED_SECTIONS:
        if key.replace(" ", "") in low:
            return sec
    return None


def detect_head_text(label: str) -> Optional[str]:
    """Map a section-header line to a canonical income head, or None."""
    low = " ".join(label.lower().split())   # collapse runs of whitespace
    # Partner remuneration / interest / share from a firm is Business income even though it
    # says "Salaries" / "Income" — classify before the generic Salary keyword can grab it.
    if any(k in low for k in ("40(b)", "section 40(b)", "allowed under section 40",
                              "from partnership", "from the firm", "from partner firm")):
        return "BUSINESS"
    for head, keys in _HEAD_PATTERNS:
        if any(k in low for k in keys):
            return head
    return None


def resolve(label: str, head: Optional[str]) -> Optional[Code]:
    """Return the best-matching Code for a line, given the current head context."""
    low = " ".join(label.lower().split())   # collapse runs of whitespace
    toks = low.replace(":", " ").split()
    best: Optional[Code] = None
    for c in CODES:
        if c.head is not None and c.head != head:
            continue
        try:
            if c.match(low, toks):
                if best is None or c.priority > best.priority:
                    best = c
        except Exception:
            continue
    return best
