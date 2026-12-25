// Pure string formatters for times, durations, counts, shares and costs: no DOM, so a module
// that only prints a number never pulls in the element builders (util.js builds on these).

/** A Date from an ISO string or a run timestamp (`20260708-220004`), null when it is neither.
 *  A run timestamp is always UTC and carries no offset, so it is read as UTC here and shown in
 *  the VIEWER's time by the formatters below. */
export function toDate(v) {
  if (!v) return null;
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})?/.exec(String(v));
  if (m) return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)));
  const d = new Date(v);
  return isNaN(d) ? null : d;
}

const p2 = (n) => String(n).padStart(2, "0");

/** `2026-07-08 22:14` in the viewer's time; a value that is no time comes back as it is. */
export function fmtAbs(v) {
  const d = toDate(v);
  if (!d) return String(v || "");
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

/** `22:14:05` in the viewer's time, "" for no time. */
export function fmtTime(v) {
  const d = toDate(v);
  return d ? `${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}` : "";
}

/** An ISO stamp cut to the minute, `2026-07-08 22:14`, on the clock the SERVER wrote it in — for
 *  a table of server-side records; "—" for none. `fmtAbs` is the one in the viewer's time. */
export function fmtStamp(ts) {
  return (ts || "").replace("T", " ").slice(0, 16) || "—";
}

const WEEKDAY_TIME = new Intl.DateTimeFormat(undefined,
  { weekday: "short", hour: "2-digit", minute: "2-digit" });

/** `Tue 22:14` in the viewer's locale and time, from a Date or epoch ms — for a moment within a
 *  week of now, where the day's name says which one. */
export function fmtWeekdayTime(t) {
  return WEEKDAY_TIME.format(t);
}

/** `3d ago` / `in 2h`: a time as its distance from now, in its largest unit. */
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

/** `59s`, `1m 59s`, `1h 59m`. Every unit FLOORS: rounding the minor one would print a carry the
 *  major one has not made ("1m 60s"). */
export function fmtDur(secs) {
  if (secs == null || secs < 0 || isNaN(secs)) return "";
  const s = Math.floor(secs);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

/** A usage record as one line: input, output and the cost where there is one. Cache reads are
 *  named apart from fresh input, so a cache that works is visible per run and per turn. */
export function fmtTokens(usage) {
  if (!usage) return "";
  const usd = fmtCost(usage);
  const cost = usd ? ` · ${usd}` : "";
  const cached = usage.cached_in > 0 ? ` (+${fmtNum(usage.cached_in)} cached)` : "";
  return `${fmtNum(usage.in)} in${cached} / ${fmtNum(usage.out)} out${cost}`;
}

/** What a usage record cost, "" when it cost nothing or has no price. */
export function fmtCost(usage) {
  if (!usage || !(usage.cost > 0)) return "";
  return `$${usage.cost >= 0.1 ? usage.cost.toFixed(2) : usage.cost.toFixed(4)}`;
}

/** A whole number with its thousands separated. */
export function fmtInt(n) {
  return (n || 0).toLocaleString("en-US");
}

/** A compact count for tight spots: 1234 → "1.2k", 2_300_000 → "2.30M". A value below 1000 is
 *  rounded, because a chart's tick can be fractional. */
export function fmtNum(n) {
  n = n || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(Math.round(n));
}

/** A dollar amount that always renders — a zero is "$0.00" in a table, never blank — with four
 *  decimals under $1, so a tiny per-run cost stays legible. */
export function fmtUsd(c) {
  c = c || 0;
  return "$" + c.toFixed(c && c < 1 ? 4 : 2);
}

/** A share (0–1) as a whole percentage, "—" when it is not known: an unknown share is not 0%. */
export function fmtPct(share) {
  return share === null || share === undefined ? "—" : `${Math.round(Number(share) * 100)}%`;
}

/** `1 run` / `3 runs`: a count with its noun. `many` spells a plural that is not `one` + "s". */
export function plural(n, one, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

/** `1 waits on you` / `3 wait on you`: how many decisions wait on the operator, in one phrase
 *  everywhere that count is said. */
export function waitPhrase(n) {
  return `${plural(n, "waits", "wait")} on you`;
}
