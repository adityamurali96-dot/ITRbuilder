"use strict";

const FORMS = [
  { id: "ITR2", title: "ITR-2", desc: "Individuals/HUF · salary, multiple house property, other sources. No business.", badge: "most complete" },
  { id: "ITR1", title: "ITR-1", desc: "Salary, one house property, other sources · total income ≤ ₹50L." },
  { id: "ITR3", title: "ITR-3", desc: "Business / profession income.", badge: "books → Winman" },
  { id: "ITR4", title: "ITR-4", desc: "Presumptive business u/s 44AD / 44ADA / 44AE." },
];

const state = { sid: null, form: "ITR2", regime: "NEW", files: {}, result: null };

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const inr = (n) => "₹" + Number(n || 0).toLocaleString("en-IN");
// Escape anything sourced from uploaded files before it touches innerHTML.
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res;
}

// --- init ---------------------------------------------------------------------
async function init() {
  const s = await api("/api/session", { method: "POST" });
  state.sid = s.session_id;
  $("#sid-label").textContent = "session " + state.sid;
  renderFormCards();
  bindRegime();
  bindUploads();
  $("#generate").addEventListener("click", generate);
  $("#download").addEventListener("click", download);
  refreshWarnings();
}

function renderFormCards() {
  const wrap = $("#form-cards");
  wrap.innerHTML = "";
  FORMS.forEach((f) => {
    const el = document.createElement("div");
    el.className = "fcard" + (f.id === state.form ? " sel" : "");
    el.innerHTML = `<div class="ft">${esc(f.title)}</div>` +
      (f.badge ? `<div class="badge">${esc(f.badge)}</div>` : "") +
      `<div class="fd">${esc(f.desc)}</div>`;
    el.addEventListener("click", () => { state.form = f.id; renderFormCards(); });
    wrap.appendChild(el);
  });
}

function bindRegime() {
  $$("#regime-toggle .reg").forEach((b) =>
    b.addEventListener("click", () => {
      state.regime = b.dataset.regime;
      $$("#regime-toggle .reg").forEach((x) => x.classList.toggle("active", x === b));
    })
  );
}

// --- uploads ------------------------------------------------------------------
function bindUploads() {
  $$(".drop").forEach((drop) => {
    const kind = drop.dataset.kind;
    const input = $("input", drop);
    $(".browse", drop).addEventListener("click", () => input.click());
    input.addEventListener("change", () => input.files[0] && uploadFile(kind, input.files[0], drop));
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("dragover"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault(); drop.classList.remove("dragover");
      if (e.dataTransfer.files[0]) uploadFile(kind, e.dataTransfer.files[0], drop);
    });
  });
}

async function uploadFile(kind, file, drop) {
  const fs = $(".file-state", drop);
  fs.textContent = "Uploading…"; fs.style.color = "var(--muted)";
  const fd = new FormData();
  fd.append("file", file);
  try {
    const r = await api(`/api/session/${state.sid}/upload/${kind}`, { method: "POST", body: fd });
    state.files[kind] = r.filename;
    drop.classList.add("has-file");
    fs.style.color = "var(--green)";
    fs.innerHTML = `✓ ${esc(r.filename)}<span class="rm">remove</span>`;
    $(".rm", fs).addEventListener("click", () => removeFile(kind, drop));
    renderPreview(kind, r.preview, drop);
  } catch (e) {
    fs.style.color = "var(--red)";
    fs.textContent = "Upload failed: " + e.message;
  }
  refreshWarnings();
}

async function removeFile(kind, drop) {
  await api(`/api/session/${state.sid}/upload/${kind}`, { method: "DELETE" });
  delete state.files[kind];
  drop.classList.remove("has-file");
  $(".file-state", drop).textContent = "";
  $(".preview", drop).innerHTML = "";
  refreshWarnings();
}

function pvRow(label, value, warn) {
  return `<div class="pv-row ${warn ? "pv-warn" : ""}"><span>${esc(label)}</span><span>${esc(value)}</span></div>`;
}

function renderPreview(kind, p, drop) {
  const box = $(".preview", drop);
  if (!p) { box.innerHTML = ""; return; }
  if (p.warning) { box.innerHTML = `<div class="pv-warn">⚠ ${esc(p.warning)}</div>`; return; }
  let h = "";
  if (kind === "prefill") {
    h += pvRow("Name", p.name || "—");
    h += pvRow("PAN", p.pan || "—", !p.pan);
    h += pvRow("Aadhaar", p.aadhaar ? "present" : "missing", !p.aadhaar);
    if (p.employers?.length) h += pvRow("Employer", p.employers.filter(Boolean).join(", "));
    if (p.savings_interest) h += pvRow("Savings interest", inr(p.savings_interest));
    if (p.deposit_interest) h += pvRow("Deposit interest", inr(p.deposit_interest));
    h += pvRow("TDS entries / challans", `${p.tds_entries} / ${p.challans}`);
    h += pvRow("Bank a/c", (p.bank_accounts || []).filter(Boolean).join(", ") || "—");
    h += pvRow("Last-year Sch AL", p.schedule_al ? "seeded" : "—");
  } else if (kind === "computation") {
    h += pvRow("Salary income", inr(p.salary));
    h += pvRow("House property", inr(p.house_property));
    h += pvRow("Other sources", inr(p.other_sources));
    if (p.business) h += pvRow("Business", inr(p.business));
    if (p.unmapped_count) h += pvRow("Unmapped lines", p.unmapped_count + " (flagged)", true);
  } else if (kind === "al") {
    h += pvRow("Movable assets", inr(p.movable_total));
    h += pvRow("Immovable properties", p.immovable_count);
    h += pvRow("Liabilities", inr(p.liability));
  }
  box.innerHTML = h;
}

