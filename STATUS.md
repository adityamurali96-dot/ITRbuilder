# Build status

Snapshot of the ITR JSON Builder build. Plan: `~/.claude/plans/i-will-explain-here-iterative-anchor.md`.

## Done

### P3/P4 — Prefill ingestion, all-form emitters, validators, API + frontend ✓ (NEW)
- `backend/adapters/prefill.py` — **PrefillAdapter**: e-Filing dept prefill JSON → IR. Identity
  (name/PAN/DOB/decoded-Aadhaar/address), bank accounts, filing flags, salary scaffold (employer
  name/TAN/address, exempt-u/s-10 breakup, std deduction), SB/FD interest, Chapter VI-A (insights
  + form24q), TDS + challans (form26as, ADV/SAT split by date), last-year `scheduleAL` seed, FA
  hint. Defensive against the many `null` branches.
- `backend/core/merge.py` — precedence merge of prefill + computation IRs (identity/TDS/challans/
  bank/AL ← prefill; income heads + tax totals ← computation; computation OS taken wholesale to
  avoid double-counting the SB/FD split).
- `backend/emitters/income.py` — shared head computations + ITR-2/3 schedule builders, incl.
  `head_totals` with **current-year HP-loss set-off** (self-occupied home-loan interest) feeding
  CYLA/BFLA/Part B-TI. Emitters: `itr1.py`, `itr2.py` (refactored), `itr3.py` (best-effort —
  books/BS/PL/BP left for Winman, warned), `itr4.py` (presumptive). All four emit **schema-valid
  JSON** for the AY26-27 schemas in both regimes; field-name polish done (CYLA/BFLA, PartB_TTI,
  TDS2, Form-10IEA regime flags for ITR-3/4, deduction caps, std-ded cap, neg-amount floors).
  Full sweep of 168 computations: **ITR-2 168/168, ITR-3 166/168** schema-clean (ITR-1/4 residuals
  are genuine form-mismatch — income > ₹50L / multi-property — flagged by the validator).
- `backend/adapters/assets.py` — AL standalone-upload reader (keyword + section context, AddressAL,
  serial-marker fix); FA = detect-and-warn (per-holding country-enum/dates not derivable).
- `backend/core/validators.py` — CBDT Category-A cross-field checks (GTI=Σheads, TI=GTI−VIA, 80C/
  80CCC/80CCD1 1.5L ceiling, caps, TTA/TTB exclusivity, TDS≤gross, form suitability, AL-above-50L).
  Severity-tagged; never blocks generation.
- `backend/core/dependencies.py` — **conditional-dependency engine** (driver flags → gated fields).
  Derives a `Context` (regime, residential status RES/NRI/NOR, senior/super-senior from DOB,
  presumptive sections, director/unlisted/FA flags) and `deduction_eligibility(section, ctx)`.
  Used by BOTH the emitter (`common.via_dicts` suppresses disallowed deductions to nil) and the
  validator (reports why). Covers: new-regime suppression; NR disallowance of 80TTA/80TTB/80DD/
  80DDB/80U/80QQB/80RRB + 87A + Schedule FA + ITR-1/4-resident-only; senior 80TTA↔80TTB toggle
  (DOB cutoff 01-04-1966); presumptive "section must be opted + business code" + 44AD/44ADA
  thresholds; flag→detail dependencies (unlisted shares, directorship, 80G/80DDB/80DD/80U detail
  schedules). Residential status normalised to the schema enum from prefill.
- `backend/core/pipeline.py` — `build()` orchestrator: parse → merge → emit → skeleton-complete →
  schema-validate → cross-field validate → review summary. Warn-but-allow (missing inputs → flags).
- `backend/api/app.py` (FastAPI) + `frontend/` (zero-build vanilla SPA): pick form/regime, upload
  prefill/computation/AL/FA with live previews, flashing missing-input banners, review screen
  (income/deductions/taxes/disclosures + validation + warnings + unmapped lines), download JSON.
  Run: `./.venv/bin/uvicorn backend.api.app:app --port 8765`.

