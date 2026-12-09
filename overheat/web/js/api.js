async function request(path, { signal } = {}) {
  let res;
  try {
    res = await fetch(path, { signal, headers: { Accept: "application/json" } });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new Error("Can't reach the server. Check your connection and try again.");
  }
  let body = null;
  try { body = await res.json(); } catch { /* non-JSON error page */ }
  if (!res.ok) {
    const msg = body?.error?.message || `The server returned an error (${res.status}).`;
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return body;
}

export const health = () => fetch("/api/health").then((r) => r.json().then((b) => ({ ...b, http: r.status }))).catch(() => ({ status: "unreachable", model_loaded: false, http: 0 }));
export const modelInfo = (opts) => request("/api/model", opts);
export const search = (q, opts) => request(`/api/search?q=${encodeURIComponent(q)}`, opts);
export const analyze = (ticker, years, opts) => request(`/api/analyze/${encodeURIComponent(ticker)}?years=${years}`, opts);
