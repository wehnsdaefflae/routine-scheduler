// Pure string formatters for times, durations, counts and costs: no DOM, so a module that
// only prints a number never pulls in the element builders (util.js builds on these).

// Accepts an ISO string or a run-ts ("20260708-220004"). A run-ts is ALWAYS UTC (see
// ids.run_ts) and carries no offset, so it is parsed as UTC (Date.UTC) and then rendered in
// the VIEWER's local time by the formatters below — otherwise a UTC server + a non-UTC
// viewer would show every run-ts-derived time skewed by their offset.
export function toDate(v) {
  if (!v) return null;
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})?/.exec(String(v));
  if (m) return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)));
  const d = new Date(v);
  return isNaN(d) ? null : d;
}

const p2 = (n) => String(n).padStart(2, "0");

// A run-ts and an ISO string render identically — one name for both.
export function fmtAbs(v) {
  const d = toDate(v);
  if (!d) return String(v || "");
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

export function fmtTime(v) {
  const d = toDate(v);
  return d ? `${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}` : "";
}

export function relTime(v) {
  const d = toDate(v);
  if (!d) return "";
  const diff = (d - Date.now()) / 1000;
  const abs = Math.abs(diff);
  for (const [s, label] of [[86400, "d"], [3600, "h"], [60, "m"]]) {
    if (abs >= s) return diff < 0 ? `${Math.round(abs / s)}${label} ago` : `in ${Math.round(abs / s)}${label}`;
  }
  return diff < 0 ? "just now" : "in <1m";
}

// Every unit FLOORS: rounding the minor one printed "1m 60s" for 119.6 s and "1h 60m" for
// 7170 s — a clock never shows a carry it has not made.
export function fmtDur(secs) {
  if (secs == null || secs < 0 || isNaN(secs)) return "";
  const s = Math.floor(secs);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

// The counts in the console's one compact form (fmtNum — a long run reads "2.30M", where this
// line used to print "2300.0k") and the cost in fmtCost's.
export function fmtTokens(usage) {
  if (!usage) return "";
  const usd = fmtCost(usage);
  const cost = usd ? ` · ${usd}` : "";
  // cache traffic (cheap re-reads, ~0.1x) is reported separately from fresh input —
  // showing it makes cache hit rates visible per run/turn
  const cached = usage.cached_in > 0 ? ` (+${fmtNum(usage.cached_in)} cached)` : "";
  return `${fmtNum(usage.in)} in${cached} / ${fmtNum(usage.out)} out${cost}`;
}

export function fmtCost(usage) {
  if (!usage || !(usage.cost > 0)) return "";
  return `$${usage.cost >= 0.1 ? usage.cost.toFixed(2) : usage.cost.toFixed(4)}`;
}

// ---- plain-number formatters (stats tables, charts, compact token counts) --------------------
export function fmtInt(n) {
  return (n || 0).toLocaleString("en-US");
}

// Compact count for tight spots (token totals, chart axis labels): 1234 → "1.2k",
// 2_300_000 → "2.30M". Rounds sub-1k values (chart ticks can be fractional).
export function fmtNum(n) {
  n = n || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(Math.round(n));
}

// A raw dollar amount (fmtCost's usage-object sibling): always renders — a zero shows as
// "$0.00" in a stats table rather than disappearing; 4 decimals under $1 so tiny per-run
// costs stay legible.
export function fmtUsd(c) {
  c = c || 0;
  return "$" + c.toFixed(c && c < 1 ? 4 : 2);
}

/** "1 waits on you" / "3 wait on you": how many decisions wait on the operator, one phrase
 *  everywhere the count is said (Decisions, the Routines table, a routine's Activity). */
export function waitPhrase(n) {
  return `${n} ${n === 1 ? "waits" : "wait"} on you`;
}
