"""Sheet selection + classification for the firm's free-form computation workbooks.

The workbooks are heterogeneous. The main computation sheet may be named "Computation",
"IT Computation", "Tax Computation" ...; and a workbook may carry several
computation-like sheets (drafts, prior years, consolidated, "without tax"). Income
*detail* (per-bank interest, dividends, rent) frequently lives on supporting sheets
(IFOS / Interest / Dividend / bank-name / Rent).

Two consumers share this module:
  * ``data_tools.align_corpus`` (the dictionary learner) is *value-anchored* — it only
    records a label->path mapping when an Excel cell value equals a filed-JSON leaf, so
    it is safe to feed it every sheet; collisions are denoised by cross-client support.
  * ``backend.adapters.computation`` (the adapter) is *label-anchored* — it reads totals
    by label, so it only trusts the main sheet plus *structured* Other-Sources sheets
    (IFOS / Interest / bank-summary), where sub-sections end in clean "Total" rows.
"""
from __future__ import annotations

from pathlib import Path

from . import xlsx_reader as xr

# Categories returned by classify().
MAIN = "MAIN"
OS_INT = "OS_INT"        # IFOS / Interest / Interest Workings (savings + deposit detail)
OS_DIV = "OS_DIV"        # Dividend / Dividend Workings
OS_BANK = "OS_BANK"      # "<Bank> Summary" — a clean per-bank interest summary
OS_BANKRAW = "OS_BANKRAW"  # raw bank-statement tab (too noisy to total by label)
HP = "HP"                # Rent / Rental
CG = "CG"                # capital gains (out of scope)
BS_PL = "BS_PL"          # balance sheet / P&L (ITR-3 territory)
OTHER = "OTHER"

# Categories whose totals the adapter is willing to read by label. Deliberately excludes
# OS_BANK: "<Bank> Summary" tabs are bank-statement summaries whose "Total" row is account
# turnover (deposits), not interest — reading them produced large false positives.
ADAPTER_OS = {OS_INT, OS_DIV}

_BANK_TOKENS = (
    "sbi", "hdfc", "icici", "axis", "kotak", "canara", "union bank", "ubi", "karnataka",
    "idfc", "indusind", "pnb", "bank of", "federal", "yes bank", "citi", "hsbc", "rbl",
    "idbi", "post office", "comptroller", "co-op", "co operative", "cooperative",
    "syndicate", "corporation bank", "vijaya", "andhra", "boi", "central bank",
)


def _has(low: str, *subs: str) -> bool:
    return any(s in low for s in subs)


def _is_bank(low: str) -> bool:
    return _has(low, *_BANK_TOKENS)


def is_bank_label(label: str) -> bool:
    """True if a line names a bank / financial institution (a bare interest detail row)."""
    return _is_bank(label.lower())


def classify(name: str) -> str:
    """Classify a sheet by its name into an income-head-ish category."""
    low = name.lower().strip()
    if (_has(low, "capital gain", "stcg", "ltcg", "foreign cg")
            or low in {"cg", "cg summary", "cg working", "cg workings", "ifcg",
                       "capital gains", "coi"}
            or low.startswith("cg ")):
        return CG
    if _has(low, "depreciation", "balance sheet", "p & l", "p&l",
            "profit and loss", "profit & loss", "ifbp", "professional income"):
        return BS_PL
    if _has(low, "rent", "rental"):
        return HP
    if _has(low, "dividend"):
        return OS_DIV
    if _has(low, "ifos", "interest", "other source"):
        return OS_INT
    if _has(low, "bank summary") or (_has(low, "summary") and _is_bank(low)):
        return OS_BANK
    if _is_bank(low):
        return OS_BANKRAW
    if _has(low, "computation", "total income"):
        return MAIN
    return OTHER


# --- main-sheet selection --------------------------------------------------------

def _score_main(sheet: xr.Sheet) -> int:
    """Higher = more likely to be the real, filled computation sheet."""
    score = 0
    numeric_cells = 0
    for row in sheet.rows:
        txt = " ".join(str(v) for v in row.cells.values() if isinstance(v, str)).lower()
        if "gross total income" in txt:
            score += 1000
        if "total income" in txt or "taxable" in txt:
            score += 100
        if _has(txt, "tax payable", "total tax", "tax on total"):
            score += 500
        numeric_cells += len(row.numbers())
    return score + numeric_cells


def pick_main_sheet(path: str | Path) -> str:
    """Choose the best 'main computation' sheet in a workbook.

    Prefer sheets named like a computation; among them pick the one that actually
    carries the computation (Gross Total Income line + most numbers). Falls back to the
    legacy contains-"computation" match, then the first sheet.
    """
    names = xr.sheet_names(path)
    candidates = [n for n in names if classify(n) == MAIN]
    if not candidates:
        return xr.find_sheet(path, "Computation") or (names[0] if names else "")
    if len(candidates) == 1:
        return candidates[0]
    best, best_score = candidates[0], -1
    for n in candidates:
        try:
            sheet = xr.load_sheet(path, n)
        except Exception:
            continue
        s = _score_main(sheet)
        if s > best_score:
            best, best_score = n, s
    return best


def supporting_os_sheets(path: str | Path, main: str) -> list[tuple[str, str]]:
    """(name, category) for structured Other-Sources sheets the adapter may read."""
    out = []
    for n in xr.sheet_names(path):
        if n == main:
            continue
        cat = classify(n)
        if cat in ADAPTER_OS:
            out.append((n, cat))
    return out


def al_fa_sheets(path: str | Path) -> list[tuple[str, str]]:
    """(name, 'AL'|'FA') for dedicated Assets-&-Liabilities / Foreign-Assets disclosure tabs."""
    out = []
    for n in xr.sheet_names(path):
        low = n.lower().strip()
        if "foreign" in low and ("asset" in low or "schedule" in low) or low in ("fa sch", "fa schedule"):
            out.append((n, "FA"))
        elif (("asset" in low and ("liabilit" in low or "a&l" in low or "a & l" in low))
              or low in ("schedule al", "al", "a&l", "a & l")):
            out.append((n, "AL"))
    return out


def learnable_sheets(path: str | Path) -> list[tuple[str, str]]:
    """(name, category) for every sheet the dictionary learner should scan (skip CG)."""
    out = []
    for n in xr.sheet_names(path):
        cat = classify(n)
        if cat == CG:
            continue
        out.append((n, cat))
    return out
