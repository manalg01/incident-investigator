/* R.C.A — Incident Investigator dashboard (vanilla JS, no build step, no network beyond the local API). */
"use strict";

/* ------------------------------------------------------------------ helpers */
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtInt = (n) => (n == null ? "—" : Number(n).toLocaleString("en-US"));
const pct = (v) => (v == null || isNaN(v) ? "—" : `${(v * 100).toFixed(1)}%`);
function fmtNum(v) {
  if (v == null || isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return (v / 1e9).toFixed(2) + "G";
  if (a >= 1e6) return (v / 1e6).toFixed(2) + "M";
  if (a >= 1e4) return (v / 1e3).toFixed(1) + "k";
  if (a >= 100) return v.toFixed(0);
  if (a >= 10) return v.toFixed(1);
  if (a >= 1) return v.toFixed(2);
  if (a === 0) return "0";
  return v.toPrecision(2);
}
const fmtZ = (z) => (z == null ? "—" : (z > 0 ? "+" : "") + (Math.abs(z) >= 100 ? z.toFixed(0) : z.toFixed(1)));
const onsetSec = (o) => (o == null ? null : typeof o === "number" ? o : parseInt(String(o).replace("T", "").replace("s", ""), 10));
const fmtT = (s) => (s == null ? "—" : `T${s >= 0 ? "+" : ""}${s}s`);

const ICONS = {
  radar: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12l6-6"/>',
  wave: '<path d="M2 12h3l3-7 4 14 3-9 2 2h5"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  doc: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M8 13h8M8 17h6"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/>',
  flow: '<rect x="2" y="9" width="5" height="6" rx="1"/><rect x="17" y="9" width="5" height="6" rx="1"/><rect x="9.5" y="3" width="5" height="6" rx="1"/><rect x="9.5" y="15" width="5" height="6" rx="1"/><path d="M7 12h3M14 12h3M12 9v6"/>',
  "chevron-left": '<path d="M15 18l-6-6 6-6"/>',
  "chevron-right": '<path d="M9 18l6-6-6-6"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  send: '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4z"/>',
  check: '<path d="M20 6L9 17l-5-5"/>',
  alert: '<path d="M12 3l10 18H2z"/><path d="M12 10v4M12 18h.01"/>',
  ban: '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
  copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
};
const icon = (name) => `<i data-icon="${name}"><svg viewBox="0 0 24 24">${ICONS[name] || ""}</svg></i>`;
function hydrateIcons(root = document) {
  $$("i[data-icon]", root).forEach((el) => { if (!el.firstChild) el.innerHTML = `<svg viewBox="0 0 24 24">${ICONS[el.dataset.icon] || ""}</svg>`; });
}

// CVD-validated categorical order (dark-surface steps). Colour follows the entity, never its rank.
const PALETTE = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
const STATUS = { good: "#0aac23", warning: "#fbb315", serious: "#f18a59", critical: "#dc3c3d" };

async function api(url, opts = {}) {
  const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
  let body = null;
  try { body = await res.json(); } catch { /* not json */ }
  if (!res.ok) throw new Error((body && (body.detail || body.message)) || `${res.status} ${res.statusText}`);
  return body;
}

function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), 2200);
}

/* ------------------------------------------------------------------ tooltip */
const tip = $("#tooltip");
function showTip(html, x, y) {
  tip.innerHTML = html;
  tip.classList.add("show");
  const r = tip.getBoundingClientRect();
  let left = x + 14, top = y + 14;
  if (left + r.width > innerWidth - 8) left = x - r.width - 14;
  if (top + r.height > innerHeight - 8) top = y - r.height - 14;
  tip.style.left = `${Math.max(8, left)}px`;
  tip.style.top = `${Math.max(8, top)}px`;
}
const hideTip = () => tip.classList.remove("show");
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-tip]");
  if (el) showTip(el.dataset.tip, e.clientX, e.clientY);
});
document.addEventListener("mousemove", (e) => { if (e.target.closest("[data-tip]")) showTip(e.target.closest("[data-tip]").dataset.tip, e.clientX, e.clientY); });
document.addEventListener("mouseout", (e) => { if (e.target.closest("[data-tip]")) hideTip(); });

/* ------------------------------------------------------------------ state */
const saved = JSON.parse(localStorage.getItem("rca-state") || "{}");
const state = {
  config: null, cases: [], health: null,
  caseIdx: saved.caseIdx ?? 0,
  provider: saved.provider ?? null,
  sources: new Set(saved.sources ?? ["metrics", "traces", "logs"]),
  reveal: saved.reveal ?? false,
  collapsed: saved.collapsed ?? false,
  chatOpen: false,
  view: "overview",
  result: null, loading: false, error: null, requestId: 0,
  hidden: new Set(), chartMode: "z",
  anomalyFilter: "",
  evals: null, selectedRun: saved.selectedRun ?? null, caseFilter: "all",
  chats: {}, chatBusy: false,
};
function persist() {
  localStorage.setItem("rca-state", JSON.stringify({
    caseIdx: state.caseIdx, provider: state.provider, sources: [...state.sources], reveal: state.reveal,
    collapsed: state.collapsed, selectedRun: state.selectedRun,
  }));
}
const sourcesParam = () => ["metrics", "traces", "logs"].filter((s) => state.sources.has(s)).join(",");
const resultKey = () => `${state.caseIdx}|${state.provider}|${sourcesParam()}`;
const caseName = (i) => {
  const c = state.cases[i];
  if (!c) return "—";
  return state.reveal ? c.label : `INC-${String(i + 1).padStart(3, "0")}`;
};

/* ------------------------------------------------------------------ chrome */
function renderControls() {
  const sel = $("#caseSelect");
  sel.innerHTML = state.cases.map((c, i) => `<option value="${i}">${esc(caseName(i))}${state.reveal ? "" : `  · rep ${c.repetition}`}</option>`).join("");
  sel.value = state.caseIdx;
  $("#crumbCase").textContent = caseName(state.caseIdx);

  const health = state.health || {};
  const ollamaOn = health.ollama?.reachable;
  const allProviders = state.config.all_providers || state.config.providers;
  $("#providerSeg").innerHTML = allProviders.map((p) => {
    if (!state.config.providers.includes(p)) {     // e.g. Ollama on the hosted demo: shown, but explained
      const why = p === "ollama"
        ? "Ollama runs a local model on your own computer, so the hosted demo cannot reach it. Clone the project and run python app.py to use it."
        : `${p} is not available on this server`;
      return `<button role="radio" aria-checked="false" aria-disabled="true" class="unavailable" data-p="${p}" title="${esc(why)}"><span class="dot off"></span>${p}</button>`;
    }
    let dot = "";
    if (p === "ollama") dot = `<span class="dot ${ollamaOn ? "on" : "off"}"></span>`;
    if (p === "gemini") dot = `<span class="dot ${health.gemini_key_set ? "on" : "idle"}"></span>`;
    const title = p === "none" ? "Statistics only, no AI" : `${p}: ${state.config.models[p]}`;
    return `<button role="radio" aria-checked="${state.provider === p}" class="${state.provider === p ? "on" : ""}" data-p="${p}" title="${esc(title)}">${dot}${p}</button>`;
  }).join("");
  $$("#sourceChips button").forEach((b) => b.classList.toggle("on", state.sources.has(b.dataset.src)));
  $("#revealToggle").checked = state.reveal;
  $("#shell").classList.toggle("collapsed", state.collapsed);
  $("#shell").classList.toggle("chat-open", state.chatOpen);

  const hasOllama = state.config.providers.includes("ollama");
  $("#engineStatus").innerHTML = `
    ${hasOllama ? `<div class="row" title="Ollama ${ollamaOn ? "reachable" : "not reachable"}"><span class="dot ${ollamaOn ? "on" : "off"}"></span><span class="label">ollama · ${esc(health.ollama_model || "")}</span></div>` : ""}
    <div class="row" title="Gemini API key ${health.gemini_key_set ? "set" : "not set"}"><span class="dot ${health.gemini_key_set ? "on" : "idle"}"></span><span class="label">gemini · ${health.gemini_key_set ? esc(health.gemini_model) : "no key"}</span></div>
    <div class="row"><span class="dot on"></span><span class="label">${state.cases.length} incidents loaded</span></div>${state.config?.dataset === "snapshot" ? `<div class="row" title="Precomputed steps 1-3 for all incidents: the 8 GB raw dataset is not on this server. Ollama (local AI) and running evaluations need the local install; Gemini works here."><span class="dot warn"></span><span class="label">hosted demo · precomputed</span></div>` : ""}`;
}

function setStatus(kind, html) {
  const el = $("#statusStrip");
  el.className = `status-strip ${kind ? "show " + kind : ""}`;
  el.innerHTML = html || "";
  hydrateIcons(el);
  $("#retryAI", el)?.addEventListener("click", () => investigate(true));
}

function tick() {
  $("#clock").textContent = new Date().toLocaleTimeString("en-GB");
}

/* ------------------------------------------------------------------ data flow */
async function investigate(retry = false) {
  const id = ++state.requestId;
  clearTimeout(pollAI._t);
  state.loading = true;
  state.error = null;
  const started = Date.now();
  render();
  const timer = setInterval(() => {
    const el = $("#loaderElapsed");
    if (el) el.textContent = `${((Date.now() - started) / 1000).toFixed(0)}s elapsed`;
    const steps = $$("#loaderSteps div");
    const secs = (Date.now() - started) / 1000;
    const stage = secs < 0.8 ? 0 : secs < 2 ? 1 : secs < 3.5 ? 2 : secs < 4.5 ? 3 : 4;
    steps.forEach((s, i) => { s.className = i < stage ? "done" : i === stage ? "now" : ""; });
  }, 250);
  try {
    const result = await api("/api/analyze", {
      method: "POST",
      body: JSON.stringify({ case: state.caseIdx, provider: state.provider, sources: sourcesParam(), retry }),
    });
    if (id !== state.requestId) return;
    state.result = result;
    state.hidden = new Set();
    if (result.mode === "ai-pending" && result.ai_job?.status !== "error") pollAI(id);
  } catch (err) {
    if (id !== state.requestId) return;
    state.error = err.message;
    state.result = null;
  } finally {
    clearInterval(timer);
    if (id === state.requestId) { state.loading = false; render(); }
  }
}

