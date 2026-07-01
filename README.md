# ITR JSON Builder

Local tool that ingests a CA firm's income-tax computation Excel + the department prefill
JSON (and optional Assets & Liabilities / Foreign Assets sheets) and emits a valid **ITR
JSON** (ITR-1 to ITR-4, AY 2026-27) for import into Winman. Capital gains are out of scope
(imported separately into Winman); CG schedules are emitted blank.

See the design plan: `~/.claude/plans/i-will-explain-here-iterative-anchor.md`.

## Layout

```
backend/
  core/        config, xlsx_reader, schema_loader, ir (canonical IR), pathset
  adapters/    PrefillAdapter, ComputationAdapter, ALAdapter, FAAdapter  (sources -> IR)
  emitters/    ITR1..ITR4 emitters                                       (IR -> ITR JSON)
  api/         FastAPI app (localhost)
data_tools/    align_corpus.py — bootstrap the mapping dictionary from paired data
frontend/      local SPA (upload, form/regime select, review/confirm, generate)
artifacts/     mapping_dictionary.json, coverage_report.json (generated)
tests/         regression harness (generated vs filed JSON)
```

## Data

Reference data lives in the OneDrive working folder (not in this repo). Paths are in
`backend/core/config.py`; override the root with `ITR_DATA_ROOT`.

- `Computationpreviousyear/*.xlsx` — firm computations (sources)
- `JSONPreviousyear/*_2526.json` — prior-year filed ITRs (ground truth for the harness)
- `CurrentyearJSONandValidations/ITR-*_2026_Main*.json` — **JSON Schemas** (validation contract)
- `PrefilledJSONinformation/*.json` — department prefill sample

## Setup

```sh
python3 -m venv .venv
./.venv/bin/pip install openpyxl jsonschema "fastapi" "uvicorn[standard]" python-multipart
```

## Run the web app (frontend + API)

**Easiest — double-click launchers** (set up the environment on first run, then start the
app and open the browser automatically):
- **Windows:** double-click **`run.bat`**. First run creates a local `.venv` and installs
  dependencies (needs internet once); thereafter it just launches. A server window opens —
  keep it open while using the app, close it to stop. Requires Python 3 on PATH
  (install from python.org, tick *"Add python.exe to PATH"*).
- **macOS:** double-click **`run.command`** (or `./run.command` in a terminal).

The app ships the four AY26-27 JSON **schemas bundled** under `schemas/`, so the launchers
work on any machine without the OneDrive reference data — computations and prefill are
uploaded through the UI. (`config.py` prefers the OneDrive data folder when present, else the
bundled schemas; override with `ITR_DATA_ROOT`.)

**Manual:**
```sh
cd ~/itr_builder
./.venv/bin/uvicorn backend.api.app:app --port 8765   # Windows: .venv\Scripts\uvicorn ...
# open http://127.0.0.1:8765
```

> Moving to another machine: copy the whole `itr_builder` folder **except `.venv`** (it's
> platform-specific and the launcher recreates it).

Workflow in the browser: **pick the ITR form + regime → upload the Prefill JSON, the
Computation Excel, and (optionally) the Assets-&-Liabilities / Foreign-Assets workbooks →
Generate**. Nothing is mandatory — anything missing flashes a warning but the ITR JSON is
still produced (with zeros / blanks for what's absent). The review screen shows the income
heads, Chapter VI-A, taxes paid, disclosure schedules, and two layers of checks — JSON-schema
validation + the CBDT Category-A cross-field rules — then **Download** the Winman-ready JSON.

Pipeline: `backend.core.pipeline.build(form, regime, prefill_path, computation_path,
al_path, fa_path)` → merged IR (`core.merge`) → emitter → `core.skeleton` completion →
`schema_loader.validate` + `core.validators`. Capital gains are emitted blank by design.

## Three schemas (key concept)

1. **Prefill JSON** (dept) — personal info, TDS, challans, salary breakup.
2. **Computation Excel** (firm, free-form) — income heads, deductions, tax figures.
3. **ITR JSON** (official) — the output. Built by fanning IR facts to many paths + roll-ups.
