// Price / score / RSI charts (uPlot). One shared x-axis, one crosshair, one tooltip.
import uPlot from "../vendor/uPlot.esm.js";
import { el, num, signed, usd, date, ts } from "./format.js";
import { BAND_COLOR } from "./ramp.js";

const INK3 = "#9791bd";
const INK2 = "#b8b2d6";
const GRID = "#231e45";
const GRID_STRONG = "#3a3270";
const BG = "#100d24";
export const SERIES = { close: "#4a86ff", ma50: "#b39422", ma200: "#1fb59b" };

const hexA = (hex, a) => {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
};
const bandOf = (bands, v) => bands.find((b) => v >= b.min && (v < b.max || b.max >= 100)) || bands[0];
// One decimal rule per axis, so ticks never mix "120" with "80.00".
const priceTicks = (vals) => { const d = Math.max(...vals.filter((v) => v != null)) >= 100 ? 0 : 2; return vals.map((v) => (v == null ? "" : num(v, d))); };

export function mountCharts({ container, boxes, legend, tip }, p, bands) {
  const s = p.series;
  const xs = s.dates.map(ts);
  const plots = [];
  let active = null;
  const px = () => uPlot.pxRatio;

  const axisX = { stroke: INK3, grid: { stroke: GRID, width: 1 }, ticks: { show: false }, font: "12px Instrument, system-ui, sans-serif", size: 46, space: 80 };
  const axisY = (extra) => ({ stroke: INK3, grid: { stroke: GRID, width: 1 }, ticks: { show: false }, font: "12px Instrument, system-ui, sans-serif", ...extra });

  const cursor = (colors) => ({
    sync: { key: "overheat", setSeries: false },
    y: false,
    drag: { x: false, y: false },
    points: { size: 9, width: 2, stroke: () => BG, fill: (u, i) => colors[i - 1] || INK2 },
  });

  function legendUpdate(i) {
    const idx = i ?? xs.length - 1;
    legend.querySelectorAll("[data-k]").forEach((node) => {
      const v = s[node.dataset.k][idx];
      node.textContent = v == null ? "n/a" : usd(v);
    });
  }

  function showTip(u) {
    const i = u.cursor.idx;
    if (active !== u || i == null || u.cursor.left < 0) { tip.hidden = true; return; }
    const sc = s.score[i];
    const band = sc == null ? null : bandOf(bands, sc);
    const row = (key, label, value, cls = "") => el("div", { class: "t-row" }, el("span", { class: "t-k", style: { "--k": key } }, el("i", { class: cls }), label), el("b", { text: value }));
    tip.replaceChildren(
      el("div", { class: "t-date", text: date(s.dates[i]) }),
      row(SERIES.close, "Close", usd(s.close[i])),
      s.ma50[i] != null ? row(SERIES.ma50, "50-day average", usd(s.ma50[i])) : null,
      s.ma200[i] != null ? row(SERIES.ma200, "200-day average", usd(s.ma200[i]), "dash") : null,
      s.rsi[i] != null ? row(INK2, "RSI", num(s.rsi[i], 1)) : null,
      sc != null ? row(BAND_COLOR[band.id], "Score", `${num(sc, 0)} ${band.label}`) : null,
    );
    tip.hidden = false;
    const c = container.getBoundingClientRect(), o = u.over.getBoundingClientRect();
    const x = o.left - c.left + u.cursor.left, y = o.top - c.top + u.cursor.top;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = `${x + 16 + w > c.width ? x - 16 - w : x + 16}px`;
    tip.style.top = `${Math.max(0, Math.min(y - h / 2, c.height - h))}px`;
  }

  const hooks = {
    ready: [(u) => {
      u.over.style.touchAction = "pan-y";
      u.over.addEventListener("pointerenter", () => { active = u; });
      u.over.addEventListener("pointerleave", () => { active = null; tip.hidden = true; legendUpdate(null); });
    }],
    setCursor: [(u) => { if (active === u) { showTip(u); legendUpdate(u.cursor.idx); } }],
  };

  function make(box, height, opts, data) {
    const u = new uPlot({
      width: container.clientWidth, height, padding: [10, 10, 0, 0], legend: { show: false },
      tzDate: (t) => uPlot.tzDate(new Date(t * 1000), "Etc/UTC"),
      ...opts, hooks: { ...hooks, ...(opts.hooks || {}) },
    }, data, box);
    plots.push(u);
    return u;
  }

  // 1. price and trend lines
  make(boxes.price, 290, {
    cursor: cursor([SERIES.close, SERIES.ma50, SERIES.ma200]),
    scales: { x: { time: true } },
    axes: [axisX, axisY({ size: 62, values: (u, v) => priceTicks(v) })],
    series: [
      {},
      { label: "Close", stroke: SERIES.close, width: 2, points: { show: false } },
      { label: "50-day average", stroke: SERIES.ma50, width: 1.5, points: { show: false } },
      { label: "200-day average", stroke: SERIES.ma200, width: 1.5, dash: [7, 5], points: { show: false } },
    ],
  }, [xs, s.close, s.ma50, s.ma200]);

  // 2. score history, coloured by band, with the bands shaded behind it
  const bandFill = (u) => {
    const { ctx, bbox } = u;
    ctx.save();
    for (const b of bands) {
      const y1 = u.valToPos(b.max, "y", true), y0 = u.valToPos(b.min, "y", true);
      ctx.fillStyle = hexA(BAND_COLOR[b.id], 0.1);
      ctx.fillRect(bbox.left, y1, bbox.width, y0 - y1);
    }
    ctx.restore();
  };
  const bandNames = (u) => {
    const { ctx, bbox } = u;
    ctx.save();
    ctx.font = `${12 * px()}px Instrument, system-ui, sans-serif`;
    ctx.fillStyle = INK3;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    for (const b of bands) {
      const y1 = u.valToPos(b.max, "y", true), y0 = u.valToPos(b.min, "y", true);
      if ((y0 - y1) / px() >= 16) ctx.fillText(b.label, bbox.left + 8 * px(), (y0 + y1) / 2);
    }
    ctx.restore();
  };
  const scoreStroke = (u) => {
    const g = u.ctx.createLinearGradient(0, u.bbox.top + u.bbox.height, 0, u.bbox.top);
    for (const b of bands) { g.addColorStop(b.min / 100, BAND_COLOR[b.id]); g.addColorStop(Math.min(1, b.max / 100), BAND_COLOR[b.id]); }
    return g;
  };
  make(boxes.score, 210, {
    cursor: cursor([INK2]),
    scales: { x: { time: true }, y: { range: [0, 100] } },
    axes: [axisX, axisY({ size: 40, splits: () => [0, 50, 75, 90], values: (u, v) => v.map(String) })],
    series: [{}, { label: "Score", stroke: scoreStroke, width: 2, points: { show: false } }],
    hooks: { drawClear: [bandFill], draw: [bandNames] },
  }, [xs, s.score]);

  // 3. RSI with the conventional 30 / 70 levels
  const rsiLevels = (u) => {
    const { ctx, bbox } = u;
    ctx.save();
    ctx.strokeStyle = GRID_STRONG; ctx.lineWidth = px();
    ctx.font = `${12 * px()}px Instrument, system-ui, sans-serif`; ctx.fillStyle = INK3; ctx.textAlign = "right";
    for (const [lvl, label, dy] of [[70, "Overbought 70", -6], [30, "Oversold 30", 14]]) {
      const y = Math.round(u.valToPos(lvl, "y", true));
      ctx.beginPath(); ctx.moveTo(bbox.left, y); ctx.lineTo(bbox.left + bbox.width, y); ctx.stroke();
      ctx.fillText(label, bbox.left + bbox.width - 8 * px(), y + dy * px());
    }
    ctx.restore();
  };
  make(boxes.rsi, 150, {
    cursor: cursor([INK2]),
    scales: { x: { time: true }, y: { range: [0, 100] } },
    axes: [axisX, axisY({ size: 40, splits: () => [0, 30, 50, 70, 100], values: (u, v) => v.map(String) })],
    series: [{}, { label: "RSI", stroke: INK2, width: 2, points: { show: false } }],
    hooks: { draw: [rsiLevels] },
  }, [xs, s.rsi]);

  legendUpdate(null);

  const ro = new ResizeObserver(() => {
    const w = container.clientWidth;
    if (w) plots.forEach((u) => u.setSize({ width: w, height: u.height }));
  });
  ro.observe(container);

  return { destroy() { ro.disconnect(); plots.forEach((u) => u.destroy()); plots.length = 0; } };
}