async function pollAI(id) {
  clearTimeout(pollAI._t);
  if (id !== state.requestId) return;
  let st;
  try {
    st = await api(`/api/ai/status?case=${state.caseIdx}&provider=${state.provider}&sources=${sourcesParam()}`);
  } catch {
    pollAI._t = setTimeout(() => pollAI(id), 3000);
    return;
  }
  if (id !== state.requestId || !state.result) return;
  if (st.status === "done") {
    state.result = st.result;
    toast(`AI diagnosis ready · ${st.result.report.ranked_causes[0]?.service || "—"}`);
    render();
    return;
  }
  if (st.status === "error") {
    state.result.ai_job = st;
    state.result.ai_error = st.error;
    updateStatusStrip();
    return;
  }
  if (st.status === "cancelled" || st.status === "idle") {   // e.g. server restarted: ask again
    investigate();
    return;
  }
  state.result.ai_job = st;
  updateStatusStrip();
  pollAI._t = setTimeout(() => pollAI(id), 2000);
}

function updateStatusStrip() {
  const r = state.result;
  if (state.error) return setStatus("err", `${icon("alert")} ${esc(state.error)}`);
  if (!r) return setStatus(null);
  if (r.mode === "ai-pending" && !r.ai_error) {
    const j = r.ai_job || {};
    const model = esc(r.model);
    const local = r.provider === "ollama" ? " — a local model usually needs 2–4 min per incident on this computer" : "";
    return setStatus("info", j.status === "queued"
      ? `<span class="spin"></span><span>Waiting for the previous AI call to stop, then ${model} starts on this incident…</span>`
      : `<span class="spin"></span><span>${model} is investigating this incident · <b>${Math.round(j.elapsed || 0)}s</b>${local}. The statistics-only ranking is shown until it finishes; you can browse meanwhile.</span>`);
  }
  if (r.ai_error) return setStatus("warn", `${icon("alert")} AI call failed, so the statistics-only report is shown: ${esc(r.ai_error)} <button class="btn btn-ghost" id="retryAI" style="margin-left:auto">${icon("refresh")} Retry AI</button>`);
  if (r.guardrail_problems?.length) return setStatus("warn", `${icon("shield")} Guardrails flagged ${r.guardrail_problems.length} problem(s) in the AI answer — see AI Report.`);
  setStatus(null);
}

/* ------------------------------------------------------------------ routing */
const VIEWS = { overview: viewOverview, timeline: viewTimeline, anomalies: viewAnomalies, report: viewReport, evaluation: viewEvaluation, pipeline: viewPipeline };
function route() {
  const v = (location.hash.replace("#/", "") || "overview").split("?")[0];
  state.view = VIEWS[v] ? v : "overview";
  $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === state.view));
  render();
}

function render() {
  renderControls();
  updateStatusStrip();
  const content = $("#content");
  hideTip();
  if (state.view === "evaluation") { content.innerHTML = viewEvaluation(); afterEvaluation(); hydrateIcons(content); return; }
  if (state.loading) { content.innerHTML = loadingView(); hydrateIcons(content); return; }
  if (!state.cases.length) {
    const c = state.config || {};
    content.innerHTML = c.hosted
      ? `<div class="empty">No incidents on this server.<br>The raw dataset is never deployed; the app needs the precomputed <b>snapshot/</b> folder${c.snapshot_found ? "" : `, which is missing at <b>${esc(c.snapshot_dir)}</b>`}.<br>Run <b>python scripts/make_snapshot.py</b>, commit <b>snapshot/</b> and <b>vercel.json</b> (it bundles the folder), push, and redeploy.</div>`
      : `<div class="empty">No dataset found at <b>${esc(c.data_dir)}</b>.<br>Extract RE2-OB.zip into data/RE2-OB and restart (or run scripts/make_snapshot.py on a machine that has it).</div>`;
    return;
  }
  if (!state.result) { content.innerHTML = `<div class="empty">${state.error ? esc(state.error) : "Pick an incident to investigate."}</div>`; return; }
  content.innerHTML = VIEWS[state.view]();
  hydrateIcons(content);
  const after = { overview: afterOverview, timeline: afterTimeline, anomalies: afterAnomalies, report: afterReport, pipeline: afterPipeline }[state.view];
  if (after) after();
  renderChatContext();
}

function loadingView() {
  const ai = state.provider !== "none";
  const steps = ["Collect · reading metrics, logs, traces", "Normalize · one clock, one naming scheme, Drain3 templates",
    "Detect · z-scores against the 10-minute normal", "Evidence · compressing to an ID'd evidence pack + leak check",
    ai ? `Report · statistics first, ${state.config.models[state.provider]} continues in the background` : "Report · statistics-only ranking"];
  return `<div class="loading"><div class="loader">
    <div class="eyebrow">Investigating ${esc(caseName(state.caseIdx))}</div>
    <div class="loader-title">Running the pipeline</div>
    <div class="scan"></div>
    <div class="loader-steps" id="loaderSteps">${steps.map((s, i) => `<div class="${i === 0 ? "now" : ""}">${String(i + 1).padStart(2, "0")} ${esc(s)}</div>`).join("")}</div>
    <div class="panel-note" id="loaderElapsed">0s elapsed</div>
  </div></div>`;
}

/* ------------------------------------------------------------------ shared bits */
function allItems(r) { return [...r.evidence.metrics, ...r.evidence.traces, ...r.evidence.logs]; }
function itemById(r) { return Object.fromEntries(allItems(r).map((i) => [i.id, i])); }
function citedIds(r) { return new Set(r.report.ranked_causes.flatMap((c) => c.evidence || [])); }
function itemTip(it) {
  if (!it) return "Not in the evidence pack";
  if (it.id.startsWith("L")) return `<div class="tt-title">${esc(it.id)} · log · ${esc(it.kind)}</div><div>${esc(it.service)}</div><div class="dim">${esc(it.template)}</div><div>${it.before_per_min}/min → ${it.after_per_min}/min</div>`;
  return `<div class="tt-title">${esc(it.id)} · ${it.id.startsWith("M") ? "metric" : "trace"}</div><div><b>${esc(it.service)}</b> ${esc(it.signal)}</div><div>normal ${fmtNum(it.normal)} → peak ${fmtNum(it.peak)}</div><div>z ${fmtZ(it.z)} · onset ${esc(it.onset ?? "—")}</div>`;
}
function idChip(id, r, lookup) {
  const it = lookup[id];
  return `<span class="id-chip ${it ? "cited" : "bad"}" data-tip="${esc(itemTip(it))}">${esc(id)}</span>`;
}
function modeTag(r) {
  if (r.mode === "ai") return `<span class="tag accent">${icon("bolt")} AI · ${esc(r.model)}${r.cached ? " · cached" : ""}</span>`;
  if (r.mode === "rules-fallback") return `<span class="tag warn">${icon("alert")} rules (AI failed)</span>`;
  if (r.mode === "ai-pending") return r.ai_error ? `<span class="tag warn">${icon("alert")} statistics only · AI failed</span>`
    : `<span class="tag warn"><span class="spin"></span> statistics only · ${esc(r.model)} running</span>`;
  return `<span class="tag">statistics only</span>`;
}
function truthBox(r) {
  const top = r.report.ranked_causes[0];
  const gt = r.ground_truth;
  if (!state.reveal) return `<div class="truth">${icon("eye")}<span>Ground truth hidden — the system has not been told the answer. Flip the <b>Ground truth</b> switch in the top bar to reveal it.</span></div>`;
  const svcOk = top && top.service === gt.service;
  const faultOk = top && top.fault === gt.fault;
  const inTop3 = r.report.ranked_causes.slice(0, 3).some((c) => c.service === gt.service);
  return `<div class="truth ${svcOk ? "ok" : "miss"}">${icon(svcOk ? "check" : "x")}
    <div>Ground truth <b>${esc(gt.service)} / ${esc(gt.fault)}</b> — service ${svcOk ? "correct (AC@1)" : inTop3 ? "in top 3 (AC@3)" : "missed"},
    fault type ${faultOk ? "correct" : "wrong"}.</div></div>`;
}
function serviceColorMap(r) {
  // Stable colour per entity for this incident, assigned in rank order of first appearance.
  const map = {};
  const order = r.charts.metrics.series.map((s) => s.key);
  order.forEach((k, i) => { map[k] = PALETTE[i % PALETTE.length]; });
  return map;
}

