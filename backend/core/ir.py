"""Canonical Intermediate Representation (IR) — the source/target-agnostic "tax facts".

Adapters (Prefill JSON, Computation Excel, A&L sheet, FA sheet) populate this; form
emitters (ITR-1/2/3/4) consume it. Keeping a single IR is the spine of the design: one
Excel line fans out to many JSON fields *at emit time*, not at parse time.

Money is carried as float and rounded to int only when emitting JSON.
``line_items`` is the provenance/audit trail that powers the review-and-confirm screen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Regime(str, Enum):
    OLD = "OLD"   # opted out of 115BAC -> OptOutNewTaxRegime = "Y"
    NEW = "NEW"   # default 115BAC      -> OptOutNewTaxRegime = "N"


class MapStatus(str, Enum):
    MAPPED = "mapped"
    UNMAPPED = "unmapped"      # parsed a value but no target -> needs review
    IGNORED = "ignored"        # header / narration / sub-total, intentionally skipped


@dataclass
class LineItem:
    """One parsed source line, with where it came from and where it is headed."""

    source: str                       # e.g. "Computation!B19" or "prefill.form26as.tdsOnSal[0]"
    raw_label: str
    amount: Optional[float] = None
    head: Optional[str] = None        # income head / section context at parse time
    code: Optional[str] = None        # resolved mapping code (controlled vocab), if any
    target_paths: list[str] = field(default_factory=list)
    status: MapStatus = MapStatus.UNMAPPED
    confidence: float = 0.0           # 0..1; <1 surfaces on review screen
    note: Optional[str] = None


@dataclass
class Address:
    residence_no: Optional[str] = None
    residence_name: Optional[str] = None
    road_street: Optional[str] = None
    locality: Optional[str] = None
    city: Optional[str] = None
    state_code: Optional[str] = None  # schema enum (e.g. "19")
    country_code: str = "91"
    pincode: Optional[int] = None


@dataclass
class BankAccount:
    ifsc: Optional[str] = None
    bank_name: Optional[str] = None
    account_no: Optional[str] = None
    account_type: Optional[str] = None   # "SB" / "CA" ...
    use_for_refund: bool = False


@dataclass
class PersonalInfo:
    pan: Optional[str] = None
    first_name: Optional[str] = None
    middle_name: Optional[str] = None
    surname: Optional[str] = None
    dob: Optional[str] = None            # YYYY-MM-DD
    aadhaar: Optional[str] = None
    status: str = "I"                    # I=Individual, H=HUF
    father_name: Optional[str] = None
    residential_status: str = "RES"
    address: Address = field(default_factory=Address)
    mobile: Optional[str] = None
    email: Optional[str] = None
    bank_accounts: list[BankAccount] = field(default_factory=list)


@dataclass
class FilingStatus:
    regime: Regime = Regime.NEW
    return_section: Optional[str] = None      # e.g. "11" (139(1))
    filing_due_date: Optional[str] = None
    seventh_proviso_139: Optional[str] = None
    held_unlisted_shares: str = "N"
    is_director: str = "N"
    portuguese_cc_5a: str = "N"
    fii_fpi: str = "N"


@dataclass
class ExemptAllowance:
    section: str        # e.g. "10(10)", "10(10AA)", "10(13A)"
    amount: float


@dataclass
class SalarySource:
    employer_name: Optional[str] = None
    employer_tan: Optional[str] = None
    employer_type: str = "OTH"           # PEPSUEMP/GOVT/PSU/OTH/PENSIONERS
    gross_salary: float = 0.0
    perquisites: float = 0.0
    profits_in_lieu: float = 0.0
    exempt_allowances: list[ExemptAllowance] = field(default_factory=list)
    employer_address: Address = field(default_factory=Address)


@dataclass
class Salary:
    sources: list[SalarySource] = field(default_factory=list)
    standard_deduction_16ia: float = 0.0
    entertainment_16ii: float = 0.0
    professional_tax_16iii: float = 0.0


@dataclass
class HouseProperty:
    let_out: str = "S"                   # "L" let-out, "S" self-occupied, "D" deemed let-out
    address: Address = field(default_factory=Address)
    co_owned: str = "NO"
    owner_share_pct: float = 100.0
    annual_letable_value: float = 0.0    # rent received / receivable
    municipal_tax: float = 0.0
    interest_on_borrowed: float = 0.0
    tenant_name: Optional[str] = None
    tenant_pan: Optional[str] = None
    owner_type: str = "SE"               # SE self, CO co-owner


@dataclass
class OtherSources:
    savings_bank_interest: float = 0.0
    term_deposit_interest: float = 0.0
    income_tax_refund_interest: float = 0.0
    dividend: float = 0.0
    family_pension: float = 0.0
    other: float = 0.0
    breakdown: list[LineItem] = field(default_factory=list)   # per-bank detail (audit)


@dataclass
class PresumptiveBusiness:
    section: str                          # "44AD" / "44ADA" / "44AE"
    nature_code: Optional[str] = None
    turnover_bank: float = 0.0            # 44AD digital receipts
    turnover_cash: float = 0.0            # 44AD cash receipts
    gross_receipts: float = 0.0           # 44ADA receipts
    presumptive_income: float = 0.0


@dataclass
class RegularBusiness:
    """ITR-3 regular books: minimal P&L / BS summary captured from the Excel."""

    net_profit: float = 0.0
    nature_code: Optional[str] = None
    pl_summary: dict = field(default_factory=dict)   # gross receipts, expenses, net profit ...
    bs_summary: dict = field(default_factory=dict)   # capital, loans, assets ...


@dataclass
class TaxDeducted:
    deductor_name: Optional[str] = None
    tan: Optional[str] = None
    section: Optional[str] = None
    gross_amount: float = 0.0
    tax_claimed: float = 0.0
    head: Optional[str] = None            # "SAL"/"OS"/"BP"/"HP"
    is_salary: bool = False


@dataclass
class Challan:
    bsr_code: Optional[str] = None
    date: Optional[str] = None
    serial_no: Optional[str] = None
    amount: float = 0.0
    kind: str = "ADV"                     # "ADV" advance tax, "SAT" self-assessment


@dataclass
class TaxesPaid:
    tds: list[TaxDeducted] = field(default_factory=list)
    tcs: list[dict] = field(default_factory=list)
    challans: list[Challan] = field(default_factory=list)


@dataclass
class Deductions:
    """Chapter VI-A: section code -> claimed amount (gross, pre-cap)."""

    items: dict[str, float] = field(default_factory=dict)

    def set(self, section: str, amount: float) -> None:
        if amount:
            self.items[section] = self.items.get(section, 0.0) + amount


@dataclass
class TaxSummary:
    """Tax figures TAKEN FROM the Excel (firm-computed), used to validate, not recompute."""

    gross_total_income: Optional[float] = None
    total_deductions: Optional[float] = None
    total_income: Optional[float] = None
    tax_on_total_income: Optional[float] = None
    rebate_87a: Optional[float] = None
    surcharge: Optional[float] = None
    cess: Optional[float] = None
    relief_89: Optional[float] = None
    relief_90_91: Optional[float] = None
    interest_234a: Optional[float] = None
    interest_234b: Optional[float] = None
    interest_234c: Optional[float] = None
    total_tax_liability: Optional[float] = None
    refund_or_payable: Optional[float] = None


@dataclass
class TaxFacts:
    """The complete IR for one taxpayer / one return."""

    form: Optional[str] = None            # "ITR1".."ITR4"
    assessment_year: str = "2026-27"
    personal: PersonalInfo = field(default_factory=PersonalInfo)
    filing: FilingStatus = field(default_factory=FilingStatus)
    salary: Salary = field(default_factory=Salary)
    house_properties: list[HouseProperty] = field(default_factory=list)
    other_sources: OtherSources = field(default_factory=OtherSources)
    presumptive: list[PresumptiveBusiness] = field(default_factory=list)
    regular_business: Optional[RegularBusiness] = None
    business_income: float = 0.0          # net taxable B&P income the firm carries to GTI
    deductions: Deductions = field(default_factory=Deductions)
    taxes_paid: TaxesPaid = field(default_factory=TaxesPaid)
    tax_summary: TaxSummary = field(default_factory=TaxSummary)
    schedule_al: dict = field(default_factory=dict)    # raw Sch AL block (from AL sheet)
    schedule_fa: dict = field(default_factory=dict)    # raw Sch FA block (from FA sheet)

    # Provenance / review:
    line_items: list[LineItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add_line(self, item: LineItem) -> None:
        self.line_items.append(item)

    @property
    def unmapped(self) -> list[LineItem]:
        return [li for li in self.line_items if li.status == MapStatus.UNMAPPED]
