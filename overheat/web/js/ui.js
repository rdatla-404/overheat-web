import { el, num, shown, signed, pct, pctPlain, int, usd, date, reducedMotion } from "./format.js";
import { BAND_COLOR } from "./ramp.js";
import { createCloud } from "./cloud.js";
import { mountCharts, SERIES } from "./charts.js";

const ease = (t) => 1 - (1 - t) ** 3;

function countUp(node, to, ms = 1100) {
  const final = shown(to);
  if (reducedMotion()) { node.textContent = final; return; }
  const t0 = performance.now();
  const step = (now) => {
    const k = Math.min(1, (now - t0) / ms);
    node.textContent = k < 1 ? num(Math.min(to, 99) * ease(k), 0) : final;
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

/* ------------------------------------------------------------ thermometer scale */
export function buildScale(scale, bands) {
  const edges = [0, ...bands.map((b) => b.max)];
  scale.replaceChildren(
    el("div", { class: "scale-track" }),
    ...edges.map((e) => el("i", { class: "scale-tick", style: { bottom: `${e}%` } })),
    ...bands.map((b) => el("span", { class: "scale-label", "data-band": b.id, style: { bottom: `${(b.min + b.max) / 2}%` }, text: b.label })),
    el("div", { class: "scale-marker" }),
  );
}

export function setScale(scale, score, bandId) {
  scale.classList.add("live");
  scale.querySelectorAll(".scale-label").forEach((n) => n.classList.toggle("on", n.dataset.band === bandId));
  const marker = scale.querySelector(".scale-marker");
  requestAnimationFrame(() => requestAnimationFrame(() => { marker.style.bottom = `${score}%`; }));
}

export function resetScale(scale) {
  scale.classList.remove("live");
  scale.querySelectorAll(".scale-label").forEach((n) => n.classList.remove("on"));
  const marker = scale.querySelector(".scale-marker");
  if (marker) marker.style.bottom = "0%";
}

/* ---------------------------------------------------------------------- readout */
export function renderReadout(node, p, model) {
  const s = p.score, band = s.band, color = BAND_COLOR[band.id];
  const nRef = model?.meta?.n_rows;
  const numEl = el("div", { class: "score-num", role: "img", "aria-label": `Overheat score ${shown(s.value)} out of 100, ${band.label}`, text: "0" });

  const sentence = s.capped
    ? `Held down by the direction check: only ${s.elevated_count} of 3 upside signals are above their median, so the score cannot exceed ${s.gate_cap}.`
    : s.value >= 100 ? "Hotter than every snapshot in the reference history." : `Hotter than ${shown(s.value)}% of the reference history.`;

  const bars = [];
  const mini = (label, desc, v) => {
    const fill = el("i", { style: { width: "0%", "--bar": color } });
    bars.push([fill, v]);
    return el("div", { class: "mini-row" },
      el("span", { class: "k", text: label }),
      el("span", { class: "v", text: `${shown(v)} of 100` }),
      el("div", { class: "mini-bar", role: "presentation" }, fill),
      el("p", { class: "d", text: desc }),
    );
  };

  const gate = el("p", { class: `gate ${s.gate_passed ? "pass" : "fail"}` },
    s.gate_passed
      ? `Direction check passed: ${s.elevated_count} of 3 upside signals (RSI, trend extension, acceleration) are above their median. It needs ${s.gate_needs}.`
      : `Direction check failed: ${s.elevated_count} of 3 upside signals are above their median and ${s.gate_needs} are needed. Unusual is not the same as overheated.`);

  node.replaceChildren(
    el("div", { class: "id-line" }, el("span", { class: "tkr", text: p.ticker }), p.name ? el("span", { class: "cname", text: p.name }) : null),
    el("p", { class: "px-line" },
      el("span", {}, el("b", { text: usd(p.price) })),
      el("span", { class: `chg ${p.day_change_pct >= 0 ? "up" : "down"}`, text: `${signed(p.day_change_pct, 2)}% on the day` }),
      el("span", { text: `Close of ${date(p.asof)}` }),
      el("span", { text: p.data_source }),
    ),
    el("div", { class: "score-row" },
      numEl,
      el("div", { class: "score-side" }, el("div", { class: "band-name", style: { color }, text: band.label }), el("div", { class: "score-of", text: "out of 100" })),
    ),
    el("p", { class: "score-sentence", text: sentence }),
    el("div", { class: "mini" },
      mini("How unusual", "How rarely this mix of five signals appears in the reference history.", s.rarity),
      mini("Upside lean", "How far RSI, trend extension and acceleration sit above their medians. Weakness never offsets strength.", s.direction),
    ),
    gate,
    nRef ? el("p", { class: "fine", text: `Ranked against ${int(nRef)} reference snapshots.` }) : null,
    ...p.data_quality.warnings.slice(0, 3).map((w) => el("p", { class: "notice", text: w })),
  );

  countUp(numEl, s.value);
  requestAnimationFrame(() => requestAnimationFrame(() => bars.forEach(([fill, v]) => { fill.style.width = `${v}%`; })));
}

/* -------------------------------------------------------------------- sections */
function section(id, title, intro, ...children) {
  return el("section", { class: "sec wrap", "aria-labelledby": `${id}-t` },
    el("h2", { id: `${id}-t`, text: title }),
    intro ? el("p", { class: "sec-intro", text: intro }) : null,
    ...children,
  );
}

/** Plain-language rank of a value inside the reference history, honest at the extremes. */
function rankText(f) {
  const deeper = f.id === "max_drawdown";
  const p = deeper ? 100 - f.percentile : f.percentile;       // share of snapshots this value beats
  const more = deeper ? "Deeper" : "Higher", less = deeper ? "Shallower" : "Lower";
  if (p >= 99.95) return [`${more} than every reference snapshot`];
  if (p <= 0.05) return [`${less} than every reference snapshot`];
  return [`${more} than `, el("b", { text: `${num(p, p > 99 || p < 1 ? 1 : 0)}%` }), " of reference snapshots"];
}

function featureRow(f) {
  const val = f.signed ? signed(f.value, f.decimals) : num(f.value, f.decimals);
  const reading = rankText(f);
  const badge = f.directional
    ? el("span", { class: `badge ${f.above_median ? "up" : ""}`, text: f.above_median ? "Above median" : "At or below median" })
    : null;
  return el("div", { class: "feat" },
    el("div", {}, el("div", { class: "feat-name" }, f.label, badge), el("p", { class: "feat-def", text: f.definition })),
    el("div", { class: "feat-val" }, val, el("small", { text: f.unit.trim() })),
    el("div", { class: "ruler", role: "img", "aria-label": `${f.label}: ${val}${f.unit}. ${reading.map((r) => r.textContent ?? r).join("")}.` },
      el("div", { class: "ruler-track" }),
      f.directional ? el("div", { class: "ruler-heat" }) : null,
      el("div", { class: "ruler-med" }),
      el("div", { class: "ruler-dot", style: { left: `${f.percentile}%` } }),
      el("div", { class: "ruler-cap" }, el("span", { text: "Lowest" }), el("span", { text: "Median" }), el("span", { text: "Highest" })),
    ),
    el("p", { class: "ruler-read" }, ...reading),
  );
}

function featuresSection(p) {
  const dir = p.features.filter((f) => f.directional), ctx = p.features.filter((f) => !f.directional);
  return section("why", "Why it scores this way",
    "Each row places one signal on a ruler running from the lowest to the highest value in the reference history. The first three set the upside lean. The last two only feed the unusualness measure.",
    el("div", { class: "feats" }, dir.map(featureRow)),
    el("p", { class: "feat-group", text: "Context signals. These shape how unusual the mix is, not which direction it leans." }),
    el("div", { class: "feats" }, ctx.map(featureRow)),
  );
}

function cloudSection(p, model, state) {
  const labels = el("div", { class: "cloud-labels" });
  const tip = el("div", { class: "cloud-tip", hidden: true });
  const canvasHost = el("div", { class: "cloud-canvas" });
  const wrap = el("div", { class: "cloud-wrap" }, canvasHost, labels, tip);
  const note = el("span", { text: "" });

  const rotate = el("button", { class: "tool", type: "button", "aria-pressed": "false", text: "Rotate" });
  const trailBtn = el("button", { class: "tool", type: "button", "aria-pressed": "true", text: "Show 60-day path" });
  const reset = el("button", { class: "tool", type: "button", text: "Reset view" });
  const tools = el("div", { class: "cloud-tools" },
    el("div", { class: "key" },
      el("span", { class: "ramp", role: "img", "aria-label": "Colour scale from cool indigo (low score) to white-hot (high score)" }),
      el("span", { text: "Dot colour is the score at that snapshot" }),
      el("span", {}, el("span", { class: "dot" }), `${p.ticker} today`),
      note,
    ),
    el("div", { class: "tool-btns" }, rotate, trailBtn, reset),
  );
  wrap.append(tools);

  const cloud = createCloud(canvasHost, labels, tip, () => {
    canvasHost.replaceWith(el("p", { class: "cloud-fallback", text: "Your browser can't show the 3D view (WebGL is unavailable). The values it would plot are: " + `RSI ${num(p.point.rsi, 1)}, price vs 200-day ${signed(p.point.ext, 1)}%, acceleration ${signed(p.point.accel, 1)} points.` }));
    tools.hidden = true;
  });

  if (cloud) {
    const info = cloud.setData({ cloud: model.cloud, point: p.point, trajectory: p.trajectory, ticker: p.ticker });
    note.textContent = `${int(info.plotted)} of ${int(info.total)} sampled snapshots are in range.`;
    const sync = () => { rotate.setAttribute("aria-pressed", String(cloud.autoRotate)); };
    cloud.onRotateChange(sync);
    sync();
    rotate.addEventListener("click", () => { cloud.setAutoRotate(!cloud.autoRotate); sync(); });
    trailBtn.addEventListener("click", () => { const on = trailBtn.getAttribute("aria-pressed") !== "true"; trailBtn.setAttribute("aria-pressed", String(on)); cloud.setTrail(on); });
    reset.addEventListener("click", () => cloud.resetView());
    state.cloud = cloud;
  }

  return section("where", "Where it sits among the reference history",
    `Each dot is one historical snapshot of a reference stock. ${p.ticker} is the ring, and the line is its path over the last ${p.trajectory.length} trading days. Hover the line for dates and values. Drag to rotate, scroll to zoom.`,
    wrap,
  );
}

function chartsSection(p, model, handlers, state) {
  const years = [1, 2, 3, 5];
  const seg = el("div", { class: "seg", role: "group", "aria-label": "Chart range" },
    years.map((y) => el("button", { type: "button", "aria-pressed": String(y === p.years), text: `${y}y`, onclick: () => handlers.onYears(y) })));

  const box = () => el("div", { class: "chart-box" });
  const priceBox = box(), scoreBox = box(), rsiBox = box();
  const legendKeys = [["close", "Close", SERIES.close, ""], ["ma50", "50-day average", SERIES.ma50, ""], ["ma200", "200-day average", SERIES.ma200, "dash"]];
  const legend = el("div", { class: "legend" }, legendKeys.map(([k, label, color, cls]) => el("span", {}, el("i", { class: cls, style: { "--k": color } }), label, el("b", { "data-k": k, text: "" }))));
  const tip = el("div", { class: "tip", hidden: true });
  const container = el("div", { class: "charts" },
    el("div", { class: "chart-block" }, el("div", { class: "chart-title" }, el("h3", { text: "Price and trend" }), legend), priceBox),
    el("div", { class: "chart-block" }, el("div", { class: "chart-title" }, el("h3", { text: "Score over time" }), el("p", { text: "The same model scored every past day. Flat stretches at 15 mean the direction check was holding the score down." })), scoreBox),
    el("div", { class: "chart-block" }, el("div", { class: "chart-title" }, el("h3", { text: "RSI (14-day)" })), rsiBox),
    tip,
  );
  const tableHost = el("div", { class: "tbl-scroll" });
  const details = el("details", { class: "table-view" }, el("summary", { text: "Show the last 30 days as a table" }), tableHost);

  function mount(payload) {
    state.charts?.destroy();
    state.charts = mountCharts({ container, boxes: { price: priceBox, score: scoreBox, rsi: rsiBox }, legend, tip }, payload, model.bands);
    const s = payload.series, n = s.dates.length, rows = [];
    for (let i = n - 1; i >= Math.max(0, n - 30); i--) {
      rows.push(el("tr", {}, el("td", { text: date(s.dates[i]) }), el("td", { text: usd(s.close[i]) }), el("td", { text: s.ma50[i] == null ? "n/a" : usd(s.ma50[i]) }), el("td", { text: s.ma200[i] == null ? "n/a" : usd(s.ma200[i]) }), el("td", { text: num(s.rsi[i], 1) }), el("td", { text: num(s.score[i], 0) })));
    }
    tableHost.replaceChildren(el("table", {},
      el("thead", {}, el("tr", {}, ["Date", "Close", "50-day", "200-day", "RSI", "Score"].map((h) => el("th", { scope: "col", text: h })))),
      el("tbody", {}, rows)));
  }
  mount(p);
  state.updateCharts = (payload) => {
    seg.querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", String(years[i] === payload.years)));
    mount(payload);
  };
  state.setChartsLoading = (on) => container.classList.toggle("loading", on);

  return el("section", { class: "sec wrap", "aria-labelledby": "charts-t" },
    el("div", { class: "sec-head" }, el("div", {}, el("h2", { id: "charts-t", text: "Price, trend and score history" }), el("p", { class: "sec-intro", text: "Prices are adjusted for splits and dividends. The range changes the charts only. The score above does not depend on it." })), seg),
    container, details,
  );
}

function evidenceSection(p, model) {
  const cal = p.calibration, oos = model.oos, synthetic = model.meta.synthetic;
  const body = [];
  if (cal) {
    const rows = [...cal.bands.filter((b) => b.n), { ...cal.baseline, band: "all", label: "All snapshots" }];
    body.push(el("div", { class: "tbl-scroll" }, el("table", { class: "evidence" },
      el("caption", { text: `What followed each reading in the reference history, measured over the next ${cal.horizon_days} trading days (about six months). ${p.ticker} is in the highlighted band.` }),
      el("thead", {}, el("tr", {}, ["Band", "Snapshots", "Median return", "Typical range", `Fell ${Math.abs(cal.drawdown_event * 100)}% or more`].map((h) => el("th", { scope: "col", text: h })))),
      el("tbody", {}, rows.map((r) => el("tr", { class: r.band === p.score.band.id ? "current" : "", style: { "--bandc": BAND_COLOR[r.band] || "var(--ink-3)" } },
        el("td", {}, r.band !== "all" ? el("span", { class: "swatch", style: { "--sw": BAND_COLOR[r.band] } }) : null, r.label),
        el("td", { text: int(r.n) }),
        el("td", { text: pct(r.median_return, 1) }),
        el("td", { text: `${pct(r.p10_return, 0)} to ${pct(r.p90_return, 0)}` }),
        el("td", { text: pctPlain(r.p_drawdown, 0) }),
      ))),
    )));
    body.push(el("p", { class: "fine", text: `"Typical range" is the 10th to 90th percentile. "Fell ${Math.abs(cal.drawdown_event * 100)}% or more" counts snapshots whose price dropped at least that far below the starting close at any point in the window. ${cal.note ?? ""}` }));
  } else {
    body.push(el("p", { class: "fine", text: "This model has no calibration table, so there is no record of what followed each band." }));
  }

  const oosKids = [el("h3", { text: "Did it hold up on data the model had not seen?" })];
  if (oos) {
    oosKids.push(el("p", { text: `The model was retrained using only history up to ${date(oos.train_until)} and then scored ${int(oos.test_rows)} later snapshots (from ${date(oos.test_from)}). ${pctPlain(oos.share_ge_90, 1)} scored 90 or higher. A score that ranks perfectly would put 10% there, fewer when the direction check removes some.` }));
    if (oos.auc_drawdown != null) {
      oosKids.push(el("p", { text: `For separating snapshots that later fell 15% or more within six months, the out-of-sample AUC was ${num(oos.auc_drawdown, 3)}. An AUC of 0.5 means no better than a coin flip and 1.0 is perfect. The base rate was ${pctPlain(oos.base_rate_drawdown, 0)}.` }));
      oosKids.push(el("p", { text: "Read it as a limit on what the score can claim: it ranks how stretched price action looks. Whether that has predicted losses is what this number measures, and it is shown whatever it turns out to be." }));
    }
  } else {
    oosKids.push(el("p", { text: "No out-of-sample check was run for this model, so how well it generalises is unknown." }));
  }

  return section("followed", "What followed similar readings",
    synthetic ? "These figures come from generated prices in demo mode. They say nothing about real markets." : "Historical context for the band this stock is in, with the sample size beside every row.",
    ...body, el("div", { class: "oos" }, ...oosKids));
}

function considerSection(p) {
  return section("consider", "Things to weigh", null,
    el("ul", { class: "cons" }, p.considerations.map((c) => el("li", { text: c }))));
}

/** Builds the whole result area. Returns a handle for cleanup and chart-only updates. */
export function renderResult(root, p, model, handlers) {
  const state = {};
  root.replaceChildren(featuresSection(p), cloudSection(p, model, state), chartsSection(p, model, handlers, state), evidenceSection(p, model), considerSection(p));
  return {
    updateCharts: (payload) => state.updateCharts(payload),
    setChartsLoading: (on) => state.setChartsLoading(on),
    destroy() { state.cloud?.destroy(); state.charts?.destroy(); },
  };
}

/* ----------------------------------------------------------------------- method */
export function renderMethod(node, model) {
  const m = model.meta, oos = model.oos;
  const span = `${m.date_start?.slice(0, 4)} to ${m.date_end?.slice(0, 4)}`;
  node.replaceChildren(
    el("p", { text: "The score answers one question: compared with a reference history, how unusual and how upward-leaning is this stock's recent price action? It is a ranking, not a prediction." }),
    el("h3", { text: "How it is built" }),
    el("ol", {},
      el("li", {}, el("b", { text: "Five signals" }), " are computed from daily adjusted closes: RSI, price versus the 200-day average, volatility, acceleration, and the worst drop in the past year."),
      el("li", {}, el("b", { text: "Unusualness. " }), `An Isolation Forest was trained on ${int(m.n_rows)} snapshots from ${m.n_tickers} stocks (${span}). It measures how easily this mix of signals can be told apart from the rest. Rare mixes score high.`),
      el("li", {}, el("b", { text: "Upside lean. " }), "RSI, trend extension and acceleration are each placed on a percentile ruler. A signal counts once it passes the median and counts fully at the 95th percentile. Weakness in one never cancels strength in another."),
      el("li", {}, el("b", { text: "Combine. " }), "The two are combined with a geometric mean, so a stock must be both unusual and upward-leaning to score high."),
      el("li", {}, el("b", { text: "Rank. " }), "The final score is that combined value's percentile within the reference history. A 94 is hotter than 94% of snapshots."),
      el("li", {}, el("b", { text: "Direction check. " }), "If fewer than two of the three upside signals are above their median, the score is capped at 15. A crash is rare, but it is not overheating."),
    ),
    el("h3", { text: "Where it falls short" }),
    el("ul", {},
      el("li", { text: "It does not forecast. Strongly trending stocks can stay hot for months." }),
      el("li", { text: "The reference set is a list of large companies that exist today. Firms that failed or were delisted are missing, which flatters the history." }),
      el("li", { text: "Unusual versus the reference set is not the same as a bubble. Smaller or more volatile companies will often look unusual simply because of what they are." }),
      el("li", { text: "The calibration table is measured on the same history the model learned from. The out-of-sample check is the fairer test." }),
      el("li", { text: "Snapshots from the same weeks overlap, so the effective sample is much smaller than the counts shown." }),
      el("li", { text: "A stock needs at least 253 trading days of history. Newer listings cannot be scored." }),
      m.synthetic ? el("li", { text: "This model was trained on generated prices. It is a demo and its numbers carry no market meaning." }) : null,
    ),
    el("h3", { text: "Data" }),
    el("p", { text: `${model.data_source}. Prices are split- and dividend-adjusted. The latest bar is the last completed close; an unfinished trading day is left out.` }),
    oos?.auc_drawdown != null ? el("p", { text: `Out-of-sample AUC for a 15% drop within six months: ${num(oos.auc_drawdown, 3)}.` }) : null,
  );
}