/* ------------------------------------------------------------------ OVERVIEW */
function viewOverview() {
  const r = state.result;
  const causes = r.report.ranked_causes;
  const top = causes[0] || { service: "unknown", fault: "unknown" };
  const agree = r.baseline[0] && r.baseline[0].service === top.service;
  const conf = typeof top.confidence === "number" ? top.confidence : null;
  const st = r.stats;
  const ev = r.evidence;
  const packChars = JSON.stringify(ev).length;
  const tokens = r.usage?.input_tokens ? `${fmtInt(r.usage.input_tokens)}<small>in</small> ${fmtInt(r.usage.output_tokens)}<small>out</small>` : "0";
  const g = r.guardrail_problems || [];
  return `
  <div class="view-head">
    <div><div class="eyebrow">Overview · ${esc(caseName(state.caseIdx))}</div><h1 class="view-title">Probable root cause</h1></div>
    <div class="hero-row">${modeTag(r)}<span class="tag">sources · ${esc(r.sources.replaceAll(",", " + "))}</span></div>
  </div>
  <div class="grid g-12">
    <section class="panel corner span-7"><div class="hero">
      <div class="eyebrow">${r.mode === "ai-pending" ? "Root cause service · statistics only until the AI finishes" : "Root cause service"}</div>
      <div class="hero-service">${esc(top.service)}</div>
      <div class="hero-row">
        <span class="tag fault">fault · ${esc(top.fault)}</span>
        ${agree ? `<span class="tag good">${icon("check")} agrees with statistics baseline</span>` : `<span class="tag warn">${icon("alert")} differs from baseline (${esc(r.baseline[0]?.service || "—")})</span>`}
        ${g.length ? `<span class="tag bad">${icon("shield")} ${g.length} guardrail issue(s)</span>` : r.mode === "ai" ? `<span class="tag good">${icon("shield")} guardrails passed</span>` : ""}
      </div>
      <div class="meter">confidence <div class="meter-track"><div class="meter-fill" style="width:${conf == null ? 0 : conf * 100}%"></div></div><b>${conf == null ? "n/a (no AI)" : pct(conf)}</b></div>
      ${truthBox(r)}
    </div></section>

    <section class="panel span-5">
      <div class="panel-head"><div class="panel-title">Summary</div><span class="panel-note">${esc(r.mode === "ai" ? r.model : "rules")}</span></div>
      <div class="panel-body"><p class="summary-text">${esc(r.report.summary || "No summary returned.")}</p></div>
    </section>

    <div class="span-12 tiles">
      <div class="tile"><div class="eyebrow">Log lines → templates</div><div class="tile-value">${fmtInt(st.log_lines)}</div><div class="tile-sub">${fmtInt(st.log_templates)} Drain3 templates · ${st.log_changes} changed</div></div>
      <div class="tile"><div class="eyebrow">Trace spans</div><div class="tile-value">${fmtInt(st.spans)}</div><div class="tile-sub">${fmtInt(st.error_spans)} error spans · ${st.abnormal_traces} abnormal series</div></div>
      <div class="tile"><div class="eyebrow">Metric signals</div><div class="tile-value">${st.metric_signals}</div><div class="tile-sub">${fmtInt(st.metric_rows)} s sampled · ${st.abnormal_metrics} abnormal</div></div>
      <div class="tile"><div class="eyebrow">Evidence pack</div><div class="tile-value">${fmtInt(packChars)}<small>chars</small></div><div class="tile-sub">${ev.metrics.length}M · ${ev.traces.length}T · ${ev.logs.length}L · leak check ✓</div></div>
      <div class="tile"><div class="eyebrow">Tokens</div><div class="tile-value">${tokens}</div><div class="tile-sub">${r.mode === "ai" ? (r.cached ? "served from cache (free)" : `${r.ai_seconds}s model time`) : "no AI call"}</div></div>
      <div class="tile"><div class="eyebrow">Pipeline time</div><div class="tile-value">${(st.load_seconds + st.detect_seconds).toFixed(1)}<small>s</small></div><div class="tile-sub">load ${st.load_seconds}s · detect ${st.detect_seconds}s</div></div>
    </div>

    <section class="panel span-6">
      <div class="panel-head"><div class="panel-title">${r.mode === "ai" ? "AI ranked causes" : r.mode === "ai-pending" ? "Statistics-only causes (AI running)" : "Rule-based causes"}</div><a class="panel-note" href="#/report">full report →</a></div>
      <div class="panel-body"><div class="rank-list">
        ${causes.length ? causes.map((c, i) => `
          <div class="rank ${i === 0 ? "top" : ""}">
            <div class="rank-n">#${i + 1}</div>
            <div><div class="rank-name">${esc(c.service)}</div><div class="rank-meta">${esc(c.fault)} · ${(c.evidence || []).length} evidence item(s)</div></div>
            <div class="rank-meta">${typeof c.confidence === "number" ? pct(c.confidence) : "—"}</div>
          </div>`).join("") : `<div class="empty">No causes returned.</div>`}
      </div></div>
    </section>

    <section class="panel span-6">
      <div class="panel-head"><div class="panel-title">Statistics-only baseline</div><span class="panel-note">strongest |z| per service · log scale</span></div>
      <div class="panel-body">${baselineBars(r)}</div>
    </section>

    <section class="panel span-12">
      <div class="panel-head"><div class="panel-title">Strongest abnormal signals</div><a class="panel-note" href="#/timeline">open timeline →</a></div>
      <div class="panel-body"><div class="legend" id="ovLegend"></div><div class="chart" id="ovChart"></div></div>
    </section>
  </div>`;
}

function baselineBars(r) {
  const rows = r.baseline.slice(0, 6);
  if (!rows.length) return `<div class="empty">No signal crossed |z| > 3.</div>`;
  const max = Math.log10(1 + Math.max(...rows.map((b) => Math.abs(b.z))));
  const top = r.report.ranked_causes[0]?.service;
  return `<div class="hbars">${rows.map((b) => {
    const w = (Math.log10(1 + Math.abs(b.z)) / max) * 100;
    return `<div class="hbar" data-tip="${esc(`<div class='tt-title'>${b.service}</div>${b.signal} · z ${fmtZ(b.z)} · onset T+${b.onset}s`)}">
      <div class="hbar-label"><b>${esc(b.service)}</b> ${esc(b.signal)}</div>
      <div class="hbar-track"><div class="hbar-fill" style="width:${w}%;background:${b.service === top ? "var(--accent)" : "var(--s1)"}"></div></div>
      <div class="hbar-val">${fmtZ(b.z)}</div></div>`;
  }).join("")}</div>`;
}

function afterOverview() {
  const r = state.result;
  const colors = serviceColorMap(r);
  const series = r.charts.metrics.series.slice(0, 5).map((s) => ({ key: s.key, name: `${s.service} ${s.signal}`, color: colors[s.key], values: s.z }));
  drawLegend($("#ovLegend"), series, () => afterOverview());
  lineChart($("#ovChart"), { t: r.charts.metrics.t, series, scale: "symlog", height: 220, band: [-3, 3], yLabel: "z-score", valueFmt: fmtZ });
}

/* ------------------------------------------------------------------ TIMELINE */
function viewTimeline() {
  const r = state.result;
  return `
  <div class="view-head">
    <div><div class="eyebrow">Timeline · steps 2–3</div><h1 class="view-title">What changed, and when</h1>
    <p class="view-sub">Every signal is put on one clock relative to the alert (red line, T+0). The shaded band is |z| ≤ 3, the normal range learned from the 10 minutes before the alert.</p></div>
  </div>
  <div class="grid g-12">
    <section class="panel span-12">
      <div class="panel-head"><div class="panel-title">Abnormal metric signals · z-score</div><span class="panel-note">symmetric log scale · 5 s rolling median</span></div>
      <div class="panel-body"><div class="legend" id="tlLegend"></div><div class="chart" id="tlChart"></div></div>
    </section>
    <section class="panel span-7">
      <div class="panel-head"><div class="panel-title">Who went wrong first</div><span class="panel-note">earliest |z| > 3 per service after the alert</span></div>
      <div class="panel-body">${onsetWaterfall(r)}</div>
    </section>
    <section class="panel span-5">
      <div class="panel-head"><div class="panel-title">Raw values</div><span class="panel-note">each panel has its own scale</span></div>
      <div class="panel-body"><div class="multiples" id="multiples"></div></div>
    </section>
    <section class="panel span-6">
      <div class="panel-head"><div class="panel-title">Trace p90 latency per service</div><span class="panel-note">ms · log scale · 15 s buckets</span></div>
      <div class="panel-body"><div class="legend" id="trLegend"></div><div class="chart" id="trChart"></div></div>
    </section>
    <section class="panel span-6">
      <div class="panel-head"><div class="panel-title">Log volume per service</div><span class="panel-note">lines per 15 s</span></div>
      <div class="panel-body"><div class="legend" id="lgLegend"></div><div class="chart" id="lgChart"></div></div>
    </section>
  </div>`;
}

function onsetWaterfall(r) {
  const items = [...r.metric_items, ...r.trace_items];
  const first = {};
  items.forEach((it) => {
    const cur = first[it.service];
    if (!cur || it.onset < cur.onset || (it.onset === cur.onset && Math.abs(it.z) > Math.abs(cur.z))) first[it.service] = it;
  });
  const rows = Object.values(first).sort((a, b) => a.onset - b.onset).slice(0, 10);
  if (!rows.length) return `<div class="empty">No anomalies.</div>`;
  const max = 300;
  const cause = r.report.ranked_causes[0]?.service;
  return `<div class="onsets">${rows.map((it) => {
    const x = Math.max(0, Math.min(100, (it.onset / max) * 100));
    return `<div class="onset-row ${it.service === cause ? "cause" : ""}" data-tip="${esc(`<div class='tt-title'>${it.service}</div>first abnormal: ${it.signal}<br>onset T+${it.onset}s · z ${fmtZ(it.z)}`)}">
      <div class="onset-name">${esc(it.service)}</div>
      <div class="onset-track"><div class="onset-bar" style="width:${x}%"></div><div class="onset-dot" style="left:${x}%"></div></div>
      <div class="dim">T+${it.onset}s</div></div>`;
  }).join("")}
  <div class="onset-axis"><div></div><div><span>T+0</span><span>60</span><span>120</span><span>180</span><span>240</span><span>300s</span></div><div></div></div></div>`;
}

function afterTimeline() {
  const r = state.result;
  const colors = serviceColorMap(r);
  const m = r.charts.metrics;
  const series = m.series.map((s) => ({ key: s.key, name: `${s.service} ${s.signal}`, color: colors[s.key], values: s.z }));
  const draw = () => lineChart($("#tlChart"), { t: m.t, series, scale: "symlog", height: 320, band: [-3, 3], yLabel: "z-score", valueFmt: fmtZ });
  drawLegend($("#tlLegend"), series, draw);
  draw();

  $("#multiples").innerHTML = m.series.slice(0, 6).map((s, i) => `
    <div class="multiple"><div class="multiple-head"><span><b>${esc(s.service)}</b> ${esc(s.signal)}</span><span>peak ${fmtNum(Math.max(...s.raw.filter((v) => v != null)))}</span></div><div class="chart" id="mult${i}"></div></div>`).join("");
  m.series.slice(0, 6).forEach((s, i) => lineChart($(`#mult${i}`), {
    t: m.t, series: [{ key: s.key, name: `${s.service} ${s.signal}`, color: colors[s.key], values: s.raw }],
    scale: "linear", height: 92, compact: true, valueFmt: fmtNum,
  }));

  const tr = r.charts.traces;
  const svcOrder = Object.keys(tr.latency).sort((a, b) => (r.stats.spans_per_service[b] || 0) - (r.stats.spans_per_service[a] || 0));
  const trSeries = svcOrder.slice(0, 8).map((s, i) => ({ key: "tr-" + s, name: s, color: PALETTE[i], values: tr.latency[s] }));
  const drawTr = () => lineChart($("#trChart"), { t: tr.t, series: trSeries, scale: "log", height: 240, valueFmt: (v) => fmtNum(v) + " ms" });
  drawLegend($("#trLegend"), trSeries, drawTr);
  drawTr();

  const lg = r.charts.logs;
  const lgOrder = Object.keys(lg.series).sort((a, b) => (r.stats.logs_per_service[b] || 0) - (r.stats.logs_per_service[a] || 0));
  const lgSeries = lgOrder.slice(0, 8).map((s, i) => ({ key: "lg-" + s, name: s, color: PALETTE[i], values: lg.series[s] }));
  const drawLg = () => lineChart($("#lgChart"), { t: lg.t, series: lgSeries, scale: "linear", height: 240, valueFmt: fmtInt });
  drawLegend($("#lgLegend"), lgSeries, drawLg);
  drawLg();
}

