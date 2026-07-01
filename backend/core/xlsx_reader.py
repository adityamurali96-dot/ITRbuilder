"""Robust .xlsx reader for the firm's free-form computation workbooks.

Uses openpyxl with ``data_only=True`` to pull *cached* formula results (the
numbers a human sees), since the computation sheets are full of formulas. Cells
whose cached value is an Excel error (``#REF!``, ``#DIV/0!`` ...) or missing are
normalised to ``None`` and flagged, so downstream parsing never trusts a broken
cell.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

import openpyxl
from openpyxl.utils import get_column_letter

# Cached Excel error strings that openpyxl may surface as plain strings.
_ERROR_TOKENS = {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NULL!", "#NUM!"}


@dataclass
class Row:
    """One spreadsheet row: ordered cells keyed by column letter."""

    index: int                              # 1-based Excel row number
    cells: dict[str, object] = field(default_factory=dict)   # col letter -> value
    errors: list[str] = field(default_factory=list)          # col letters with error cells

    def text(self, *cols: str) -> str:
        """Concatenated string value of the given columns (for labels)."""
        parts = [str(self.cells[c]).strip() for c in cols if isinstance(self.cells.get(c), str)]
        return " ".join(p for p in parts if p)

    def first_text(self) -> tuple[str | None, str]:
        """Return (column_letter, text) of the first string cell in the row."""
        for col, val in self.cells.items():
            if isinstance(val, str) and val.strip():
                return col, val.strip()
        return None, ""

    def numbers(self) -> dict[str, float]:
        """All numeric cells in the row, keyed by column letter."""
        return {c: float(v) for c, v in self.cells.items() if isinstance(v, (int, float))}

    def is_blank(self) -> bool:
        return not self.cells and not self.errors


@dataclass
class Sheet:
    name: str
    rows: list[Row]

    def __iter__(self) -> Iterator[Row]:
        return iter(self.rows)

    def row(self, index: int) -> Row | None:
        for r in self.rows:
            if r.index == index:
                return r
        return None


def _normalise(value) -> tuple[object, bool]:
    """Return (clean_value, is_error). Strings that are Excel error tokens -> (None, True)."""
    if value is None:
        return None, False
    if isinstance(value, str):
        s = value.strip()
        if s in _ERROR_TOKENS or s.startswith("#"):
            return None, True
        return (s if s else None), False
    if isinstance(value, bool):
        return value, False
    if isinstance(value, (int, float)):
        return value, False
    # dates / datetimes / other -> keep as-is, str-ified by callers when needed
    return value, False


def load_sheet(path: str | Path, sheet_name: str | None = None) -> Sheet:
    """Load a single sheet (default: the active/first one) into a ``Sheet``."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[sheet_name] if sheet_name else wb.worksheets[0]
        rows: list[Row] = []
        for r_idx, raw_row in enumerate(ws.iter_rows(), start=1):
            cells: dict[str, object] = {}
            errors: list[str] = []
            for cell in raw_row:
                if cell.value is None:
                    continue
                col = get_column_letter(cell.column)
                clean, is_err = _normalise(cell.value)
                if is_err:
                    errors.append(col)
                elif clean is not None:
                    cells[col] = clean
            if cells or errors:
                rows.append(Row(index=r_idx, cells=cells, errors=errors))
        return Sheet(name=ws.title, rows=rows)
    finally:
        wb.close()


def sheet_names(path: str | Path) -> list[str]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def find_sheet(path: str | Path, *candidates: str) -> str | None:
    """Return the first sheet name matching any candidate (case-insensitive contains)."""
    names = sheet_names(path)
    lowered = {n.lower(): n for n in names}
    for cand in candidates:
        c = cand.lower()
        for low, original in lowered.items():
            if c == low or c in low:
                return original
    return names[0] if names else None
