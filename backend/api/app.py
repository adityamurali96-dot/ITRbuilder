"""FastAPI app: upload sources, build the ITR JSON, download it, and serve the SPA.

Local single-user tool. State is a small in-memory session map (one build at a time); files
are saved under a per-session temp dir. Every endpoint follows the warn-but-allow rule —
``/build`` always returns a JSON, with warnings/validation for whatever is missing.

Run:  ~/itr_builder/.venv/bin/uvicorn backend.api.app:app --reload --port 8765
"""
from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..adapters.assets import AssetsAdapter
from ..adapters.computation import ComputationAdapter
from ..adapters.prefill import PrefillAdapter
from ..core import pipeline
from ..core.ir import MapStatus, Regime, TaxFacts

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
UPLOAD_KINDS = {"prefill", "computation", "al", "fa"}
FORMS = ["ITR1", "ITR2", "ITR3", "ITR4"]

app = FastAPI(title="ITR JSON Builder", version="1.0")

# In-memory session store: sid -> {"dir": Path, "files": {kind: path}, "result": dict}
_SESSIONS: dict[str, dict] = {}


def _session(sid: str) -> dict:
    s = _SESSIONS.get(sid)
    if not s:
        raise HTTPException(404, "Unknown session — reload the page to start over.")
    return s


@app.get("/api/forms")
def forms():
    return {"forms": FORMS, "regimes": ["NEW", "OLD"]}


@app.post("/api/session")
def create_session():
    sid = uuid.uuid4().hex[:12]
    _SESSIONS[sid] = {"dir": Path(tempfile.mkdtemp(prefix=f"itr_{sid}_")),
                      "files": {}, "result": None}
    return {"session_id": sid}


@app.post("/api/session/{sid}/upload/{kind}")
async def upload(sid: str, kind: str, file: UploadFile = File(...)):
    s = _session(sid)
    if kind not in UPLOAD_KINDS:
        raise HTTPException(400, f"Unknown upload kind: {kind}")
    # keep only the base name — a filename carrying path separators must not be able to
    # write outside the session dir (or crash the endpoint).
    safe_name = Path(file.filename or "upload").name or "upload"
    dest = s["dir"] / f"{kind}_{safe_name}"
    with open(dest, "wb") as fh:
        shutil.copyfileobj(file.file, fh)
    s["files"][kind] = str(dest)
    try:
        return {"ok": True, "filename": file.filename, "preview": _preview(kind, str(dest))}
    except Exception as exc:  # a bad file should not crash the upload
        return {"ok": True, "filename": file.filename,
                "preview": {"warning": f"Could not parse for preview: {exc}"}}


@app.delete("/api/session/{sid}/upload/{kind}")
def remove_upload(sid: str, kind: str):
    s = _session(sid)
    s["files"].pop(kind, None)
    return {"ok": True}


@app.post("/api/session/{sid}/build")
def build(sid: str, form: str = Form(...), regime: str = Form("NEW")):
    s = _session(sid)
    if form.upper() not in FORMS:
        raise HTTPException(400, f"Unsupported form: {form}")
    files = s["files"]
    result = pipeline.build(
        form, regime,
        prefill_path=files.get("prefill"),
        computation_path=files.get("computation"),
        al_path=files.get("al"), fa_path=files.get("fa"),
    )
    s["result"] = result
    # the full ITR JSON can be large; the build response carries it for preview + download.
    return JSONResponse(result)


@app.get("/api/session/{sid}/download")
def download(sid: str):
    s = _session(sid)
    if not s.get("result"):
        raise HTTPException(400, "Build the ITR first.")
    result = s["result"]
    pan = (result.get("review", {}).get("assessee", {}).get("pan") or "ITR")
    fname = f"{pan}_{result['form']}_AY2026-27.json"
    body = json.dumps(result["json"], separators=(",", ":"), ensure_ascii=False)
    return Response(content=body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# --- upload previews ------------------------------------------------------------

def _preview(kind: str, path: str) -> dict:
    if kind == "prefill":
        f = PrefillAdapter().parse(path)
        p = f.personal
        return {
            "name": " ".join(x for x in (p.first_name, p.surname) if x), "pan": p.pan,
            "dob": p.dob, "aadhaar": bool(p.aadhaar),
            "employers": [s.employer_name for s in f.salary.sources],
            "savings_interest": round(f.other_sources.savings_bank_interest),
            "deposit_interest": round(f.other_sources.term_deposit_interest),
            "deductions": {k: round(v) for k, v in f.deductions.items.items()},
            "tds_entries": len(f.taxes_paid.tds), "challans": len(f.taxes_paid.challans),
            "bank_accounts": [b.bank_name for b in p.bank_accounts],
            "schedule_al": bool(f.schedule_al),
        }
    if kind == "computation":
        from ..emitters import income
        f = ComputationAdapter(Regime.NEW).parse(path)
        sal = income.compute_salary(f)
        _p, hp = income.compute_hp(f)
        os_ = income.compute_os(f)
        unmapped = [li for li in f.line_items
                    if li.status == MapStatus.UNMAPPED and li.amount]
        return {
            "salary": sal.total, "house_property": hp, "other_sources": os_.gross,
            "business": round(f.business_income),
            "deductions": {k: round(v) for k, v in f.deductions.items.items()},
            "unmapped_count": len(unmapped),
            "unmapped_sample": [f"{li.raw_label[:40]} = {li.amount:.0f}" for li in unmapped[:5]],
        }
    if kind == "al":
        f = TaxFacts()
        AssetsAdapter().parse_al_upload(path, f)
        al = f.schedule_al or {}
        mov = al.get("MovableAsset", {})
        return {
            "movable_total": sum(mov.values()), "buckets": mov,
            "immovable_count": len(al.get("ImmovableDetails", [])),
            "liability": al.get("LiabilityInRelatAssets", 0),
        }
    if kind == "fa":
        f = TaxFacts()
        AssetsAdapter().parse_fa_upload(path, f)
        return {"warning": next((w for w in f.warnings if "Schedule FA" in w),
                                "Foreign assets detected — review in Winman.")}
    return {}


# --- static SPA (mounted last so /api/* takes precedence) -----------------------

if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:  # pragma: no cover
    @app.get("/", response_class=HTMLResponse)
    def _no_frontend():
        return "<h1>ITR JSON Builder API</h1><p>Frontend not built.</p>"