/* ------------------------------------------------------------------ ANOMALIES */
function viewAnomalies() {
  const r = state.result;
  const ev = r.evidence;
  const services = [...new Set(allItems(r).map((i) => i.service))].sort();
  const f = state.anomalyFilter;
  return `
  <div class="view-head">
    <div><div class="eyebrow">Anomalies · step 3 → 4</div><h1 class="view-title">The evidence pack</h1>
    <p class="view-sub">This is exactly what the AI receives — nothing else. Rows with an orange edge were cited by the diagnosis. IDs let every claim be checked.</p></div>
    <div class="filterbar"><button class="pill ${!f ? "on" : ""}" data-svc="">all services</button>${services.map((s) => `<button class="pill ${f === s ? "on" : ""}" data-svc="${esc(s)}">${esc(s)}</button>`).join("")}</div>
  </div>
  <div class="grid g-12">
    <section class="panel span-12"><div class="panel-head"><div class="panel-title">Metric anomalies</div><span class="panel-note">${ev.metrics.length} items · top ${state.config.thresholds ? 15 : ""} by |z|</span></div>
      <div class="table-wrap">${evidenceTable(ev.metrics, "metric", r)}</div></section>
    <section class="panel span-12"><div class="panel-head"><div class="panel-title">Trace anomalies</div><span class="panel-note">${ev.traces.length} items · per-service p90 latency and errors</span></div>
      <div class="table-wrap">${evidenceTable(ev.traces, "trace", r)}</div></section>
    <section class="panel span-12"><div class="panel-head"><div class="panel-title">Log pattern changes</div><span class="panel-note">${ev.logs.length} items · Drain3 templates · new / spike / disappeared / service-quiet</span></div>
      <div class="table-wrap">${logTable(ev.logs, r)}</div></section>
    <section class="panel span-12"><div class="panel-head"><div class="panel-title">Raw evidence pack (JSON)</div>
      <div class="hero-row"><span class="tag good">${icon("shield")} leak check passed</span><span class="panel-note">${fmtInt(JSON.stringify(ev).length)} chars</span><button class="btn btn-ghost" id="copyPack">${icon("copy")} copy</button></div></div>
      <pre class="code" id="packJson"></pre></section>
  </div>`;
}

function evidenceTable(items, kind, r) {
  const cited = citedIds(r);
  const rows = items.filter((i) => !state.anomalyFilter || i.service === state.anomalyFilter);
  if (!rows.length) return `<div class="empty">No ${kind} anomalies${state.anomalyFilter ? " for this service" : ""}${!state.sources.has(kind + "s") ? " (source disabled for this run)" : ""}.</div>`;
  const maxZ = Math.log10(1 + Math.max(...items.map((i) => Math.abs(i.z))));
  return `<table><thead><tr><th>ID</th><th>Service</th><th>Signal</th><th class="num">Normal</th><th class="num">Peak</th><th class="num">z-score</th><th class="num">Onset</th><th>Cited</th></tr></thead><tbody>
    ${rows.map((i) => `<tr class="${cited.has(i.id) ? "cited" : ""}">
      <td><span class="id-chip ${cited.has(i.id) ? "cited" : ""}">${i.id}</span></td><td>${esc(i.service)}</td><td>${esc(i.signal)}</td>
      <td class="num">${fmtNum(i.normal)}</td><td class="num">${fmtNum(i.peak)}</td>
      <td class="num"><div class="zcell"><div class="zbar ${i.z < 0 ? "neg" : ""}" style="width:${(Math.log10(1 + Math.abs(i.z)) / maxZ) * 90}px"></div>${fmtZ(i.z)}</div></td>
      <td class="num">${esc(i.onset ?? "—")}</td><td>${cited.has(i.id) ? '<span class="good-text">● cited</span>' : '<span class="dim">—</span>'}</td></tr>`).join("")}
  </tbody></table>`;
}

function logTable(items, r) {
  const cited = citedIds(r);
  const rows = items.filter((i) => !state.anomalyFilter || i.service === state.anomalyFilter);
  if (!rows.length) return `<div class="empty">No log pattern changes${state.anomalyFilter ? " for this service" : ""}${!state.sources.has("logs") ? " (logs disabled for this run)" : " — log volumes and templates stayed normal"}.</div>`;
  return `<table><thead><tr><th>ID</th><th>Service</th><th>Kind</th><th>Template</th><th class="num">Before /min</th><th class="num">After /min</th><th class="num">Onset</th><th>Cited</th></tr></thead><tbody>
    ${rows.map((i) => `<tr class="${cited.has(i.id) ? "cited" : ""}"><td><span class="id-chip ${cited.has(i.id) ? "cited" : ""}">${i.id}</span></td><td>${esc(i.service)}</td>
      <td><span class="tag ${i.kind === "new" || i.kind === "service-quiet" ? "warn" : ""}">${esc(i.kind)}</span></td><td class="template">${esc(i.template)}</td>
      <td class="num">${i.before_per_min}</td><td class="num">${i.after_per_min}</td><td class="num">${esc(i.onset ?? "—")}</td>
      <td>${cited.has(i.id) ? '<span class="good-text">● cited</span>' : '<span class="dim">—</span>'}</td></tr>`).join("")}
  </tbody></table>`;
}

function highlightJson(obj) {
  return esc(JSON.stringify(obj, null, 2))
    .replace(/(&quot;[^&]*?&quot;)(\s*:)/g, '<span class="k">$1</span>$2')
    .replace(/:\s(&quot;.*?&quot;)/g, ': <span class="s">$1</span>')
    .replace(/:\s(-?\d+\.?\d*(e[+-]?\d+)?)/gi, ': <span class="n">$1</span>');
}

function afterAnomalies() {
  const r = state.result;
  $("#packJson").innerHTML = highlightJson(r.evidence);
  $$(".filterbar .pill").forEach((b) => b.addEventListener("click", () => { state.anomalyFilter = b.dataset.svc; render(); }));
  $("#copyPack").addEventListener("click", () => navigator.clipboard.writeText(JSON.stringify(r.evidence, null, 2)).then(() => toast("Evidence pack copied")));
}

/* ------------------------------------------------------------------ REPORT */
function viewReport() {
  const r = state.result;
  const rep = r.report;
  const lookup = itemById(r);
  const g = r.guardrail_problems || [];
  return `
  <div class="view-head">
    <div><div class="eyebrow">AI Report · step 5</div><h1 class="view-title">Investigation report</h1>
    <p class="view-sub">${esc(rep.summary)}</p></div>
    <div class="hero-row">${modeTag(r)}
      ${r.usage?.input_tokens ? `<span class="tag">${fmtInt(r.usage.input_tokens)} in · ${fmtInt(r.usage.output_tokens)} out tokens</span>` : ""}
      <a class="btn btn-accent" href="/api/report.md?case=${state.caseIdx}&provider=${state.provider}&sources=${sourcesParam()}&reveal=${state.reveal}" download>${icon("download")} Download report (.md)</a>
    </div>
  </div>
  <div class="grid g-12">
    <div class="span-8" style="display:flex;flex-direction:column;gap:14px">
      ${rep.ranked_causes.map((c, i) => `
        <section class="cause-card ${i === 0 ? "first" : ""}">
          <div class="cause-top"><span class="cause-rank">#${i + 1}</span><span class="cause-name">${esc(c.service)}</span>
            <span class="tag fault">${esc(c.fault)}</span>
            ${r.candidates.includes(c.service) ? "" : `<span class="tag bad">${icon("ban")} not a known service</span>`}
            <div class="meter" style="margin-left:auto;min-width:200px">${typeof c.confidence === "number" ? `<div class="meter-track"><div class="meter-fill" style="width:${c.confidence * 100}%"></div></div><b>${pct(c.confidence)}</b>` : "confidence n/a"}</div>
          </div>
          <p class="cause-reason">${esc(c.reasoning || "—")}</p>
          <div class="chips-row"><span class="eyebrow" style="align-self:center">evidence</span>${(c.evidence || []).map((id) => idChip(id, r, lookup)).join("") || '<span class="bad-text mono">none cited</span>'}</div>
        </section>`).join("") || `<div class="panel"><div class="empty">No ranked causes.</div></div>`}
      <section class="panel"><div class="panel-head"><div class="panel-title">Suggested actions</div></div>
        <div class="panel-body"><ul class="list">${rep.suggested_actions.map((a) => `<li>${esc(a)}</li>`).join("") || "<li>—</li>"}</ul></div></section>
      <section class="panel"><div class="panel-head"><div class="panel-title">How to confirm</div></div>
        <div class="panel-body"><ul class="list">${rep.how_to_confirm.map((a) => `<li>${esc(a)}</li>`).join("") || "<li>—</li>"}</ul></div></section>
    </div>
    <div class="span-4" style="display:flex;flex-direction:column;gap:14px">
      <section class="panel"><div class="panel-head"><div class="panel-title">Incident timeline</div></div>
        <div class="panel-body"><div class="vtimeline">${rep.timeline.map((t) => `<div class="vt-item"><div class="vt-time">${esc(t.time || "")}</div><div class="vt-dot"></div><div class="vt-text">${linkIds(esc(t.event))}</div></div>`).join("") || '<div class="empty">No timeline.</div>'}</div></div></section>
      <section class="panel"><div class="panel-head"><div class="panel-title">Guardrails</div></div>
        <div class="panel-body"><div class="checks">
          ${r.mode !== "ai" ? `<div class="check warn">${icon("alert")}<span>No AI answer to check (statistics-only report).</span></div>` : ""}
          ${r.mode === "ai" ? (g.length ? g.map((p) => `<div class="check bad">${icon("x")}<span>${esc(p)}</span></div>`).join("") : `
            <div class="check ok">${icon("check")}<span>Every service is in the candidate list</span></div>
            <div class="check ok">${icon("check")}<span>Every cited evidence ID exists</span></div>
            <div class="check ok">${icon("check")}<span>Every cause cites evidence</span></div>
            <div class="check ok">${icon("check")}<span>Fault types are from the allowed list</span></div>`) : ""}
          <div class="check ok">${icon("shield")}<span>Leak check: no folder name, case ID or absolute time sent to the AI</span></div>
        </div></div></section>
      <section class="panel"><div class="panel-head"><div class="panel-title">Statistics-only baseline</div></div>
        <div class="panel-body">${baselineBars(r)}</div></section>
    </div>
  </div>`;
}
const linkIds = (html) => html.replace(/\b([MTL]\d{1,2})\b/g, '<span class="ev">$1</span>');
function afterReport() {}