// --- missing-upload flashing warnings -----------------------------------------
function refreshWarnings() {
  const strip = $("#upload-warnings");
  const msgs = [];
  if (!state.files.prefill) msgs.push("No Prefill JSON — personal details, TDS, challans and bank won't be populated.");
  if (!state.files.computation) msgs.push("No Computation — income heads and tax figures will be blank.");
  if (!state.files.al) msgs.push("No Assets & Liabilities schedule — Schedule AL will be empty (mandatory if income > ₹50L).");
  if (!state.files.fa) msgs.push("No Foreign Assets schedule — Schedule FA will be empty.");
  strip.innerHTML = msgs.map((m) => `<div class="flash">⚠ ${esc(m)}</div>`).join("");
}

// --- generate / results -------------------------------------------------------
async function generate() {
  const btn = $("#generate"), status = $("#gen-status");
  btn.disabled = true; status.textContent = "Building…";
  try {
    const fd = new FormData();
    fd.append("form", state.form);
    fd.append("regime", state.regime);
    const r = await api(`/api/session/${state.sid}/build`, { method: "POST", body: fd });
    state.result = r;
    renderResults(r);
    status.textContent = "";
    $("#step-results").scrollIntoView({ behavior: "smooth" });
  } catch (e) {
    status.textContent = "Failed: " + e.message;
  }
  btn.disabled = false;
}

function renderResults(r) {
  $("#step-results").classList.remove("hidden");
  const errors = r.schema_errors.length + r.validation.filter((f) => f.severity === "error").length;
  const banner = $("#result-banner");
  if (errors === 0) {
    banner.innerHTML = `<div class="banner ok">✓ ${esc(r.form)} generated and schema-valid for AY 2026-27. Ready for Winman import — review the warnings below.</div>`;
  } else {
    banner.innerHTML = `<div class="banner bad">⚠ ${esc(r.form)} generated with ${errors} issue(s) that should be fixed before filing. The JSON is still downloadable.</div>`;
  }

  const rev = r.review, a = rev.assessee, inc = rev.income;
  $("#r-assessee").innerHTML =
    row("Name", a.name || "—") + row("PAN", a.pan || "—") + row("DOB", a.dob || "—") +
    row("Status / Residential", `${a.status} / ${a.residential_status}`) +
    row("Address", a.address || "—") +
    row("Bank accounts", (a.bank_accounts || []).map((b) => b.bank).filter(Boolean).join(", ") || "—") +
    row("Regime", r.regime);

  $("#r-income").innerHTML =
    row("Salary", inr(inc.salary)) + row("House property", inr(inc.house_property)) +
    row("Other sources", inr(inc.other_sources)) +
    (inc.business ? row("Business / profession", inr(inc.business)) : "") +
    `<div class="sub">salary gross ${esc(inr(inc.salary_detail.gross))}, exempt u/s 10 ${esc(inr(inc.salary_detail.exempt_us10))}, std ded ${esc(inr(inc.salary_detail.std_deduction))}</div>` +
    rowTotal("Gross Total Income", inr(inc.gross_total_income));

  const d = rev.deductions;
  $("#r-deductions").innerHTML = Object.keys(d).length
    ? Object.entries(d).map(([k, v]) => row(k, inr(v))).join("") + rowTotal("Total", inr(rev.deductions_total))
    : `<div class="hint">None</div>`;

  const t = rev.taxes_paid;
  $("#r-taxes").innerHTML =
    row("TDS", inr(t.tds)) + row("Advance tax", inr(t.advance_tax)) +
    row("Self-assessment", inr(t.self_assessment)) +
    `<div class="sub">${esc(t.tds_entries)} TDS entr(ies), ${esc(t.challans)} challan(s)</div>`;

  $("#r-disclosure").innerHTML =
    row("Schedule AL", rev.schedule_al ? "populated" : "empty") +
    row("Schedule FA", rev.schedule_fa ? "populated" : "empty");

  const allFindings = [
    ...r.schema_errors.map((e) => ({ severity: "error", code: "SCHEMA", message: e.path + " — " + e.message })),
    ...r.validation,
  ];
  $("#r-validation").innerHTML = findingsHtml(allFindings, "No cross-field issues found.");

  $("#r-warnings").innerHTML = r.warnings.length
    ? r.warnings.map((w) => `<div class="finding ${String(w).startsWith("⚠") ? "warning" : "info"}"><span>${esc(w)}</span></div>`).join("")
    : `<div class="empty">None.</div>`;

  $("#r-unmapped").innerHTML = rev.unmapped.length
    ? rev.unmapped.map((u) => `<div class="finding warning"><span class="code">${esc(u.head || "?")}</span><span>${esc(u.label)} = ${esc(inr(u.amount))}</span></div>`).join("")
    : `<div class="empty">All computation amounts were placed.</div>`;

  $("#r-json").textContent = JSON.stringify(r.json, null, 2);
}

const row = (k, v) => `<div class="row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`;
const rowTotal = (k, v) => `<div class="row total"><span>${esc(k)}</span><span>${esc(v)}</span></div>`;
function findingsHtml(list, emptyMsg) {
  if (!list.length) return `<div class="empty">${esc(emptyMsg)}</div>`;
  return list.map((f) =>
    `<div class="finding ${esc(f.severity)}"><span class="code">${esc(f.code)}</span><span>${esc(f.message)}</span></div>`).join("");
}

function download() {
  if (!state.result) return;
  window.location = `/api/session/${state.sid}/download`;
}

init();