### P0 — Foundations ✓
- `backend/core/config.py` — paths to OneDrive reference data (override `ITR_DATA_ROOT`).
- `backend/core/xlsx_reader.py` — openpyxl reader; cached formula values; flags `#REF!`.
- `backend/core/schema_loader.py` — loads the AY26-27 **JSON Schemas**, validates instances
  (Draft-04), and exposes a ref-resolved `field_index` (paths/enums) — e.g. confirmed the
  regime path `PartA_GEN1.FilingStatus.OptOutNewTaxRegime`.
- `backend/core/ir.py` — the canonical IR ("tax facts") + `LineItem` provenance.
- `backend/core/pathset.py`, `backend/core/jsonutil.py` (leaf flatten, PAN extract),
  `backend/core/skeleton.py` (schema-driven completion + pruning).

### P1 — Mapping dictionary ✓ (updated)
- `data_tools/align_corpus.py` pairs Excel↔filed-JSON by **PAN (156/168 paired)** and learns
  `(head,label)→JSON path` by amount-matching. Output: `artifacts/mapping_dictionary.json`
  + `artifacts/coverage_report.json`.
- **Now mines supporting tabs too** (1,032 sheets: per-bank interest, dividend, rent, books),
  not just `Computation`, via `backend/core/sheets.py` (best-main-sheet picker +
  category→head). Safe because the learner is value-anchored. A **`MIN_AMOUNT=100` floor**
  kills index/serial/percentage/flag collisions (e.g. Excel "S.No 1" vs JSON `HPSNo`), so the
  dictionary went from noisy 1,789 → **3,046 higher-quality** label→path mappings.
- Learning verified: `interest,sb→ScheduleOS.IntrstFrmSavingBank`, `dividend→DividendInc`,
  `rental→ScheduleHP.Rentdetails`, `fd,interest→…`.

### P2 — ITR-1/2 pipeline (in progress)
- `backend/core/sheets.py` — **NEW**: best-main-sheet picker (handles workbooks with several
  computation/draft/"without tax"/spouse sheets) + sheet classifier (OS interest/dividend/bank,
  HP rent, CG-skip, books). Shared by the learner and the adapter.
- `backend/adapters/mapping_codes.py` — controlled code vocabulary + head/keyword resolver.
  Hardened: whitespace-normalised matching ("Net  Annual Value"), `HP_NET` now beats the greedy
  `HP_ALV` "annual value" substring, broader SB/FD/dividend spellings (typos, time/recurring
  deposit, savings a/c), `annuity`→OS_OTHER.