/* ------------------------------------------------------------------ PIPELINE */
function viewPipeline() {
  const r = state.result;
  const st = r.stats;
  const c = state.config.thresholds;
  const packChars = JSON.stringify(r.evidence).length;
  const raw = st.log_lines + st.spans + st.metric_rows * st.metric_signals;
  return `
  <div class="view-head">
    <div><div class="eyebrow">System · ${esc(caseName(state.caseIdx))}</div><h1 class="view-title">The 5-step pipeline</h1>
    <p class="view-sub">Raw logs are never sent to the AI. Statistics find the abnormal signals and compress ${fmtInt(raw)} raw records into a ${fmtInt(packChars)}-character evidence pack; the AI only does what statistics can't — tell cause from symptom and explain it.</p></div>
  </div>
  <div class="flow">
    <div class="flow-step"><div class="flow-n">01</div><div class="flow-name">Collect</div><div class="flow-file">src/loader.py</div>
      <div class="muted">metrics, logs, traces and the alert time</div><div class="flow-stat">${fmtNum(raw)}<small>raw records</small></div></div>
    <div class="flow-step"><div class="flow-n">02</div><div class="flow-name">Normalize</div><div class="flow-file">loader.py · logparse.py</div>
      <div class="muted">one clock (Unix s), one naming scheme, Drain3 templates</div><div class="flow-stat">${fmtInt(st.log_lines)} → ${st.log_templates}<small>log lines → templates</small></div></div>
    <div class="flow-step"><div class="flow-n">03</div><div class="flow-name">Detect</div><div class="flow-file">src/anomaly.py</div>
      <div class="muted">z-score vs the ${c.normal_minutes}-min normal, |z| > ${c.z}</div><div class="flow-stat">${st.abnormal_metrics + st.abnormal_traces + st.log_changes}<small>abnormal signals</small></div></div>
    <div class="flow-step"><div class="flow-n">04</div><div class="flow-name">Investigate</div><div class="flow-file">evidence.py · llm.py</div>
      <div class="muted">evidence pack + leak check → ${esc(r.mode === "ai" ? r.model : "rules")} → guardrails</div><div class="flow-stat">${fmtInt(packChars)}<small>chars sent · ${r.guardrail_problems.length} guardrail issues</small></div></div>
    <div class="flow-step"><div class="flow-n">05</div><div class="flow-name">Report</div><div class="flow-file">app.py · evaluate.py</div>
      <div class="muted">dashboard, Markdown report, accuracy vs ground truth</div><div class="flow-stat">${esc(r.report.ranked_causes[0]?.service || "—")}<small>probable root cause</small></div></div>
  </div>
  <div class="grid g-12" style="margin-top:14px">
    <section class="panel span-4"><div class="panel-head"><div class="panel-title">Configuration</div><span class="panel-note">src/config.py · .env</span></div>
      <div class="panel-body"><dl class="kv">
        <dt>normal window</dt><dd>${c.normal_minutes} min before alert</dd>
        <dt>search window</dt><dd>${c.after_minutes} min after alert</dd>
        <dt>z threshold</dt><dd>|z| > ${c.z} (3-sigma rule)</dd>
        <dt>smoothing</dt><dd>${c.smooth_seconds} s rolling median</dd>
        <dt>log spike</dt><dd>≥ ${c.log_spike_ratio}× rate</dd>
        <dt>engine</dt><dd>${esc(state.provider)} · ${esc(state.config.models[state.provider])}</dd>
        <dt>sources</dt><dd>${esc(r.sources)}</dd>
        <dt>data</dt><dd>${esc(state.config.data_dir)}</dd>
      </dl></div></section>
    <section class="panel span-4"><div class="panel-head"><div class="panel-title">Log lines per service</div></div>
      <div class="panel-body">${volumeBars(st.logs_per_service)}</div></section>
    <section class="panel span-4"><div class="panel-head"><div class="panel-title">Trace spans per service</div></div>
      <div class="panel-body">${volumeBars(st.spans_per_service)}</div></section>
  </div>`;
}
function volumeBars(obj) {
  const rows = Object.entries(obj || {}).sort((a, b) => b[1] - a[1]).slice(0, 10);
  if (!rows.length) return `<div class="empty">None.</div>`;
  const max = rows[0][1];
  return `<div class="hbars">${rows.map(([k, v]) => `<div class="hbar" style="grid-template-columns:130px 1fr 64px"><div class="hbar-label"><b>${esc(k)}</b></div>
    <div class="hbar-track"><div class="hbar-fill" style="width:${(v / max) * 100}%"></div></div><div class="hbar-val">${fmtNum(v)}</div></div>`).join("")}</div>`;
}
function afterPipeline() {}

/* ------------------------------------------------------------------ EVALUATION */
function runLabel(s) {
  const src = (s.sources || "").split(",").map((x) => x[0]?.toUpperCase()).join("+");
  const who = s.provider === "none" ? "Statistics-only baseline" : `${s.provider === "gemini" ? "Gemini" : "Ollama"} · ${s.model}`;
  return { who, src: src || "?", scope: s.limit || s.filter ? `${s.filter ? "filter " + s.filter : ""}${s.limit ? " first " + s.limit : ""}` : "all" };
}

function viewEvaluation() {
  if (!state.evals) return `<div class="loading"><div class="loader"><div class="loader-title">Loading results</div><div class="scan"></div></div></div>`;
  const runs = state.evals;
  const sel = runs.find((x) => x.name === state.selectedRun) || runs[0];
  if (sel) state.selectedRun = sel.name;
  return `
  <div class="view-head">
    <div><div class="eyebrow">Evaluation · ground truth on ${state.cases.length} incidents</div><h1 class="view-title">How often is it right?</h1>
    <p class="view-sub">AC@1 = the true service is ranked first; AC@3 = it is in the top three (the RCAEval paper's metric). Every AI run is compared with the statistics-only baseline on the same cases.</p></div>
  </div>
  <div class="grid g-12">
    <section class="panel span-12"><div class="panel-head"><div class="panel-title">Results table</div><span class="panel-note">click a row to inspect it · results/summary_*.json</span></div>
      <div class="table-wrap">${runs.length ? comparisonTable(runs, sel) : `<div class="empty">No results yet. ${state.config.can_evaluate ? "Start a run below, or: " : "Run on your own computer: "}python scripts/evaluate.py --provider none</div>`}</div></section>
    ${sel ? runDetail(sel) : ""}
    ${state.config.can_evaluate
      ? `<section class="panel span-12"><div class="panel-head"><div class="panel-title">Run an evaluation</div><span class="panel-note">runs scripts/evaluate.py in the background · AI answers are cached, so re-runs are free</span></div>
      <div class="panel-body">${runForm()}</div></section>`
      : `<section class="panel span-12"><div class="panel-head"><div class="panel-title">Run an evaluation</div><span class="panel-note">local install only</span></div>
      <div class="panel-body"><div class="empty" style="padding:18px">Evaluations re-run the pipeline on the raw dataset (8 GB), which is not on this server, so the results above were computed on a local machine.<br>To add a run: <b>python scripts/evaluate.py --provider gemini</b>, then <b>python scripts/make_snapshot.py</b>, commit and push.</div></div></section>`}
  </div>`;
}

function comparisonTable(runs, sel) {
  return `<table><thead><tr><th>Method</th><th>Data</th><th>Scope</th><th class="num">Cases</th><th class="num">AC@1</th><th class="num">AC@3</th><th class="num">Fault acc.</th>
    <th class="num">Baseline AC@1</th><th class="num">Baseline AC@3</th><th class="num">Baseline fault</th><th class="num">Tokens / case</th><th class="num">Guardrail cases</th><th class="num">Errors</th><th>Finished</th></tr></thead><tbody>
    ${runs.map((run) => {
      const s = run.summary; const l = runLabel(s);
      const delta = s.provider !== "none" && s.ac1 != null && s.baseline_ac1 != null ? s.ac1 - s.baseline_ac1 : null;
      return `<tr data-run="${esc(run.name)}" style="cursor:pointer" class="${sel && sel.name === run.name ? "cited" : ""}">
        <td><b>${esc(l.who)}</b></td><td>${esc(l.src)}</td><td class="dim">${esc(l.scope)}</td><td class="num">${s.cases ?? run.rows.length}</td>
        <td class="num"><b>${pct(s.ac1)}</b>${delta != null ? ` <span class="${delta >= 0 ? "good-text" : "bad-text"}">${delta >= 0 ? "▲" : "▼"}${Math.abs(delta * 100).toFixed(1)}</span>` : ""}</td>
        <td class="num">${pct(s.ac3)}</td><td class="num">${pct(s.fault_ok)}</td><td class="num">${pct(s.baseline_ac1)}</td><td class="num">${pct(s.baseline_ac3)}</td><td class="num">${pct(s.baseline_fault_ok)}</td>
        <td class="num">${s.tokens_per_case != null ? fmtInt(Math.round(s.tokens_per_case)) : "—"}</td><td class="num">${s.guardrail_cases ?? "—"}</td><td class="num">${s.errors ?? "—"}</td>
        <td class="dim">${esc(s.finished_at || "")}</td></tr>`;
    }).join("")}</tbody></table>`;
}

