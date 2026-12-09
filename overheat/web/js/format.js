const nf = (d) => new Intl.NumberFormat("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const cache = {};
const fmt = (d) => (cache[d] ||= nf(d));

export const num = (v, d = 1) => (v == null || Number.isNaN(v) ? "n/a" : fmt(d).format(v));
export const signed = (v, d = 1) => (v == null ? "n/a" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(d).format(Math.abs(v)));
export const pct = (v, d = 0) => (v == null ? "n/a" : `${signed(v * 100, d)}%`);
export const pctPlain = (v, d = 0) => (v == null ? "n/a" : `${fmt(d).format(v * 100)}%`);
/** Score-like values (0-100). Never rounds 99.5+ up to 100: 100 means "beyond everything in the reference set". */
export const shown = (v) => (v == null ? "n/a" : v >= 100 ? "100" : String(Math.min(99, Math.max(0, Math.round(v)))));
export const int = (v) => (v == null ? "n/a" : fmt(0).format(v));
export const usd = (v) => (v == null ? "n/a" : `$${fmt(v >= 1000 ? 0 : 2).format(v)}`);

const dateFmt = new Intl.DateTimeFormat("en-US", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
export const date = (iso) => dateFmt.format(new Date(`${iso}T00:00:00Z`));
export const ts = (iso) => Date.parse(`${iso}T00:00:00Z`) / 1000;

/** Tiny DOM builder. Strings become text nodes, so API data can never inject markup. */
export function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") for (const [p, val] of Object.entries(v)) node.style.setProperty(p, val);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return node;
}

export const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
