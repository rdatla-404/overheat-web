import * as api from "./api.js";
import { el, int, date, num, shown } from "./format.js";
import { createOrb } from "./thermal.js";
import { buildScale, setScale, resetScale, renderReadout, renderResult, renderMethod } from "./ui.js";

const $ = (id) => document.getElementById(id);
const FALLBACK_BANDS = [
  { id: "cool", label: "Cool", min: 0, max: 50 }, { id: "warm", label: "Warm", min: 50, max: 75 },
  { id: "hot", label: "Hot", min: 75, max: 90 }, { id: "very_hot", label: "Very hot", min: 90, max: 97 },
  { id: "extreme", label: "Extreme", min: 97, max: 100 },
];
const IDLE_HEAT = 28;

const state = { model: null, years: 2, ticker: null, payload: null, result: null, controller: null, ready: false };
const hero = $("hero"), input = $("q"), form = $("search"), list = $("suggest"), submit = form.querySelector("button[type=submit]");
let orb;

const say = (msg) => { $("status").textContent = msg; };
const showError = (msg) => { const n = $("error"); n.textContent = msg; n.hidden = false; };
const hideError = () => { $("error").hidden = true; };
const setBusy = (on) => { submit.disabled = on; hero.setAttribute("aria-busy", String(on)); };

/* ------------------------------------------------------------------ banners */
function setBanner(text, error = false) {
  const b = $("banner");
  b.textContent = text;
  b.classList.toggle("is-error", error);
  b.hidden = !text;
}

/* ------------------------------------------------------------- autocomplete */
let items = [], active = -1, timer = 0, searchCtl = null;

function renderList() {
  list.replaceChildren(...items.map((r, i) => el("li", {
    role: "option", id: `opt-${i}`, "aria-selected": String(i === active),
    onmousedown: (e) => { e.preventDefault(); choose(r.symbol); },
  }, el("span", { class: "sym", text: r.symbol }), el("span", { class: "nm", text: r.name }))));
  list.hidden = !items.length;
  input.setAttribute("aria-expanded", String(items.length > 0));
  if (active >= 0) input.setAttribute("aria-activedescendant", `opt-${active}`); else input.removeAttribute("aria-activedescendant");
}
const closeList = () => { items = []; active = -1; renderList(); };

async function fetchSuggestions(q) {
  searchCtl?.abort();
  searchCtl = new AbortController();
  try {
    const { results } = await api.search(q, { signal: searchCtl.signal });
    return results;
  } catch (e) {
    if (e.name !== "AbortError") return [];
    throw e;
  }
}

input.addEventListener("input", () => {
  clearTimeout(timer);
  const q = input.value.trim();
  if (!q) { closeList(); return; }
  timer = setTimeout(async () => {
    try { items = await fetchSuggestions(q); active = -1; renderList(); } catch { /* superseded */ }
  }, 160);
});
input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" && items.length) { e.preventDefault(); active = (active + 1) % items.length; renderList(); }
  else if (e.key === "ArrowUp" && items.length) { e.preventDefault(); active = (active - 1 + items.length) % items.length; renderList(); }
  else if (e.key === "Escape") closeList();
  else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(items[active].symbol); }
});
input.addEventListener("blur", () => setTimeout(closeList, 120));

function choose(symbol) {
  input.value = symbol;
  closeList();
  run(symbol);
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = input.value.trim();
  if (!q) { showError("Enter a ticker like NVDA, or a company name."); input.focus(); return; }
  const typed = q.toUpperCase();
  let results = [];
  try { results = await fetchSuggestions(q); } catch { return; }
  closeList();
  const exact = results.find((r) => r.symbol === typed);
  if (exact) return choose(exact.symbol);
  if (results.length) return choose(results[0].symbol);
  if (/^[A-Z0-9][A-Z0-9.\-]{0,11}$/.test(typed)) return choose(typed);
  showError(`Nothing matches "${q}". Try a ticker like NVDA or part of a company name.`);
});

document.querySelectorAll("#try [data-t]").forEach((b) => b.addEventListener("click", () => choose(b.dataset.t)));

/* --------------------------------------------------------------- analysis */
const orbState = (t) => { $("orb-state").textContent = t; };

function showResult(p) {
  state.result?.destroy();
  hero.classList.add("has-result");
  $("readout").hidden = false;
  $("try").hidden = true;
  renderReadout($("readout"), p, state.model);
  setScale($("scale"), p.score.value, p.score.band.id);
  orb.setHeat(p.score.value);
  orbState(`Thermal view of ${p.ticker}`);
  const result = $("result");
  result.hidden = false;
  state.result = renderResult(result, p, state.model, { onYears: (y) => run(p.ticker, { years: y, yearsOnly: true }) });
  document.title = `${p.ticker} scores ${shown(p.score.value)} (${p.score.band.label}) | Overheat Score`;
  say(`${p.ticker} scores ${shown(p.score.value)} out of 100, ${p.score.band.label}. ${p.score.gate_passed ? "" : "Held down by the direction check."}`);
}