function runDetail(run) {
  const s = run.summary; const l = runLabel(s);
  const isAI = s.provider !== "none";
  const rows = run.rows;
  const filtered = state.caseFilter === "miss" ? rows.filter((x) => !x.ac1) : state.caseFilter === "err" ? rows.filter((x) => x.error) : rows;
  return `
    <div class="span-12 tiles">
      <div class="tile"><div class="eyebrow">${isAI ? "AI" : "Baseline"} AC@1</div><div class="tile-value">${pct(s.ac1)}</div><div class="tile-sub">${l.who}</div></div>
      <div class="tile"><div class="eyebrow">AC@3</div><div class="tile-value">${pct(s.ac3)}</div><div class="tile-sub">true service in top 3</div></div>
      <div class="tile"><div class="eyebrow">Fault-type accuracy</div><div class="tile-value">${pct(s.fault_ok)}</div><div class="tile-sub">top cause's fault matches</div></div>
      ${isAI ? `<div class="tile"><div class="eyebrow">Baseline AC@1</div><div class="tile-value">${pct(s.baseline_ac1)}</div><div class="tile-sub">statistics only, same cases</div></div>
      <div class="tile"><div class="eyebrow">Baseline fault-type</div><div class="tile-value">${pct(s.baseline_fault_ok)}</div><div class="tile-sub">statistics only: right service, often wrong fault</div></div>` : ""}
      <div class="tile"><div class="eyebrow">Tokens</div><div class="tile-value">${fmtNum((s.input_tokens || 0) + (s.output_tokens || 0))}</div><div class="tile-sub">${fmtInt(s.input_tokens || 0)} in · ${fmtInt(s.output_tokens || 0)} out</div></div>
    </div>
    <section class="panel span-6"><div class="panel-head"><div class="panel-title">Accuracy by fault type</div><span class="panel-note">${isAI ? "AI vs statistics baseline (AC@1)" : "AC@1 and AC@3"}</span></div>
      <div class="panel-body"><div class="legend" id="faultLegend"></div><div class="chart" id="faultChart"></div></div></section>
    <section class="panel span-6"><div class="panel-head"><div class="panel-title">Result matrix</div><span class="panel-note">service × fault · 3 repetitions · click to open</span></div>
      <div class="panel-body">${matrix(rows)}
        <div class="legend" style="margin:12px 0 0"><span><span class="mdot ok" style="display:inline-grid;width:14px;height:14px">✓</span> ranked #1</span><span><span class="mdot top3" style="display:inline-grid;width:14px;height:14px">3</span> in top 3</span><span><span class="mdot miss" style="display:inline-grid;width:14px;height:14px">✗</span> missed</span><span><span class="mdot err" style="display:inline-grid;width:14px;height:14px">!</span> error</span></div>
      </div></section>
    <section class="panel span-12"><div class="panel-head"><div class="panel-title">Per-case results</div>
      <div class="filterbar"><button class="pill ${state.caseFilter === "all" ? "on" : ""}" data-cf="all">all ${rows.length}</button><button class="pill ${state.caseFilter === "miss" ? "on" : ""}" data-cf="miss">misses ${rows.filter((x) => !x.ac1).length}</button><button class="pill ${state.caseFilter === "err" ? "on" : ""}" data-cf="err">errors ${rows.filter((x) => x.error).length}</button></div></div>
      <div class="table-wrap" style="max-height:460px;overflow:auto"><table><thead><tr><th>Case</th><th>Truth</th><th>Predicted</th><th>Fault</th><th class="num">AC@1</th><th class="num">AC@3</th><th>Baseline top-3</th><th class="num">Tokens</th><th>Notes</th></tr></thead><tbody>
        ${filtered.map((x) => `<tr data-open="${esc(x.case)}" style="cursor:pointer">
          <td>${esc(x.case)}</td><td>${esc(x.truth_service)} / ${esc(x.truth_fault)}</td>
          <td class="${x.ac1 ? "good-text" : "bad-text"}">${esc(x.predicted_service || "—")}</td>
          <td class="${x.fault_ok ? "good-text" : "dim"}">${esc(x.predicted_fault || "—")}</td>
          <td class="num">${x.ac1 ? "✓" : "✗"}</td><td class="num">${x.ac3 ? "✓" : "✗"}</td><td class="dim">${esc(x.baseline_top3 || "")}</td>
          <td class="num">${x.input_tokens ? fmtInt((x.input_tokens || 0) + (x.output_tokens || 0)) : "—"}</td>
          <td class="${x.error ? "bad-text" : "dim"}">${esc(x.error || x.guardrail_detail || "")}</td></tr>`).join("")}
      </tbody></table></div></section>`;
}

function matrix(rows) {
  const services = [...new Set(rows.map((r) => r.truth_service))].sort();
  const faults = state.config.faults.filter((f) => rows.some((r) => r.truth_fault === f));
  const cell = (svc, f) => rows.filter((r) => r.truth_service === svc && r.truth_fault === f).sort((a, b) => a.case.localeCompare(b.case))
    .map((r) => {
      const cls = r.error ? "err" : r.ac1 ? "ok" : r.ac3 ? "top3" : "miss";
      const glyph = { err: "!", ok: "✓", top3: "3", miss: "✗" }[cls];
      return `<button class="mdot ${cls}" data-open="${esc(r.case)}" data-tip="${esc(`<div class='tt-title'>${r.case}</div>predicted <b>${r.predicted_service || "—"}</b> / ${r.predicted_fault || "—"}${r.error ? "<br>" + r.error : ""}`)}">${glyph}</button>`;
    }).join("");
  return `<div class="matrix-wrap"><div class="matrix" style="grid-template-columns: 104px repeat(${faults.length}, minmax(64px, 1fr))">
    <div></div>${faults.map((f) => `<div class="mh">${esc(f)}</div>`).join("")}
    ${services.map((svc) => `<div class="mr" title="${esc(svc)}">${esc(svc.replace("service", ""))}</div>${faults.map((f) => `<div class="mcell">${cell(svc, f)}</div>`).join("")}`).join("")}
  </div></div>`;
}

function runForm() {
  const st = state.evalStatus || {};
  const running = st.running;
  const pr = st.total ? (st.done / st.total) * 100 : 0;
  return `<div class="form-row">
      <div class="field"><label>Engine</label><select id="evProvider">${state.config.providers.map((p) => `<option ${p === (state.evalProvider || "none") ? "selected" : ""}>${p}</option>`).join("")}</select></div>
      <div class="field"><label>Sources (ablation)</label><select id="evSources">
        ${["metrics,traces,logs", "metrics", "metrics,logs", "metrics,traces"].map((s) => `<option ${s === (state.evalSources || "metrics,traces,logs") ? "selected" : ""} value="${s}">${s.replaceAll(",", " + ")}</option>`).join("")}</select></div>
      <div class="field"><label>Limit</label><input id="evLimit" type="number" min="1" max="${state.cases.length}" placeholder="all" value="${state.evalLimit || ""}"></div>
      <div class="field"><label>Filter</label><input id="evFilter" placeholder="/2 or delay" value="${esc(state.evalFilter || "")}"></div>
      ${running ? `<button class="btn btn-danger" id="evStop">${icon("stop")} Stop</button>` : `<button class="btn btn-accent" id="evStart">${icon("play")} Start run</button>`}
      <span class="panel-note" id="evCost"></span>
    </div>
    <div style="margin-top:14px;display:${st.command ? "block" : "none"}">
      <div class="panel-note" style="margin-bottom:6px">${esc(st.command || "")} · ${running ? `running ${st.done}/${st.total || "?"} · ${st.elapsed}s` : st.returncode === 0 ? "finished" : st.returncode != null ? `exited with code ${st.returncode}` : ""}</div>
      <div class="progress"><div style="width:${running ? pr : st.returncode === 0 ? 100 : pr}%"></div></div>
      <div class="console" id="evConsole" style="margin-top:10px">${esc((st.lines || []).join("\n"))}</div>
    </div>`;
}

async function loadEvals() {
  try { state.evals = await api("/api/evaluations"); }
  catch (err) { state.evals = []; setStatus("err", esc(err.message)); }
  if (state.view === "evaluation") render();
}

function afterEvaluation() {
  if (!state.evals) return;
  const run = state.evals.find((x) => x.name === state.selectedRun);
  $$("tr[data-run]").forEach((tr) => tr.addEventListener("click", () => { state.selectedRun = tr.dataset.run; persist(); render(); }));
  $$("[data-cf]").forEach((b) => b.addEventListener("click", () => { state.caseFilter = b.dataset.cf; render(); }));
  $$("[data-open]").forEach((el) => el.addEventListener("click", () => openCase(el.dataset.open)));
  if (run && run.by_fault.length) {
    const isAI = run.summary.provider !== "none";
    const cats = run.by_fault.map((f) => f.fault);
    const series = isAI
      ? [{ key: "ai", name: "AI AC@1", color: PALETTE[0], values: run.by_fault.map((f) => f.ac1) },
         { key: "base", name: "Baseline AC@1", color: PALETTE[1], values: run.by_fault.map((f) => f.baseline_ac1) },
         { key: "fault", name: "AI fault-type acc.", color: PALETTE[2], values: run.by_fault.map((f) => f.fault_ok) },
         { key: "bfault", name: "Baseline fault-type acc.", color: PALETTE[3], values: run.by_fault.map((f) => f.baseline_fault_ok ?? 0) }]
      : [{ key: "ac1", name: "AC@1", color: PALETTE[0], values: run.by_fault.map((f) => f.ac1) },
         { key: "ac3", name: "AC@3", color: PALETTE[1], values: run.by_fault.map((f) => f.ac3) },
         { key: "fault", name: "Fault-type acc.", color: PALETTE[2], values: run.by_fault.map((f) => f.fault_ok) }];
    $("#faultLegend").innerHTML = series.map((s) => `<span style="display:inline-flex;gap:6px;align-items:center"><span class="swatch box" style="background:${s.color}"></span>${esc(s.name)}</span>`).join("");
    groupedBars($("#faultChart"), { categories: cats, series, height: 260 });
  } else if ($("#faultChart")) {
    $("#faultChart").innerHTML = `<div class="empty">No per-fault file for this run (re-run it with the current evaluate.py).</div>`;
  }
  const save = () => {
    state.evalProvider = $("#evProvider").value; state.evalSources = $("#evSources").value;
    state.evalLimit = $("#evLimit").value; state.evalFilter = $("#evFilter").value;
    const n = state.evalLimit ? Math.min(+state.evalLimit, state.cases.length) : state.cases.length;
    $("#evCost").textContent = state.evalProvider === "gemini" ? `Gemini API — a few seconds per case; the free tier has per-minute limits (cached cases are free)`
      : state.evalProvider === "ollama" ? `local model — free, roughly ${Math.ceil(n * 0.5)}–${n * 2} min` : "free · about 5 s per uncached case";
  };
  ["#evProvider", "#evSources", "#evLimit", "#evFilter"].forEach((id) => $(id)?.addEventListener("input", save));
  if ($("#evProvider")) save();
  $("#evStart")?.addEventListener("click", startEval);
  $("#evStop")?.addEventListener("click", async () => { await api("/api/evaluations/stop", { method: "POST" }); pollEval(); });
  const con = $("#evConsole");
  if (con) con.scrollTop = con.scrollHeight;
}