- `backend/adapters/computation.py` — Computation sheet → IR. **Hardened (the accuracy lever):**
  robust section-head detection (scans all cells, ignores stray bullet chars like `n`),
  best-main-sheet selection, expanded OS interest sub-context (bank-gated so a stale context
  can't soak up an unrelated line), multi-property HP. Plus **structured OS supporting-sheet
  reading** (IFOS/Interest only — bank-summary tabs excluded as their "Total" is account
  turnover) with an OS-head-total sanity bound; fills only components the main sheet left empty.
- `backend/emitters/itr2.py` + `backend/emitters/common.py` — IR → ITR-2 JSON. Now also emits
  **ScheduleAL / ScheduleFA** from `facts.schedule_al`/`schedule_fa` when populated (ITR-2/3 only).
- `backend/adapters/assets.py` — **NEW AssetsAdapter** for the Assets-&-Liabilities / Foreign-Assets
  *disclosure* schedules. These are not income (they reconcile to nothing) and in this corpus are
  almost entirely **prefill/manual**: AL appears in 28 of 160 ITR-2/3, FA in 33, yet only ~4
  workbooks carry a dedicated tab, and those are free-form or empty. So: a dedicated AL tab is read
  best-effort (amounts classified by keyword into the 8 `MovableAsset` buckets + `ImmovableDetails`
  + liability; unplaced amounts → warnings); **FA is detect-and-warn only** (per-holding country
  code / acquisition date / peak balance aren't derivable from a free-form tab — guessing produced
  schema-invalid garbage, so it's deferred to prefill). The emitter round-trips a real filed AL/FA
  block with **0 AL/FA schema errors**; the bulk of AL/FA will come from the PrefillAdapter.
- `backend/core/skeleton.py` schema-completes + prunes a partial instance. Call it with the FULL
  `{"ITR":{"<form>":…}}` instance (not the inner body — the schema root is keyed by `ITR`). Real
  residual schema errors per case are ~14-31 (prefill fields + emitter field-name prunes); the
  earlier "181→24" figure was measured through a harness that mis-called complete() on the inner
  body, so treat it as stale.
- `tests/regression.py` — head-by-head accuracy vs filed JSON. **Salary metric fixed** to compare
  like-for-like net salary (was IR-gross vs filed-net, off by the ₹75k std).
- `tests/reconcile.py` — **NEW full-corpus validator**: every paired ITR1-4 computation vs its filed
  JSON across all in-scope facts (salary gross+net, HP, the OS split, Chapter VI-A capped, GTI,
  total income), aggregating per-fact accuracy + worst mismatches. This is the feedback loop that
  drove the mapping fixes below.

- `data_tools/expectation.py` — **NEW schema-first tool**: for a schedule it crosses the JSON
  Schema (every leaf, type/enum, required-along-chain) with the filed corpus (how often each leaf
  is actually populated, enum value distribution). Run `… expectation ITR2 ScheduleS`. Builds the
  "what does this area actually need" to-do list before touching the Excel — the top-down
  counterpart to the bottom-up parser. Reusable for HP / OS / VIA next.

## Full-corpus reconciliation (155 paired ITR1-4 clients; raw parser, no prefill)
Overall **62%** of in-scope facts reproduced (was 49% when the validator was first run).
Per form: ITR1 65% · ITR2 60% · ITR3 66% · ITR4 71%.

| fact | acc | | fact | acc |
|------|-----|-|------|-----|
| gti | 86% | | os_sb | 50% |
| business | 72% | | os_fd | 46% |
| os_dividend | 72% | | deductions | 43% |
| total_income | 71% | | os_total | 42% |
| hp | 71% | | — | |
| salary_gross | 66% | | salary_net | 57% |

`tests/coverage.py` takes the firm's own success view — *every computation amount should be
filled into the JSON or flagged* (a warning is acceptable). Per form × head it reports filled vs
flagged amount-lines + the commonest unmapped labels; the adapter now appends an `UNMAPPED <head>:
'<label>' = <amt>` line to `facts.warnings` for each amount it can't place. Filled rate by head:
Salary ITR1 82% · ITR2 63%; HP ~80% (ITR2/3); Other Sources ITR1 91% · ITR2 77% · ITR3 86% · ITR4
95%. Business shows a low filled *line* rate (~25-30%) by design — B&P sections list many working
lines (gross receipts, "less deduction @50%", partner share, exempt 10(2A)) that must NOT be mapped;
only the net flows, so the meaningful number is the 72% reconciliation on the head total. Remaining
flags are mostly tax-computation lines (not income fields) and capital-gains lines (out of scope).

Fixes the validator surfaced and that landed: dynamic value-column cap (detail in cols I-L was
silently dropped → +total_income/gti); Chapter VI-A made head-independent + whitespace-insensitive
+ "pending section" for amounts on the line below the section name (deductions 7→43%); aggregate
guard so "Total Income" stops inheriting a stale 80TTA context; "net/adjusted total income" head
detection; HP municipal-tax "corporation tax" (Bangalore); exempt OS income (PPF/NRE/10(11)) no
longer inflates taxable OS; the over-broad CHAPTER_VIA keyword that was eating HP "Less: Deduction
u/s 24" lines removed. **Schema-first pass on Salary** (via `expectation.py`): the spec said
`ValueOfPerquisites` is a real ~28% field we never captured — added `SAL_PERQ`/`SAL_PIL` (17(2)/
17(3)). **Coverage pass on Salary+HP across ITR1-4** (via `coverage.py`): "LIC/EPF Pension" detail
lines were flipping the head to SALARY (so the FD/bank interest below them was stuck under Salary
and never got an OS code) — dropped "pension" from SALARY *head* detection (kept it as an OS_OTHER
keyword and a salary *code* keyword) → os_total 35→39%, os_fd 43→46%, Salary-section coverage
ITR2 40→63%. Also tolerate "standerd/standars deduction" typos.
**Business & Profession + Other Sources pass** (same loop): B&P had zero mapping. Added `BP_*` codes
(presumptive 44AD/ADA/AE net, partner remuneration u/s 40(b), interest from firm, net profit) +
`TaxFacts.business_income`, with a regime-column fallback so a *named* B&P line (professional
receipts, e.g. "Crowe Horwath 650000") that carries the net figure is captured even without a
keyword; partner share exempt u/s 10(2A) is left unmapped. Fixed "Salaries allowed under section
40(b)" (partner remuneration) flipping the head to SALARY by classifying `40(b)`/firm income as
BUSINESS in `detect_head_text`. Business **0→72%**. For OS, a bare bank line with no SB/FD
sub-context now maps to generic OS interest instead of being dropped → os_total 39→42%.

Remaining gaps are mostly data-availability-bound, not mapping bugs: (a) OS detail (FD/dividend)
that lives only on supporting tabs whose cached totals are blank or are bank-statement turnover;
(b) "As per TIS / As per Bank" *alternative* columns the firm lists side-by-side; (c) a few
multi-sheet workbooks where the wrong "Computation" tab is an old draft. These need targeted,
lower-leverage work, not broad rule changes.

## Next steps (prioritized)
1. ~~**Supporting-sheet reading**~~ ✓ done (structured OS sheets; main-sheet robustness was the
   bigger lever). Follow-ups: handle TIS/Bank "alternative column" de-duplication; sum
   per-transaction detail when no subtotal exists.
2. **PrefillAdapter** (`backend/adapters/prefill.py`) — dept JSON → IR. The Salary `expectation.py`
   run quantifies the target: the salary fields populated in ~40% of returns but ABSENT from the
   computation Excel — `Salaries[].NameOfEmployer`, `TANofEmployer`, `AddressDetail.{AddrDetail,
   City,PinCode,StateCode}`, the `NatureOfSalary` breakup — all come from Form 16 / prefill. Also
   personal/address/bank, TDS (TAN+section+gross) + challans from `form26as`, exempt-u/s-10.
   Re-run `expectation.py` per area to scope it precisely. **Also the disclosure schedules**:
   `ScheduleFA` (foreign holdings — country code, peak/closing/initial value, dates) is prefill's
   to fill since the Excel can't; `ScheduleAL` movable buckets + immovable details + liability for
   the >₹50L cases not carrying a dedicated AL tab. Emitters + IR blocks are already in place.
3. **Emitter field-name polish** — the corrected skeleton run shows 15-32 keys PRUNED per case
   (emitter emits names not in the schema → real values dropped). Walk the prune warnings, fix
   names (HP `Rentdetails`, `ScheduleCYLA/BFLA`) against the schema; conditionally omit empty
   arrays (`minItems`). `expectation.py` gives the authoritative field names + enums per schedule.
4. **Validation engine** (`backend/core/validators.py`) — Category-A cross-field checks
   (GTI=Σheads, TTI=GTI−VIA, caps, TDS≤gross, regime suppression) layered on schema validation.
5. **ITR-1 emitter**, then **P3 ITR-3/4 + AL/FA adapters**.
6. **P4 frontend** (FastAPI + SPA): upload, form/regime select, review/confirm of `LineItem`s
   (suggestions from `mapping_dictionary.json`), generate + download.
7. **P5**: standardized template + mapping-code column; Winman round-trip; full JSON diff harness.

## Run
```sh
cd ~/itr_builder
./.venv/bin/python -m data_tools.align_corpus     # (re)build dictionary
./.venv/bin/python -m tests.regression            # 4-head accuracy baseline
./.venv/bin/python -m tests.reconcile             # full-corpus field-level validation
./.venv/bin/python -m tests.coverage SALARY HOUSE_PROPERTY   # filled-vs-flagged per form
./.venv/bin/python -m data_tools.expectation ITR2 ScheduleHP # schema-first field spec
```
