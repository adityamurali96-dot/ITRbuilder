"""Central configuration: filesystem paths to reference data and runtime dirs.

Code lives outside OneDrive (~/itr_builder) so the venv / node_modules are not
synced. Reference data (computations, filed JSONs, schemas, prefill) stays in the
OneDrive working folder and is read by absolute path.
"""
from __future__ import annotations

import os
from pathlib import Path

# --- Reference data root (OneDrive working folder) -------------------------------
# Override with env var ITR_DATA_ROOT if the folder ever moves.
_DEFAULT_DATA_ROOT = (
    "/Users/aditya/Library/CloudStorage/"
    "OneDrive-V.RAGHAVENDRAN&CO.,CHARTEREDACCOUNTANTS/"
    "VR And Co_ Income tax - Salit 25/Income tax computation"
)
DATA_ROOT = Path(os.environ.get("ITR_DATA_ROOT", _DEFAULT_DATA_ROOT))

COMPUTATIONS_DIR = DATA_ROOT / "Computationpreviousyear"   # firm Excel computations
FILED_JSON_DIR = DATA_ROOT / "JSONPreviousyear"            # prior-year filed ITR JSONs
PREFILL_DIR = DATA_ROOT / "PrefilledJSONinformation"       # dept prefill sample(s)
MANIFEST_CSV = DATA_ROOT / "_manifest.csv"                 # Person -> Excel filename map

# AY26-27 JSON Schemas. At runtime the app only needs these (computations / prefill are
# uploaded through the UI), so the project ships a bundled copy under `schemas/`. Resolution
# order: the data-root folder if present (Mac dev), else the bundled copy (portable / Windows).
PROJECT_ROOT = Path(__file__).resolve().parents[2]         # ~/itr_builder (code root)
_BUNDLED_SCHEMA_DIR = PROJECT_ROOT / "schemas"
SCHEMA_DIR = DATA_ROOT / "CurrentyearJSONandValidations"
if not SCHEMA_DIR.exists() and _BUNDLED_SCHEMA_DIR.exists():
    SCHEMA_DIR = _BUNDLED_SCHEMA_DIR

# Current-year JSON Schema files (validation contracts), by form.
SCHEMA_FILES = {
    "ITR1": SCHEMA_DIR / "ITR-1_2026_Main_V1.0_0.json",
    "ITR2": SCHEMA_DIR / "ITR-2_2026_Main_V1.0.json",
    "ITR3": SCHEMA_DIR / "ITR-3_2026_Main.json",
    "ITR4": SCHEMA_DIR / "ITR-4_2026_Main_V1.0_0.json",
}

ASSESSMENT_YEAR = "2026-27"

# --- Project (code) dirs ---------------------------------------------------------
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"            # generated dictionaries, reports
ARTIFACTS_DIR.mkdir(exist_ok=True)

MAPPING_DICTIONARY = ARTIFACTS_DIR / "mapping_dictionary.json"
COVERAGE_REPORT = ARTIFACTS_DIR / "coverage_report.json"


def assert_data_available() -> None:
    """Fail fast with a clear message if the reference data is not mounted."""
    missing = [p for p in (COMPUTATIONS_DIR, FILED_JSON_DIR, SCHEMA_DIR) if not p.exists()]
    if missing:
        raise FileNotFoundError(
            "Reference data not found (OneDrive not mounted?): "
            + ", ".join(str(p) for p in missing)
        )