async function startEval() {
  try {
    await api("/api/evaluations/run", { method: "POST", body: JSON.stringify({
      provider: state.evalProvider || "none", sources: state.evalSources || "metrics,traces,logs",
      limit: state.evalLimit ? +state.evalLimit : null, filter: state.evalFilter || null }) });
    toast("Evaluation started");
    pollEval();
  } catch (err) { toast(err.message); }
}

async function pollEval() {
  clearTimeout(pollEval._t);
  try {
    const prev = state.evalStatus;
    state.evalStatus = await api("/api/evaluations/status");
    if (state.view === "evaluation") {
      // Update in place so form inputs keep focus while the console streams.
      const host = $("#content .panel:last-child .panel-body");
      if (host) { host.innerHTML = runForm(); hydrateIcons(host); afterEvaluationForm(); }
    }
    if (state.evalStatus.running) pollEval._t = setTimeout(pollEval, 1000);
    else if (prev && prev.running) { toast("Evaluation finished"); loadEvals(); }
  } catch { /* server restarting */ }
}
function afterEvaluationForm() {
  const save = () => {
    state.evalProvider = $("#evProvider").value; state.evalSources = $("#evSources").value;
    state.evalLimit = $("#evLimit").value; state.evalFilter = $("#evFilter").value;
  };
  ["#evProvider", "#evSources", "#evLimit", "#evFilter"].forEach((id) => $(id)?.addEventListener("input", save));
  $("#evStart")?.addEventListener("click", startEval);
  $("#evStop")?.addEventListener("click", async () => { await api("/api/evaluations/stop", { method: "POST" }); pollEval(); });
  const con = $("#evConsole");
  if (con) con.scrollTop = con.scrollHeight;
}

function openCase(label) {
  const idx = state.cases.findIndex((c) => c.label === label);
  if (idx < 0) return;
  state.caseIdx = idx;
  persist();
  location.hash = "#/overview";
  investigate();
}

/* ------------------------------------------------------------------ CHARTS */
function drawLegend(el, series, redraw) {
  if (!el) return;
  el.innerHTML = series.map((s) => `<button data-key="${esc(s.key)}" class="${state.hidden.has(s.key) ? "off" : ""}" title="Click to show / hide"><span class="swatch" style="background:${s.color}"></span>${esc(s.name)}</button>`).join("");
  $$("button", el).forEach((b) => b.addEventListener("click", () => {
    state.hidden.has(b.dataset.key) ? state.hidden.delete(b.dataset.key) : state.hidden.add(b.dataset.key);
    b.classList.toggle("off");
    redraw();
  }));
}

const SVGNS = "http://www.w3.org/2000/svg";
function niceTicks(min, max, count = 5) {
  if (min === max) { min -= 1; max += 1; }
  const span = max - min;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const err = step0 / mag;
  const step = (err >= 7.5 ? 10 : err >= 3 ? 5 : err >= 1.5 ? 2 : 1) * mag;
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) ticks.push(+v.toPrecision(12));
  return ticks;
}

function timeTicks(x0, x1, maxTicks) {
  const step = [15, 30, 60, 120, 180, 300, 600].find((st) => (x1 - x0) / st <= maxTicks) || 600;
  const out = [];
  for (let v = Math.ceil(x0 / step) * step; v <= x1; v += step) out.push(v);
  return out;
}
function fmtTick(v) {
  if (v === 0) return "T+0";
  const sign = v > 0 ? "+" : "−";
  const a = Math.abs(v);
  return a % 60 === 0 ? `${sign}${a / 60}m` : a > 60 ? `${sign}${Math.floor(a / 60)}m${a % 60}s` : `${sign}${a}s`;
}

function lineChart(el, opt) {
  if (!el) return;
  const { t, scale = "linear", height = 260, band = null, valueFmt = fmtNum, compact = false } = opt;
  const series = opt.series.filter((s) => !state.hidden.has(s.key) || compact);
  const width = Math.max(240, el.clientWidth);
  const m = compact ? { l: 8, r: 8, t: 6, b: 16 } : { l: 52, r: 18, t: 16, b: 28 };
  const iw = width - m.l - m.r, ih = height - m.t - m.b;
  const f = scale === "symlog" ? (v) => Math.sign(v) * Math.log10(1 + Math.abs(v))
    : scale === "log" ? (v) => Math.log10(Math.max(v, 1e-3)) : (v) => v;
  const vals = series.flatMap((s) => s.values.filter((v) => v != null && (scale !== "log" || v > 0)).map(f));
  let lo = vals.length ? Math.min(...vals) : 0, hi = vals.length ? Math.max(...vals) : 1;
  if (band) { lo = Math.min(lo, f(band[0])); hi = Math.max(hi, f(band[1])); }
  if (scale !== "log") { lo = Math.min(lo, 0); }
  const pad = (hi - lo || 1) * 0.06;
  lo -= scale === "linear" && lo === 0 ? 0 : pad; hi += pad;
  const x0 = t[0], x1 = t[t.length - 1];
  const X = (v) => m.l + ((v - x0) / (x1 - x0 || 1)) * iw;
  const Y = (v) => m.t + ih - ((f(v) - lo) / (hi - lo || 1)) * ih;

  let yTicks;
  if (scale === "symlog") {
    yTicks = [-10000, -1000, -100, -10, -3, 0, 3, 10, 100, 1000, 10000].filter((v) => f(v) >= lo && f(v) <= hi);
  } else if (scale === "log") {
    yTicks = [];
    for (let p = Math.floor(lo); p <= Math.ceil(hi); p++) if (p >= lo && p <= hi) yTicks.push(10 ** p);
    if (yTicks.length < 2) yTicks = niceTicks(10 ** lo, 10 ** hi, 3).filter((v) => v > 0);
  } else {
    yTicks = niceTicks(lo, hi, compact ? 2 : 4);
  }
  const xTicks = timeTicks(x0, x1, compact ? 4 : 10);

  const parts = [];
  if (!compact) {
    parts.push(`<g class="grid">${yTicks.map((v) => `<line x1="${m.l}" x2="${m.l + iw}" y1="${Y(v)}" y2="${Y(v)}"/>`).join("")}</g>`);
    parts.push(yTicks.map((v) => `<text x="${m.l - 8}" y="${Y(v) + 3.5}" text-anchor="end">${scale === "linear" ? fmtNum(v) : v >= 1000 || v <= -1000 ? fmtNum(v) : v}</text>`).join(""));
  }
  if (band) parts.push(`<rect class="band" x="${m.l}" width="${iw}" y="${Y(band[1])}" height="${Math.max(0, Y(band[0]) - Y(band[1]))}"/>`);
  parts.push(`<g class="axis"><line x1="${m.l}" x2="${m.l + iw}" y1="${m.t + ih}" y2="${m.t + ih}"/></g>`);
  parts.push(xTicks.map((v) => `<text x="${X(v)}" y="${height - (compact ? 3 : 8)}" text-anchor="middle">${fmtTick(v)}</text>`).join(""));
  if (x0 <= 0 && x1 >= 0) {
    parts.push(`<line class="alert-line" x1="${X(0)}" x2="${X(0)}" y1="${m.t}" y2="${m.t + ih}"/>`);
    if (!compact) parts.push(`<text class="alert-label" x="${X(0) + 5}" y="${m.t + 9}">ALERT</text>`);
  }
  series.forEach((s) => {
    let d = "", pen = false;
    s.values.forEach((v, i) => {
      if (v == null || (scale === "log" && v <= 0)) { pen = false; return; }
      d += `${pen ? "L" : "M"}${X(t[i]).toFixed(1)},${Y(v).toFixed(1)}`;
      pen = true;
    });
    parts.push(`<path class="series" data-key="${esc(s.key)}" d="${d}" stroke="${s.color}"/>`);
  });
  parts.push(`<g class="hover" style="display:none"><line class="crosshair" y1="${m.t}" y2="${m.t + ih}"/>${series.map((s) => `<circle class="hover-dot" r="4" fill="${s.color}"/>`).join("")}</g>`);
  parts.push(`<rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" fill="transparent"/>`);
  el.innerHTML = `<svg viewBox="0 0 ${width} ${height}" height="${height}" role="img" aria-label="${esc(series.map((s) => s.name).join(", "))}">${parts.join("")}</svg>`;

  const svg = el.firstChild, hover = $(".hover", svg), hit = $(".hit", svg);
  const dots = $$(".hover-dot", svg), cross = $(".crosshair", svg);
  hit.addEventListener("mousemove", (e) => {
    const rect = svg.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * width;
    const tv = x0 + ((px - m.l) / iw) * (x1 - x0);
    let idx = 0, best = Infinity;
    t.forEach((v, i) => { const d = Math.abs(v - tv); if (d < best) { best = d; idx = i; } });
    hover.style.display = "";
    cross.setAttribute("x1", X(t[idx])); cross.setAttribute("x2", X(t[idx]));
    const rows = [];
    series.forEach((s, k) => {
      const v = s.values[idx];
      const ok = v != null && !(scale === "log" && v <= 0);
      dots[k].style.display = ok ? "" : "none";
      if (ok) { dots[k].setAttribute("cx", X(t[idx])); dots[k].setAttribute("cy", Y(v)); rows.push({ s, v }); }
    });
    rows.sort((a, b) => Math.abs(b.v) - Math.abs(a.v));
    showTip(`<div class="tt-title">${fmtT(t[idx])}</div>${rows.map(({ s, v }) => `<div class="tt-row"><span class="swatch" style="background:${s.color}"></span>${esc(s.name)}<b>${valueFmt(v)}</b></div>`).join("")}`, e.clientX, e.clientY);
    $$(".series", svg).forEach((p) => p.classList.remove("dim"));
  });
  hit.addEventListener("mouseleave", () => { hover.style.display = "none"; hideTip(); });
}

