"""AssetsAdapter: Assets-&-Liabilities / Foreign-Assets workbooks -> IR disclosure blocks.

Schedule AL (income > ₹50L) and Schedule FA (resident foreign assets) appear only in ITR-2
and ITR-3, and are *disclosures*, not income — they reconcile to no income total. Sources:
either a dedicated tab inside the computation workbook, a standalone AL/FA workbook the user
uploads, or last year's prefill (seed).

Schedule AL is read with a keyword + section-context classifier into the 8 ``MovableAsset``
buckets + ``ImmovableDetails`` + liability; anything it cannot place becomes a warning
(the firm's "fill it or flag it" rule). Schedule FA is **detect-and-warn only**: per-holding
country-code (a 249-value enum), acquisition dates and peak/closing balances are not reliably
derivable from the firm's heterogeneous free-form FA files (xls / pdf / multi-annex), and
guessing produces schema-invalid output — so FA is flagged for manual completion in Winman.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..core import sheets, xlsx_reader
from ..core.ir import TaxFacts
from .computation import _col_index, _label

# Movable-asset bucket -> label keywords (schema: ScheduleAL.MovableAsset.*).
_AL_MOVABLE = [
    ("DepositsInBank", ("bank", "deposit", "fixed deposit", " fd", "fd ", "savings",
                        "balances with bank", "current a/c", "recurring", "mod ", "savings a/c")),
    ("SharesAndSecurities", ("share", "securit", "mutual fund", " mf", "mf ", "equity", "bond",
                             "debenture", "stock", "demat", "nps", "ppf", "provident fund",
                             "investment", "sgb", "gold bond", "units", "etf", "kvp", "nsc")),
    ("InsurancePolicies", ("insurance", "lic", "ulip", "policy", "life cover", "endowment")),
    ("JewelleryBullionEtc", ("jewell", "gold", "silver", "bullion", "ornament", "diamond")),
    ("VehiclYachtsBoatsAircrafts", ("vehicle", " car ", "motor", "scooter", "bike", "yacht",
                                    "boat", "aircraft")),
    ("CashInHand", ("cash in hand", "cash on hand", "cash balance", "cash ")),
    ("ArchCollDrawPaintSulpArt", ("painting", "sculpture", "drawing", "art work", "artwork",
                                  "antique", "archaeolog")),
    ("LoansAndAdvancesGiven", ("loan given", "advance given", "loans and advances",
                               "advances given", "loan to")),
]
_AL_IMMOVABLE = ("immovable", "apartment", "flat", "land", "building", "plot", "villa", "site",
                 "property at", "house at", "residential property", "commercial property")
_AL_LIABILITY = ("liabilit", "loan taken", "borrowing", "payable", "mortgage", "loan outstanding")
_MOVABLE_KEYS = {k: 0 for k, _ in _AL_MOVABLE}


def _classify_movable(low: str) -> Optional[str]:
    for bucket, keys in _AL_MOVABLE:
        if any(k in low for k in keys):
            return bucket
    return None


def _amount(row) -> Optional[float]:
    nums = [v for c, v in row.numbers().items() if _col_index(c) <= 14 and v]
    return max(nums, key=abs) if nums else None   # rightmost meaningful figure on the row


def _section_of(low: str) -> Optional[str]:
    """A header row may switch the running AL section (immovable / movable / liability)."""
    if "immovable" in low:
        return "immovable"
    if "movable" in low and "immovable" not in low:
        return "movable"
    if "liabilit" in low:
        return "liability"
    return None


class AssetsAdapter:
    """Populate facts.schedule_al / schedule_fa from AL/FA tabs or standalone workbooks."""

    # -- entry points ------------------------------------------------------------
    def parse(self, path: str | Path, facts: TaxFacts) -> TaxFacts:
        """Read AL/FA tabs *inside* a computation workbook (named like AL/FA)."""
        for name, kind in sheets.al_fa_sheets(path):
            try:
                sheet = xlsx_reader.load_sheet(path, name)
            except Exception:
                continue
            if kind == "AL" and not facts.schedule_al:
                facts.schedule_al = self._read_al(sheet, facts)
            elif kind == "FA" and not facts.schedule_fa:
                self._read_fa(sheet, facts)
        return facts

    def parse_al_upload(self, path: str | Path, facts: TaxFacts) -> TaxFacts:
        """Read a *standalone* uploaded Assets-&-Liabilities workbook (any sheet names)."""
        sheet = self._best_sheet(path, ("asset", "liabilit", "a&l", "a & l", "al"))
        if sheet is None:
            facts.warnings.append("AL upload: could not read any sheet — Schedule AL not filled")
            return facts
        facts.schedule_al = self._read_al(sheet, facts)   # overrides any prefill seed
        return facts

    def parse_fa_upload(self, path: str | Path, facts: TaxFacts) -> TaxFacts:
        """Read a *standalone* uploaded Foreign-Assets workbook (detect-and-warn)."""
        sheet = self._best_sheet(path, ("foreign", "fa", "annex"))
        if sheet is None:
            facts.warnings.append("FA upload: could not read any sheet — Schedule FA not filled")
            return facts
        self._read_fa(sheet, facts)
        return facts

    # -- sheet picker ------------------------------------------------------------
    @staticmethod
    def _hint_matches(name: str, hint: str) -> bool:
        """Short hints ('al', 'fa') must match a whole word of the sheet name — a plain
        substring test would let 'al' capture 'Salary' or 'fa' capture 'Default'."""
        low = name.lower()
        if len(hint) <= 2:
            return hint in low.replace("&", " ").replace("-", " ").replace("_", " ").split()
        return hint in low

    @classmethod
    def _best_sheet(cls, path, name_hints):
        """Prefer a sheet whose name matches a hint; else the one with most labelled value rows."""
        try:
            names = xlsx_reader.sheet_names(path)
        except Exception:
            return None
        named = [n for n in names if any(cls._hint_matches(n, h) for h in name_hints)]
        order = named + [n for n in names if n not in named]
        best, best_rows = None, -1
        for n in order:
            try:
                sh = xlsx_reader.load_sheet(path, n)
            except Exception:
                continue
            rows = sum(1 for r in sh.rows if _label(r) and _amount(r) is not None)
            if named and n in named and rows >= 1:
                return sh                     # a name-matched sheet with data wins outright
            if rows > best_rows:
                best, best_rows = sh, rows
        return best

    # -- Assets & Liabilities ----------------------------------------------------
    def _read_al(self, sheet, facts) -> dict:
        immovable: list[dict] = []
        movable = dict(_MOVABLE_KEYS)
        liability = 0.0
        section: Optional[str] = None
        for row in sheet.rows:
            label = _label(row)
            if not label:
                continue
            low = label.lower()
            sec = _section_of(low)
            amt = _amount(row)
            if sec and amt is None:           # a header row only switches the section
                section = sec
                continue
            if amt is None:
                continue
            bucket = _classify_movable(low)
            is_immovable = any(k in low for k in _AL_IMMOVABLE) or (
                section == "immovable" and not bucket and "liabilit" not in low)
            if is_immovable:
                immovable.append({
                    "Description": label[:50] or "Immovable property",
                    "AddressAL": self._address_al(row),
                    "Amount": round(amt),
                })
                continue
            if bucket:
                movable[bucket] += round(amt)
            elif section == "liability" or any(k in low for k in _AL_LIABILITY):
                liability += round(amt)
            else:
                facts.warnings.append(
                    f"UNMAPPED AL: '{label[:44]}' = {amt:.0f} — review/not filled")
        al = {"MovableAsset": {k: int(v) for k, v in movable.items()},
              "LiabilityInRelatAssets": int(liability)}
        if immovable:
            al["ImmovableDetails"] = immovable
        facts.warnings.append(
            f"Schedule AL read: {len(immovable)} immovable, movable total "
            f"{sum(movable.values()):.0f}, liability {liability:.0f} — verify amounts")
        return al

    @staticmethod
    def _address_al(row) -> dict:
        """Best-effort AddressAL from a row's text cells; skeleton fills required enum fields."""
        texts = [str(v).strip() for v in row.cells.values()
                 if isinstance(v, str) and str(v).strip()]
        joined = ", ".join(texts[1:4])[:50] if len(texts) > 1 else (texts[0][:50] if texts else "NA")
        return {"ResidenceNo": joined or "NA", "LocalityOrArea": "NA",
                "CityOrTownOrDistrict": "NA", "CountryCode": "91"}

    # -- Foreign Assets (detect-and-warn) ----------------------------------------
    def _read_fa(self, sheet, facts) -> None:
        n_rows = sum(1 for r in sheet.rows if _label(r) and _amount(r) is not None)
        facts.warnings.append(
            f"Schedule FA: '{sheet.name}' has ~{n_rows} value rows but was NOT auto-filled — "
            "per-holding country code, dates and peak/closing balances are not reliably "
            "derivable from free-form files. Complete/verify Schedule FA in Winman.")
