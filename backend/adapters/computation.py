"""ComputationAdapter: firm's free-form 'Computation' sheet -> Canonical IR.

Best-effort for legacy free-form files (low-confidence lines surface on the review
screen); becomes near-deterministic once the standardised template (explicit codes) is
adopted. Trusts the firm's tax totals (GTI / total income / tax) rather than recomputing.

The main computation sheet is parsed line-by-line with a section-head state machine.
Structured Other-Sources supporting sheets (IFOS / Interest / bank-summary) are read
afterwards to recover the savings/deposit/dividend split when the main sheet only carries
a lump — see ``_read_supporting_os``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from ..core import sheets, xlsx_reader
from ..core.ir import (
    Challan, ExemptAllowance, HouseProperty, LineItem, MapStatus, PersonalInfo,
    Regime, SalarySource, TaxDeducted, TaxFacts,
)
from ..core.jsonutil import PAN_ANY
from . import mapping_codes as mc

_DATE_RE = re.compile(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})")

# Heads a numbered line's own label may (re)establish for the rows that follow it.
_STRONG_HEADS = {"TDS", "TAXPAID", "OTHER_SOURCES", "CHAPTER_VIA", "SALARY",
                 "HOUSE_PROPERTY", "GTI", "TAXABLE_INCOME"}


def _to_iso_date(s: str) -> Optional[str]:
    m = _DATE_RE.search(s)
    if not m:
        return None
    d, mo, y = m.groups()
    y = ("20" + y) if len(y) == 2 else y
    try:
        return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
    except ValueError:
        return None


class ComputationAdapter:
    def __init__(self, regime: Regime = Regime.NEW):
        self.regime = regime

    # -- public ------------------------------------------------------------------
    def parse(self, path: str | Path, facts: Optional[TaxFacts] = None) -> TaxFacts:
        facts = facts or TaxFacts()
        facts.filing.regime = self.regime
        sheet_name = sheets.pick_main_sheet(path)
        sheet = xlsx_reader.load_sheet(path, sheet_name)

        self._parse_header(sheet, facts)
        new_col, old_col = self._detect_regime_columns(sheet)
        regime_col = new_col if self.regime == Regime.NEW else old_col
        # Value columns end at the regime-total columns; slab-rate tables sit to their
        # right. Cap there (default H) so detail amounts in columns I-L are not dropped.
        col_limit = max([_col_index(c) for c in (new_col, old_col) if c] + [8])

        # working accumulators
        cur_salary: Optional[SalarySource] = None
        cur_hp: Optional[HouseProperty] = None
        head: Optional[str] = None
        pending_os_kind: Optional[str] = None    # sub-context: which interest type follows
        pending_ded_section: Optional[str] = None  # Chapter VI-A section named on a line above
        os_total_hint = 0.0                      # firm's stated Other-Sources head total

        for row in sheet.rows:
            label = _label(row)
            nums = row.numbers()

            if _is_header(row):
                head = mc.detect_head_text(_header_text(row)) or head
                pending_os_kind = None
                pending_ded_section = None
                continue

            if not nums:
                # a no-amount line can (a) re-establish the head context, (b) set the
                # Other-Sources interest sub-context, or (c) name a Chapter VI-A section
                # whose amount lands on the row(s) below it ("U/s 80C" then "PPF ... 150000").
                if label:
                    h = mc.detect_head_text(label)
                    if h in _STRONG_HEADS:
                        head = h
                    kind = _os_kind(label)
                    if kind:
                        pending_os_kind = kind
                    sec = mc.ded_section(label)
                    if sec:
                        head = "CHAPTER_VIA"
                        pending_ded_section = sec
                continue

            if not label or _looks_like_name_only(label):
                continue

            # the line's own label can name a head (totals like GTI / Taxable income);
            # persist a strong head signal so following bare rows inherit it
            label_head = mc.detect_head_text(label)
            if label_head in _STRONG_HEADS:
                head = label_head
                if label_head != "CHAPTER_VIA":
                    pending_ded_section = None   # left the deductions block
            # a line naming a Chapter VI-A section puts us in the deductions block and pins
            # the section for any bare amount rows beneath it
            sec_here = mc.ded_section(label)
            if sec_here:
                head = "CHAPTER_VIA"
                pending_ded_section = sec_here
            row_head = label_head or head

            # section sub-totals (e.g. "Income from Other Sources" with the head total on
            # the same row) must set context but not be double-counted as a detail value.
            # Keep the figure as a sanity bound for the supporting-sheet recovery below.
            if _is_os_total(label) and row_head == "OTHER_SOURCES":
                amt = self._pick_amount(row, row_head, regime_col, col_limit)
                if amt:
                    os_total_hint = max(os_total_hint, amt)
                continue

            # exempt income shown gross then netted out (OS: PPF/NRE/"Less: Exempt u/s 10";
            # Business: partner share "Exempt u/s 10(2A)") — don't add the gross.
            if row_head in ("OTHER_SOURCES", "BUSINESS") and _is_exempt_os(label):
                continue

            amount = self._pick_amount(row, row_head, regime_col, col_limit)
            if not amount:        # skip zero / None — adds nothing to the IR
                continue
            code = mc.resolve(label, row_head)
            # totals/sub-totals ("Total Income", "Gross Total", "Balance Tax") must never
            # inherit a stale pending context — that turned "Total Income" into 80TTA.
            aggregate = _is_aggregate_line(label)
            if aggregate:
                pending_os_kind = None
                pending_ded_section = None
            # under Other Sources, a bare *institution* line inherits the pending kind
            # (a SB/FD/dividend sub-header above it). Gated to bank-like labels so an
            # unrelated line ("LIC annuity") does not soak up the stale context.
            if (code is None and not aggregate and row_head == "OTHER_SOURCES"
                    and pending_os_kind and sheets.is_bank_label(label)):
                code = mc.by_name(pending_os_kind)
            # a bare bank/institution line under Other Sources with no SB/FD sub-context is
            # still taxable interest — capture as generic OS income rather than dropping it
            if (code is None and not aggregate and row_head == "OTHER_SOURCES"
                    and sheets.is_bank_label(label)):
                code = mc.by_name("OS_OTHER")
            # in the deductions block, a bare amount row inherits the pending section
            if code is None and not aggregate and row_head == "CHAPTER_VIA" and pending_ded_section:
                code = mc.by_name(f"DED_{pending_ded_section}")
            # a named Business line carrying a regime-column net figure (professional
            # receipts, partner remuneration) is business income even without a keyword;
            # exempt partner-share lines (10(2A)) are skipped above by _is_exempt_os.
            if (code is None and not aggregate and row_head == "BUSINESS"
                    and not _is_exempt_os(label) and regime_col and regime_col in row.numbers()):
                code = mc.by_name("BP_NET_PROFIT")
            li = LineItem(
                source=f"{sheet.name}!{_first_col(row)}{row.index}",
                raw_label=label, amount=amount, head=row_head,
            )
            if code is None:
                li.status = MapStatus.UNMAPPED
                li.note = "no code matched"
                facts.add_line(li)
                continue
            li.code = code.code
            li.status = MapStatus.MAPPED
            li.confidence = 0.6 if len(nums) > 1 else 0.85   # multi-number rows are ambiguous
            cur_salary, cur_hp = self._apply(facts, code, amount, label, cur_salary, cur_hp)
            facts.add_line(li)

        if cur_salary and cur_salary not in facts.salary.sources:
            facts.salary.sources.append(cur_salary)
        if cur_hp and cur_hp not in facts.house_properties:
            facts.house_properties.append(cur_hp)

        self._read_supporting_os(path, sheet_name, facts, os_total_hint)

        # Disclosure schedules (ITR-2/3 only): read a dedicated Assets-&-Liabilities or
        # Foreign-Assets tab if the workbook carries one (mostly these come from prefill).
        from .assets import AssetsAdapter
        AssetsAdapter().parse(path, facts)

        # Coverage warnings: any amount in the computation we could not place must surface
        # to the user (better an explicit "not filled" flag than a silently dropped figure).
        for li in facts.line_items:
            if li.status == MapStatus.UNMAPPED and li.amount:
                facts.warnings.append(
                    f"UNMAPPED {li.head or '?'}: '{li.raw_label[:48]}' = {li.amount:.0f}"
                    f" ({li.source}) — review/not filled")
        return facts

    # -- header ------------------------------------------------------------------
    def _parse_header(self, sheet: xlsx_reader.Sheet, facts: TaxFacts) -> None:
        p: PersonalInfo = facts.personal
        for row in sheet.rows[:8]:
            for val in row.cells.values():
                if not isinstance(val, str):
                    continue
                up = val.upper()
                if not p.pan:
                    m = PAN_ANY.search(up)
                    if m:
                        p.pan = m.group(0)
                if "NAME" in up and ":" in val and not p.first_name:
                    name = val.split(":", 1)[1].strip()
                    if name:
                        parts = name.split()
                        p.first_name = parts[0].title()
                        p.surname = parts[-1].title() if len(parts) > 1 else None
                if ("DOB" in up or "DATE OF BIRTH" in up) and not p.dob:
                    p.dob = _to_iso_date(val)

    # -- regime columns ----------------------------------------------------------
    def _detect_regime_columns(self, sheet: xlsx_reader.Sheet) -> tuple[Optional[str], Optional[str]]:
        new_col = old_col = None
        for row in sheet.rows[:12]:
            for col, val in row.cells.items():
                if isinstance(val, str):
                    low = val.lower()
                    if "new" in low and ("rate" in low or "regime" in low or "scheme" in low):
                        new_col = col
                    if "old" in low and ("rate" in low or "regime" in low or "scheme" in low):
                        old_col = col
        return new_col, old_col

    def _pick_amount(self, row, head, regime_col, col_limit=8) -> Optional[float]:
        # ignore far-right scratch columns (slab-rate tables sit right of the regime totals)
        nums = {c: v for c, v in row.numbers().items() if _col_index(c) <= col_limit}
        if not nums:
            return None
        if len(nums) == 1:
            return next(iter(nums.values()))
        # total-style heads: prefer the chosen regime column if present
        if head in {"GTI", "TAXABLE_INCOME", "TAX", "CHAPTER_VIA", "BUSINESS"} and regime_col in nums:
            return nums[regime_col]
        # detail lines: leftmost detail value (skip trailing total columns F/G when D/C/E exist)
        for col in ("C", "D", "E"):
            if col in nums:
                return nums[col]
        return next(iter(nums.values()))

    # -- code -> IR --------------------------------------------------------------
    def _apply(self, facts, code, amount, label, cur_salary, cur_hp):
        c = code.code
        ts = facts.tax_summary

        if c.startswith("SAL_"):
            if cur_salary is None:
                cur_salary = SalarySource()
            if c == "SAL_GROSS":
                cur_salary.gross_salary = amount
            elif c == "SAL_NET" and not cur_salary.gross_salary:
                cur_salary.gross_salary = amount
            elif c == "SAL_PERQ":
                cur_salary.perquisites = amount
            elif c == "SAL_PIL":
                cur_salary.profits_in_lieu = amount
            elif c == "SAL_STD_DED":
                facts.salary.standard_deduction_16ia = amount
            elif c == "SAL_PROF_TAX":
                facts.salary.professional_tax_16iii = amount
            elif c in ("SAL_EXEMPT_10", "SAL_HRA_EXEMPT"):
                sec = "10(13A)" if c == "SAL_HRA_EXEMPT" else _section_from_label(label) or "10(10)"
                cur_salary.exempt_allowances.append(ExemptAllowance(sec, amount))

        elif c.startswith("HP_"):
            # a fresh ALV after the current property already has values starts a new one
            if c == "HP_ALV" and cur_hp is not None and (
                    cur_hp.annual_letable_value or cur_hp.interest_on_borrowed
                    or cur_hp.municipal_tax):
                facts.house_properties.append(cur_hp)
                cur_hp = None
            if cur_hp is None:
                cur_hp = HouseProperty(let_out="L")
            if c == "HP_ALV":
                cur_hp.annual_letable_value = amount
                cur_hp.let_out = "L"
            elif c == "HP_MUNI_TAX":
                cur_hp.municipal_tax = amount
            elif c == "HP_INT_BORROW":
                cur_hp.interest_on_borrowed = amount

        elif c.startswith("BP_"):
            # net B&P figures (presumptive @50%, partner remuneration/interest, net profit)
            # accumulate to the head total; exempt partner share (10(2A)) is left unmapped.
            facts.business_income += amount

        elif c == "OS_SB_INT":
            facts.other_sources.savings_bank_interest += amount
        elif c == "OS_FD_INT":
            facts.other_sources.term_deposit_interest += amount
        elif c == "OS_DIVIDEND":
            facts.other_sources.dividend += amount
        elif c == "OS_REFUND_INT":
            facts.other_sources.income_tax_refund_interest += amount
        elif c == "OS_FAMILY_PENSION":
            facts.other_sources.family_pension += amount
        elif c == "OS_OTHER":
            facts.other_sources.other += amount

        elif c.startswith("DED_"):
            facts.deductions.set(c[4:], amount)
        elif c == "TAX_TOTAL_DED":
            ts.total_deductions = amount

        elif c == "TDS_SAL":
            facts.taxes_paid.tds.append(TaxDeducted(
                deductor_name=label[:60], tax_claimed=amount, is_salary=True, head="SAL"))
        elif c == "TDS_OTHER":
            facts.taxes_paid.tds.append(TaxDeducted(
                deductor_name=label[:60], tax_claimed=amount, is_salary=False, head="OS"))
        elif c == "ADV_TAX":
            facts.taxes_paid.challans.append(Challan(amount=amount, kind="ADV",
                                                     date=_to_iso_date(label)))
        elif c == "SAT":
            facts.taxes_paid.challans.append(Challan(amount=amount, kind="SAT",
                                                     date=_to_iso_date(label)))

        elif c == "TAX_GTI":
            ts.gross_total_income = amount
        elif c == "TAX_TOTAL_INCOME":
            ts.total_income = amount

        return cur_salary, cur_hp

    # -- supporting Other-Sources sheets -----------------------------------------
    def _read_supporting_os(self, path, main_name, facts, os_total_hint=0.0) -> None:
        """Recover the SB / FD / dividend split from structured OS supporting sheets.

        Only fills components the main sheet left empty. If the main sheet lumped the
        whole of Other Sources into ``other`` and a supporting sheet provides a split
        that reconciles to that lump, the lump is replaced by the split.
        """
        os = facts.other_sources
        agg = {"sb": 0.0, "fd": 0.0, "div": 0.0, "refund": 0.0}
        found = False
        for name, cat in sheets.supporting_os_sheets(path, main_name):
            try:
                sh = xlsx_reader.load_sheet(path, name)
            except Exception:
                continue
            bd = _os_breakdown(sh, cat)
            if any(bd.values()):
                found = True
                for k in agg:
                    agg[k] += bd[k]
        if not found:
            return

        # Sanity bound: a recovered component cannot exceed the firm's stated OS head total.
        if os_total_hint:
            for k in agg:
                if agg[k] > os_total_hint * 1.05:
                    agg[k] = 0.0

        split_total = agg["sb"] + agg["fd"] + agg["div"] + agg["refund"]
        main_total = (os.savings_bank_interest + os.term_deposit_interest + os.dividend
                      + os.income_tax_refund_interest + os.other)
        # main lumped everything into `other` and the split reconciles -> replace the lump
        if (os.other and not os.savings_bank_interest and not os.term_deposit_interest
                and split_total and abs(split_total - os.other) <= max(2.0, os.other * 0.02)):
            os.other = 0.0
            os.savings_bank_interest = agg["sb"]
            os.term_deposit_interest = agg["fd"]
            os.dividend = os.dividend or agg["div"]
            os.income_tax_refund_interest = os.income_tax_refund_interest or agg["refund"]
            facts.warnings.append(f"OS split recovered from supporting sheet(s) (={split_total:.0f})")
            return
        # otherwise only fill genuinely-empty components (avoid double counting)
        if not os.savings_bank_interest and agg["sb"]:
            os.savings_bank_interest = agg["sb"]
            facts.warnings.append(f"SB interest recovered from supporting sheet (={agg['sb']:.0f})")
        if not os.term_deposit_interest and agg["fd"]:
            os.term_deposit_interest = agg["fd"]
        if not os.dividend and agg["div"]:
            os.dividend = agg["div"]
        if not os.income_tax_refund_interest and agg["refund"]:
            os.income_tax_refund_interest = agg["refund"]


# -- supporting-sheet Other-Sources breakdown ------------------------------------
def _os_breakdown(sheet: xlsx_reader.Sheet, cat: str) -> dict:
    """Walk a structured OS supporting sheet -> {sb, fd, div, refund}.

    Conservative on purpose: only an explicit sub-section "Total" row whose sub-context is
    a *known* kind contributes a figure. Per-transaction detail rows are never summed —
    that fallback produced garbage on the firm's free-form working sheets. So a dividend
    sheet contributes only via its "Total" row; an IFOS sheet contributes its
    savings/deposit/dividend sub-totals; an unlabelled interest tab contributes nothing.
    """
    out = {"sb": 0.0, "fd": 0.0, "div": 0.0, "refund": 0.0}
    KIND_KEY = {"OS_SB_INT": "sb", "OS_FD_INT": "fd", "OS_DIVIDEND": "div",
                "OS_REFUND_INT": "refund"}
    kind = "OS_DIVIDEND" if cat == sheets.OS_DIV else None

    for row in sheet.rows:
        label = _label(row)
        nums = {c: v for c, v in row.numbers().items() if _col_index(c) <= 12}
        if not nums:
            if label:
                k = _os_kind(label)
                if k:
                    kind = k
            continue
        if not label:
            continue
        low = label.lower()
        k = _os_kind(label)          # a labelled detail/total row can name its own kind
        if k:
            kind = k
        if "total" in low and kind in KIND_KEY:
            out[KIND_KEY[kind]] += _rightmost_taken(nums)
    return out


def _rightmost_taken(nums: dict) -> float:
    """For a 'Total' row, take the largest figure (the 'Taken for computation' value;
    trailing TIS/26AS/difference columns are typically smaller or zero)."""
    return max(nums.values(), key=abs) if nums else 0.0


# -- helpers ----------------------------------------------------------------------
_NOISE_TOKENS = {"rs", "rs.", "or", "n", "particulars", "amount", "s.no", "sno",
                 "s no", "no", "less", "add", ":"}
# Pure serial markers that sit in a leading column ("(i)", "(iii)", "(a)", "1.", "2)") and
# shadow the real description in the next cell — never a meaningful label.
_SERIAL_RE = re.compile(r"^\(?(?:[ivxlcdm]{1,6}|[a-z]|\d{1,3})\)?[.)]?$", re.IGNORECASE)


def _label(row) -> str:
    """First meaningful string cell — skips stray bullets, serial markers, 'Rs.' etc."""
    for _, val in row.cells.items():
        if isinstance(val, str):
            s = val.strip()
            if not s:
                continue
            if s.lower() in _NOISE_TOKENS:
                continue
            if len(s) == 1 and s.isalpha():
                continue
            if _SERIAL_RE.match(s):
                continue
            return s
    return ""


def _header_text(row) -> str:
    """All string cells joined, with stray single-letter bullets dropped (for head match)."""
    parts = []
    for val in row.cells.values():
        if isinstance(val, str):
            s = val.strip()
            if s and not (len(s) == 1 and s.isalpha()):
                parts.append(s)
    return " ".join(parts)


def _is_header(row) -> bool:
    if row.numbers():
        return False
    txt = _header_text(row)
    if not txt or len(txt) < 4:
        return False
    if mc.detect_head_text(txt) is not None:
        return True
    letters = [c for c in txt if c.isalpha()]
    if not letters:
        return False
    upper = sum(c.isupper() for c in letters) / len(letters)
    return upper > 0.7


def _first_col(row) -> str:
    return next(iter(row.cells.keys()), "A")


def _col_index(letter: str) -> int:
    idx = 0
    for ch in letter:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _looks_like_name_only(label: str) -> bool:
    return label.lower() in {"rs", "rs.", "or", "particulars", "amount"}


_AGG_PHRASES = ("total income", "gross total", "taxable", "adjusted total", "net total",
                "total deduction", "rounded off", "tax payable", "total tax", "balance tax",
                "refund", "gross total income")


def _is_aggregate_line(label: str) -> bool:
    """A roll-up / total / tax line — not a detail that should inherit a pending context."""
    low = " ".join(label.lower().split())
    if low in {"total", "totals", "total :", "grand total"}:
        return True
    return any(k in low for k in _AGG_PHRASES)


def _is_exempt_os(label: str) -> bool:
    """An Other-Sources line that is exempt income (excluded from taxable OS)."""
    low = " ".join(label.lower().split())
    if "exempt" in low:
        return True
    if "ppf" in low or "provident fund" in low or "public provident" in low:
        return True
    # NRE / agricultural / specified exempt interest sections
    return any(k in low for k in ("10(11)", "10(12)", "10(15)", "10(4)", "10 (11)",
                                  "10 (15)", "nre account", "nre a/c"))


def _is_os_total(label: str) -> bool:
    """A line that states the Other-Sources head total (would double-count detail)."""
    low = " ".join(label.lower().split())
    return ("income from other source" in low or "total other source" in low
            or "total income from other" in low or "income under special rate" in low)


def _os_kind(label: str) -> Optional[str]:
    """Other-Sources interest sub-context a line establishes for the rows that follow it.

    Robust to common firm spellings/typos ("SB Inerest", "savings a/c", "time deposit").
    """
    low = " ".join(label.lower().split())
    if "dividend" in low:
        return "OS_DIVIDEND"
    if "refund" in low or "244a" in low or "244 a" in low:
        return "OS_REFUND_INT"
    if any(k in low for k in (
            "fixed deposit", "term deposit", "time deposit", "recurring deposit",
            "fd interest", "interest on fd", "interest on deposit", "deposit interest",
            "rd interest", "interest on time", "interest from deposit",
            "interest on fixed", "interest on term", "interest on rd")):
        return "OS_FD_INT"
    if any(k in low for k in (
            "saving", "sb interest", "sb inerest", "s/b", "sb a/c", "savings a/c",
            "interest from saving", "sb int", "interest on saving")):
        return "OS_SB_INT"
    # generic: an "sb"/"s.b" token next to an interest-ish word (covers misspellings)
    toks = low.replace(":", " ").replace("-", " ").replace(".", " ").split()
    if ("sb" in toks or "s b" in low) and ("interest" in low or "inerest" in low):
        return "OS_SB_INT"
    return None


_SEC_RE = re.compile(r"10\(\d+[A-Za-z]*\)")


def _section_from_label(label: str) -> Optional[str]:
    m = _SEC_RE.search(label.replace(" ", ""))
    return m.group(0) if m else None