function groupedBars(el, { categories, series, height = 260 }) {
  const width = Math.max(300, el.clientWidth);
  const m = { l: 44, r: 10, t: 12, b: 28 };
  const iw = width - m.l - m.r, ih = height - m.t - m.b;
  const Y = (v) => m.t + ih - v * ih;
  const groupW = iw / categories.length;
  const barW = Math.min(28, (groupW * 0.72) / series.length);
  const parts = [];
  [0, 0.25, 0.5, 0.75, 1].forEach((v) => {
    parts.push(`<g class="grid"><line x1="${m.l}" x2="${m.l + iw}" y1="${Y(v)}" y2="${Y(v)}"/></g><text x="${m.l - 8}" y="${Y(v) + 3.5}" text-anchor="end">${v * 100}%</text>`);
  });
  categories.forEach((c, i) => {
    const gx = m.l + i * groupW + (groupW - barW * series.length - 2 * (series.length - 1)) / 2;
    series.forEach((s, k) => {
      const v = s.values[i] ?? 0;
      const x = gx + k * (barW + 2), y = Y(v), h = Math.max(0, m.t + ih - y);
      const r = Math.min(4, h, barW / 2);
      const d = h > 0 ? `M${x},${m.t + ih}V${y + r}Q${x},${y} ${x + r},${y}H${x + barW - r}Q${x + barW},${y} ${x + barW},${y + r}V${m.t + ih}Z` : "";
      parts.push(`<path d="${d}" fill="${s.color}" data-tip="${esc(`<div class='tt-title'>${c}</div><div class='tt-row'><span class='swatch box' style='background:${s.color}'></span>${s.name}<b>${pct(v)}</b></div>`)}"/>`);
      parts.push(`<rect x="${x - 1}" y="${m.t}" width="${barW + 2}" height="${ih}" fill="transparent" data-tip="${esc(`<div class='tt-title'>${c}</div>${series.map((ss) => `<div class='tt-row'><span class='swatch box' style='background:${ss.color}'></span>${ss.name}<b>${pct(ss.values[i])}</b></div>`).join("")}`)}"/>`);
    });
    parts.push(`<text x="${m.l + i * groupW + groupW / 2}" y="${height - 8}" text-anchor="middle">${esc(c)}</text>`);
  });
  parts.push(`<g class="axis"><line x1="${m.l}" x2="${m.l + iw}" y1="${m.t + ih}" y2="${m.t + ih}"/></g>`);
  el.innerHTML = `<svg viewBox="0 0 ${width} ${height}" height="${height}" role="img" aria-label="Accuracy by fault type">${parts.join("")}</svg>`;
}

/* ------------------------------------------------------------------ CHAT */
function renderChatContext() {
  const r = state.result;
  $("#chatContext").innerHTML = r
    ? `${esc(caseName(state.caseIdx))} · grounded in ${allItems(r).length} evidence items · ${esc(state.provider)}${state.provider !== "none" ? " · " + esc(state.config.models[state.provider]) : ""}`
    : "No incident loaded";
  renderChat();
}

function renderChat() {
  const log = $("#chatLog");
  const msgs = state.chats[resultKey()] || [];
  const r = state.result;
  if (!msgs.length) {
    log.innerHTML = `<div class="chat-empty">Ask about this incident. Answers use only the evidence pack and cite IDs like <span class="ev">M1</span>.<br><br>${state.provider === "none" ? "Pick <b>gemini</b> or <b>ollama</b> in the top bar to enable chat." : ""}</div>`;
  } else {
    log.innerHTML = msgs.map((m) => {
      if (m.streaming && !m.content) {
        const secs = Math.round((Date.now() - m.t0) / 1000);
        const slow = state.provider === "ollama" && secs >= 5 ? " A local model reads the evidence for ~1 min before the first word; follow-up questions are faster." : "";
        return `<div class="msg assistant pending"><span class="typing"><span></span><span></span><span></span></span><span class="msg-status">${esc(m.status || "Sending…")} · ${secs}s${slow}</span></div>`;
      }
      const body = m.role === "assistant" ? linkIds(esc(m.content)) : esc(m.content);
      return `<div class="msg ${m.role}">${body}${m.streaming ? `<span class="caret"></span>` : ""}${m.meta ? `<div class="msg-meta">${esc(m.meta)}</div>` : ""}</div>`;
    }).join("");
  }
  log.scrollTop = log.scrollHeight;
  const top = r?.report.ranked_causes[0]?.service;
  const alt = r?.baseline.find((b) => b.service !== top)?.service;
  const sugg = r ? [top && `Why is ${top} the root cause?`, alt && `Could ${alt} be the real cause instead?`, "What happened first?", "How do I confirm this diagnosis?"].filter(Boolean) : [];
  $("#chatSuggest").innerHTML = msgs.length > 2 ? "" : sugg.map((s) => `<button class="pill" data-q="${esc(s)}">${esc(s)}</button>`).join("");
  $$("#chatSuggest .pill").forEach((b) => b.addEventListener("click", () => sendChat(b.dataset.q)));
  $("#chatSend").disabled = state.chatBusy;
}

async function sendChat(question) {
  question = (question || "").trim();
  if (!question || state.chatBusy || !state.result) return;
  const key = resultKey();
  const msgs = (state.chats[key] = state.chats[key] || []);
  const history = msgs.filter((m) => m.role !== "error" && m.content).map(({ role, content }) => ({ role, content }));
  msgs.push({ role: "user", content: question });
  const reply = { role: "assistant", content: "", streaming: true, status: "Sending…", t0: Date.now() };
  msgs.push(reply);
  state.chatBusy = true;
  $("#chatInput").value = "";
  renderChat();
  const tick = setInterval(() => { if (!reply.content) renderChat(); }, 1000);
  const fail = (text) => { msgs.splice(msgs.indexOf(reply), 1); msgs.push({ role: "error", content: text }); };
  try {
    const res = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ case: state.caseIdx, provider: state.provider, sources: sourcesParam(), question, history }),
    });
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`;
      try { detail = (await res.json()).detail || detail; } catch { /* not json */ }
      throw new Error(detail);
    }
    if ((res.headers.get("content-type") || "").includes("application/json")) {
      // a non-streaming answer (e.g. an older server): {answer, usage, model}
      const ev = await res.json();
      if (!ev.answer) throw new Error(ev.detail || "The server returned no answer.");
      reply.content = ev.answer;
      reply.meta = `${ev.model} · ${((Date.now() - reply.t0) / 1000).toFixed(1)}s · ${fmtInt(ev.usage?.input_tokens)} in / ${fmtInt(ev.usage?.output_tokens)} out`;
      return;
    }
    // NDJSON stream: one event per line (status, token, done, error)
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "", finished = false;
    const handle = (ev) => {
      if (ev.type === "status") reply.status = ev.text;
      else if (ev.type === "token") reply.content += ev.text;
      else if (ev.type === "error") { finished = true; fail(ev.text); }
      else if (ev.type === "done") {
        finished = true;
        reply.content = ev.answer;
        reply.meta = `${ev.model} · ${((Date.now() - reply.t0) / 1000).toFixed(1)}s · ${fmtInt(ev.usage?.input_tokens)} in / ${fmtInt(ev.usage?.output_tokens)} out`;
      }
      renderChat();
    };
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) handle(JSON.parse(line));
      }
    }
    if (!finished) fail(reply.content ? "The answer was cut off (the server stopped). Ask again." : "No answer came back from the server. Ask again.");
  } catch (err) {
    if (msgs.includes(reply)) fail(err.message);
  } finally {
    clearInterval(tick);
    reply.streaming = false;
    state.chatBusy = false;
    renderChat();
  }
}

/* ------------------------------------------------------------------ events */
function bind() {
  $("#caseSelect").addEventListener("change", (e) => { state.caseIdx = +e.target.value; persist(); investigate(); });
  $("#prevCase").addEventListener("click", () => stepCase(-1));
  $("#nextCase").addEventListener("click", () => stepCase(1));
  $("#providerSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-p]");
    if (b?.classList.contains("unavailable")) return toast(b.title);
    if (!b || b.dataset.p === state.provider) return;
    state.provider = b.dataset.p; persist(); investigate();
  });
  $("#sourceChips").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-src]");
    if (!b) return;
    if (state.sources.has(b.dataset.src)) { if (state.sources.size === 1) return toast("Keep at least one data source"); state.sources.delete(b.dataset.src); }
    else state.sources.add(b.dataset.src);
    persist(); investigate();
  });
  $("#revealToggle").addEventListener("change", (e) => { state.reveal = e.target.checked; persist(); render(); });
  $("#collapseBtn").addEventListener("click", () => { state.collapsed = !state.collapsed; persist(); renderControls(); setTimeout(render, 220); });
  $("#rerunBtn").addEventListener("click", () => (state.view === "evaluation" ? loadEvals() : investigate(true)));
  $("#chatBtn").addEventListener("click", toggleChat);
  $("#chatClose").addEventListener("click", toggleChat);
  $("#chatForm").addEventListener("submit", (e) => { e.preventDefault(); sendChat($("#chatInput").value); });
  $("#chatInput").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(e.target.value); } });
  addEventListener("hashchange", () => { route(); if (state.view === "evaluation") { loadEvals(); pollEval(); } });
  let rt;
  addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(render, 150); });
  addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) return;
    const views = ["overview", "timeline", "anomalies", "report", "evaluation", "pipeline"];
    if (e.key >= "1" && e.key <= "6") location.hash = "#/" + views[+e.key - 1];
    else if (e.key === "[") stepCase(-1);
    else if (e.key === "]") stepCase(1);
    else if (e.key.toLowerCase() === "c") toggleChat();
    else if (e.key.toLowerCase() === "g") { state.reveal = !state.reveal; persist(); render(); }
  });
}
function toggleChat() {
  state.chatOpen = !state.chatOpen;
  renderControls();
  if (state.chatOpen) { renderChatContext(); setTimeout(() => $("#chatInput").focus(), 220); }
  setTimeout(render, 220);
}
function stepCase(d) {
  if (!state.cases.length) return;
  state.caseIdx = (state.caseIdx + d + state.cases.length) % state.cases.length;
  persist(); investigate();
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  hydrateIcons();
  tick(); setInterval(tick, 1000);
  bind();
  try {
    [state.config, state.cases, state.health] = await Promise.all([api("/api/config"), api("/api/cases"), api("/api/health")]);
  } catch (err) {
    $("#content").innerHTML = `<div class="empty">Could not reach the server: ${esc(err.message)}<br>Start it with: python app.py</div>`;
    return;
  }
  if (!state.provider || !state.config.providers.includes(state.provider)) state.provider = state.config.provider;
  if (state.caseIdx >= state.cases.length) state.caseIdx = 0;
  route();
  setInterval(async () => { try { state.health = await api("/api/health"); renderControls(); } catch { /* ignore */ } }, 15000);
  if (state.view === "evaluation") { loadEvals(); pollEval(); }
  if (state.cases.length) investigate();
}
boot();
