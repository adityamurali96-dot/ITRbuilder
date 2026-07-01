"""Bootstrap the mapping dictionary from the paired corpus.

Strategy:
  1. Index every filed JSON by assessee PAN -> (form, numeric leaf paths).
  2. For each computation Excel, read its PAN from the 'Computation' sheet header and
     find the matching filed JSON.
  3. Walk the Excel line by line, tracking the current income-head section. For every
     numeric cell, look for JSON leaves with the same (rounded) value and record an
     observation:  (form, head, label-token-signature) -> generalized JSON path.
  4. Aggregate across ALL clients. Real label->path mappings recur across many PANs;
     random value collisions do not, so support count denoises.

Outputs (in artifacts/):
  - mapping_dictionary.json : ranked label->paths + token->paths + path catalog, per form
  - coverage_report.json    : pairing stats, match rates, top unmapped labels

Run:  ./.venv/bin/python -m data_tools.align_corpus
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core import config as cfg          # noqa: E402
from backend.core import jsonutil, sheets, xlsx_reader  # noqa: E402

# Supporting-sheet category -> the income head its rows belong to. Lets the learner mine
# per-bank interest / dividend / rent detail sheets, not just the main Computation sheet.
# (align_corpus is value-anchored: a label->path pair is only recorded when an Excel cell
#  equals a filed-JSON leaf, and cross-client support count denoises collisions — so it is
#  safe to feed it the messy supporting tabs the adapter cannot total reliably.)
_CATEGORY_HEAD = {
    sheets.OS_INT: "OTHER_SOURCES", sheets.OS_DIV: "OTHER_SOURCES",
    sheets.OS_BANK: "OTHER_SOURCES", sheets.OS_BANKRAW: "OTHER_SOURCES",
    sheets.HP: "HOUSE_PROPERTY", sheets.BS_PL: "BUSINESS",
}

# ---- label normalisation --------------------------------------------------------
_STOP = {
    "rs", "less", "add", "paid", "received", "as", "per", "the", "of", "on", "and",
    "to", "from", "a", "an", "for", "u", "s", "us", "income", "total", "or", "by",
    "me", "before", "produced", "information", "balance", "gross", "net", "amount",
    "@", "ltd", "limited", "pvt", "private", "bank", "india", "indian",
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokens(label: str) -> list[str]:
    label = label.lower()
    label = label.split(" - ")[0]          # drop "- <party name>" suffix
    label = re.sub(r"\(.*?\)", " ", label)  # drop parentheticals like "(As Per 26AS)"
    out = []
    for tok in _TOKEN_RE.findall(label):
        if tok in _STOP or (len(tok) <= 1 and not tok.isdigit()):
            continue
        out.append(tok)
    return out


# ---- income-head section detection ---------------------------------------------
_HEAD_PATTERNS = [
    ("SALARY", ["salary", "salaries", "pension"]),
    ("HOUSE_PROPERTY", ["house property"]),
    ("BUSINESS", ["business", "profession", "44ad", "44ada", "44ae", "presumptive"]),
    ("CAPITAL_GAINS", ["capital gain"]),
    ("OTHER_SOURCES", ["other sources", "other source"]),
    ("CHAPTER_VIA", ["chapter vi", "deduction under chapter", "deductions under chapter"]),
    ("GTI", ["gross total income"]),
    ("TAXABLE_INCOME", ["taxable total income", "taxable income"]),
    ("TAX", ["tax at normal", "tax on", "special rate", "surcharge", "cess"]),
    ("TDS", ["tds as per", "less:tds", "less: tds", "tax deducted"]),
    ("TAXPAID", ["self assessment", "advance tax", "tax payable", "refund"]),
]


def detect_head(label: str) -> str | None:
    low = label.lower()
    for head, keys in _HEAD_PATTERNS:
        if any(k in low for k in keys):
            return head
    return None


def is_section_header(row: xlsx_reader.Row) -> bool:
    if row.numbers():
        return False
    _, txt = row.first_text()
    if not txt or len(txt) < 4:
        return False
    letters = [c for c in txt if c.isalpha()]
    if not letters:
        return False
    upper_ratio = sum(c.isupper() for c in letters) / len(letters)
    return upper_ratio > 0.7 or detect_head(txt) is not None


# ---- core alignment -------------------------------------------------------------

# Below this, a number is almost never a tax amount but very often an index/serial/count,
# a percentage (30, 50) or a flag — values that collide spuriously (e.g. Excel "S.No 1"
# vs JSON HPSNo=1) and drown out real label->path signal. So both sides ignore them.
MIN_AMOUNT = 100


def build_json_index() -> dict[str, dict]:
    """PAN -> {form, file, leaves: {generalized_path: set(values)}, valmap: {value:set(paths)}}."""
    index: dict[str, dict] = {}
    for jf in sorted(cfg.FILED_JSON_DIR.glob("*.json")):
        try:
            data = json.load(open(jf))
        except Exception:
            continue
        pan = jsonutil.assessee_pan(data)
        form = jsonutil.form_of(data)
        if not pan or not form:
            continue
        leaves = jsonutil.numeric_leaves(data, nonzero=True)
        valmap: dict[int, set[str]] = defaultdict(set)
        for path, val in leaves.items():
            if abs(val) < MIN_AMOUNT:
                continue
            valmap[round(val)].add(jsonutil.generalize_path(path))
        index[pan] = {"form": form, "file": jf.name, "valmap": valmap}
    return index


def excel_pan(sheet: xlsx_reader.Sheet) -> str | None:
    for row in sheet.rows[:20]:
        for val in row.cells.values():
            if isinstance(val, str):
                m = jsonutil.PAN_ANY.search(val.upper())
                if m:
                    return m.group(0)
    return None


def workbook_pan(xf, main: str) -> str | None:
    """PAN from the main sheet header; fall back to any other sheet if absent there."""
    try:
        pan = excel_pan(xlsx_reader.load_sheet(xf, main))
    except Exception:
        pan = None
    if pan:
        return pan
    for name in xlsx_reader.sheet_names(xf):
        if name == main:
            continue
        try:
            pan = excel_pan(xlsx_reader.load_sheet(xf, name))
        except Exception:
            continue
        if pan:
            return pan
    return None


def align() -> dict:
    cfg.assert_data_available()
    json_index = build_json_index()
    print(f"Indexed {len(json_index)} filed JSONs by PAN", file=sys.stderr)

    # aggregates, segmented by form
    label_paths: dict[tuple, Counter] = defaultdict(Counter)   # (form, head, sig) -> path counter
    label_support: dict[tuple, set] = defaultdict(set)         # -> set of PANs
    label_example: dict[tuple, str] = {}
    token_paths: dict[tuple, Counter] = defaultdict(Counter)   # (form, head, token) -> path counter
    path_catalog: dict[str, Counter] = defaultdict(Counter)    # form -> path counter (clients)
    unmapped_labels: Counter = Counter()

    stats = {"excels": 0, "paired": 0, "unpaired": 0, "rows_matched": 0,
             "rows_unmatched": 0, "support_sheets": 0}

    def learn_from_sheet(sheet, *, form, valmap, pan, seen_paths, fixed_head=None):
        """Record (head, label)->path observations for every value-matched row of a sheet.

        ``fixed_head`` pins the head for a supporting sheet; on the main sheet it is None
        and the section state machine tracks the head line by line.
        """
        head = fixed_head
        for row in sheet.rows:
            if fixed_head is None and is_section_header(row):
                _, txt = row.first_text()
                head = detect_head(txt) or head
                continue
            nums = row.numbers()
            if not nums:
                continue
            _, label = row.first_text()
            if not label:
                continue
            row_head = detect_head(label) or head
            sig = tuple(sorted(set(tokens(label))))
            matched_any = False
            for value in {round(v) for v in nums.values() if v and abs(v) >= MIN_AMOUNT}:
                paths = valmap.get(value)
                if not paths:
                    continue
                matched_any = True
                for p in paths:
                    seen_paths.add(p)
                    if sig:
                        key = (form, row_head, sig)
                        label_paths[key][p] += 1
                        label_support[key].add(pan)
                        label_example.setdefault(key, label)
                        for tok in sig:
                            token_paths[(form, row_head, tok)][p] += 1
            if matched_any:
                stats["rows_matched"] += 1
            else:
                stats["rows_unmatched"] += 1
                if sig:
                    unmapped_labels[(form, row_head, sig)] += 1

    for xf in sorted(cfg.COMPUTATIONS_DIR.glob("*.xlsx")):
        stats["excels"] += 1
        try:
            main = sheets.pick_main_sheet(xf)
            sheet = xlsx_reader.load_sheet(xf, main)
        except Exception as e:
            print(f"  skip {xf.name}: {e}", file=sys.stderr)
            continue
        pan = excel_pan(sheet) or workbook_pan(xf, main)
        if not pan or pan not in json_index:
            stats["unpaired"] += 1
            continue
        stats["paired"] += 1
        entry = json_index[pan]
        form, valmap = entry["form"], entry["valmap"]
        seen_paths_this_client: set[str] = set()

        learn_from_sheet(sheet, form=form, valmap=valmap, pan=pan,
                         seen_paths=seen_paths_this_client)

        # mine the supporting tabs too (per-bank interest, dividends, rent, books)
        for name, cat in sheets.learnable_sheets(xf):
            if name == main:
                continue
            try:
                ssheet = xlsx_reader.load_sheet(xf, name)
            except Exception:
                continue
            stats["support_sheets"] += 1
            learn_from_sheet(ssheet, form=form, valmap=valmap, pan=pan,
                             seen_paths=seen_paths_this_client,
                             fixed_head=_CATEGORY_HEAD.get(cat))

        for p in seen_paths_this_client:
            path_catalog[form][p] += 1

    # ---- serialise ----
    def topn(counter: Counter, n=6):
        return [{"path": p, "count": c} for p, c in counter.most_common(n)]

    dictionary = {"by_label": [], "by_token": [], "path_catalog": {}}
    for key, counter in sorted(label_paths.items(), key=lambda kv: -len(label_support[kv[0]])):
        form, head, sig = key
        dictionary["by_label"].append({
            "form": form, "head": head, "tokens": list(sig),
            "example": label_example.get(key, ""),
            "support_clients": len(label_support[key]),
            "targets": topn(counter, 8),
        })
    for (form, head, tok), counter in token_paths.items():
        if sum(counter.values()) < 3:
            continue
        dictionary["by_token"].append({
            "form": form, "head": head, "token": tok, "targets": topn(counter, 6),
        })
    for form, counter in path_catalog.items():
        dictionary["path_catalog"][form] = [
            {"path": p, "clients": c} for p, c in counter.most_common(400)
        ]

    coverage = {
        "stats": stats,
        "json_indexed": len(json_index),
        "top_unmapped": [
            {"form": f, "head": h, "tokens": list(s), "count": c}
            for (f, h, s), c in unmapped_labels.most_common(60)
        ],
    }

    cfg.MAPPING_DICTIONARY.write_text(json.dumps(dictionary, indent=2))
    cfg.COVERAGE_REPORT.write_text(json.dumps(coverage, indent=2))
    return {"dictionary": dictionary, "coverage": coverage}


if __name__ == "__main__":
    result = align()
    s = result["coverage"]["stats"]
    print("\n=== alignment complete ===")
    print(f"  excels scanned : {s['excels']}")
    print(f"  paired by PAN  : {s['paired']}  (unpaired {s['unpaired']})")
    print(f"  support sheets : {s['support_sheets']} scanned")
    print(f"  rows matched   : {s['rows_matched']}  unmatched {s['rows_unmatched']}")
    print(f"  label->path entries : {len(result['dictionary']['by_label'])}")
    print(f"  artifacts: {cfg.MAPPING_DICTIONARY.name}, {cfg.COVERAGE_REPORT.name}")