async function run(ticker, { years = state.years, push = true, yearsOnly = false } = {}) {
  if (!state.ready) return;
  state.controller?.abort();
  const ctl = (state.controller = new AbortController());
  hideError();
  setBusy(true);
  if (yearsOnly && state.result) state.result.setChartsLoading(true);
  else { hero.classList.add("scanning"); orbState("Scanning"); orb.setScanning(true); say(`Analyzing ${ticker}`); }

  try {
    const p = await api.analyze(ticker, years, { signal: ctl.signal });
    if (ctl.signal.aborted) return;
    state.payload = p; state.ticker = p.ticker; state.years = p.years;
    input.value = p.ticker;
    if (yearsOnly && state.result) { state.result.updateCharts(p); state.result.setChartsLoading(false); }
    else showResult(p);
    const url = `/stock/${encodeURIComponent(p.ticker)}?years=${p.years}`;
    if (push && location.pathname + location.search !== url) history.pushState({ t: p.ticker }, "", url);
    else history.replaceState({ t: p.ticker }, "", url);
  } catch (err) {
    if (err.name === "AbortError") return;
    showError(err.message);
    state.result?.setChartsLoading(false);
    if (!state.payload) { orb.setHeat(IDLE_HEAT); orbState("Waiting for a ticker"); }
    else orb.setHeat(state.payload.score.value);
    say(err.message);
  } finally {
    if (state.controller === ctl) { setBusy(false); hero.classList.remove("scanning"); if (!hero.classList.contains("has-result")) orb.setHeat(IDLE_HEAT); }
  }
}

function goHome() {
  state.controller?.abort();
  state.result?.destroy(); state.result = null; state.payload = null; state.ticker = null;
  $("result").hidden = true; $("result").replaceChildren();
  $("readout").hidden = true; $("try").hidden = !state.ready;
  hero.classList.remove("has-result", "scanning");
  hideError(); resetScale($("scale")); orb.setHeat(IDLE_HEAT); orbState("Waiting for a ticker");
  document.title = "Overheat Score: is this stock running hotter than normal?";
  input.value = "";
}

function route() {
  const m = location.pathname.match(/^\/stock\/([^/]+)\/?$/);
  const y = Number(new URLSearchParams(location.search).get("years"));
  const years = [1, 2, 3, 5].includes(y) ? y : state.years;
  if (m) { input.value = decodeURIComponent(m[1]).toUpperCase(); run(input.value, { years, push: false }); }
  else goHome();
}

document.querySelector(".brand").addEventListener("click", (e) => {
  if (e.metaKey || e.ctrlKey || e.shiftKey) return;
  e.preventDefault();
  history.pushState({}, "", "/");
  goHome();
});
$("link-method").addEventListener("click", () => { $("method").scrollIntoView({ behavior: "smooth" }); });
window.addEventListener("popstate", route);

/* -------------------------------------------------------------------- boot */
async function boot() {
  orb = createOrb($("orb"));
  orb.setHeat(IDLE_HEAT);
  orbState("Waiting for a ticker");
  buildScale($("scale"), FALLBACK_BANDS);

  const [h, model] = await Promise.all([api.health(), api.modelInfo().catch(() => null)]);

  if (!h.model_loaded || !model) {
    setBanner(h.model_error ? `Scoring is unavailable: ${h.model_error}` : "Scoring is unavailable right now. The server could not load its model.", true);
    input.disabled = true; submit.disabled = true;
    input.placeholder = "Scoring is unavailable";
    renderMethod($("method-body"), { meta: {}, oos: null, data_source: "Not available" });
    return;
  }

  state.model = model;
  state.ready = true;
  buildScale($("scale"), model.bands);
  renderMethod($("method-body"), model);
  $("try").hidden = false;
  $("lead").textContent = `Enter a ticker. Five price signals are ranked against ${int(model.meta.n_rows)} historical snapshots from ${model.meta.n_tickers} large companies, and the result comes with the reasons.`;
  $("foot-meta").textContent = `Model trained ${date(model.meta.trained_on)} on ${int(model.meta.n_rows)} snapshots. Data: ${model.data_source}.`;

  const parts = [];
  if (!h.live_data) parts.push("prices on this page are generated, not real market data");
  if (model.meta.synthetic) parts.push("the model was trained on generated prices");
  if (parts.length) setBanner(`Demo mode: ${parts.join(", and ")}.`);

  route();
}

boot();
