// One routine's measured changes, newest first: when, what changed, the runs judged on either side,
// the verdict and its three dimensions, and the moment test. A row opens onto the signals it was
// judged on.
//
// Months of changes that mostly came faster than the routine ran are compressed three ways:
// consecutive `too few runs` changes are ONE row that opens onto them, more than a few rule
// revisions at one run read as a count, and the older rows fold. What the reader opened is a key in
// `opened`, the view's own Set, and survives a re-read.

import { DIMENSIONS, dimMarks, fmtSignal, signalMark, verdictChip, whatChanged }
  from "/static/components/ui/change-marks.js";
import { th } from "/static/components/ui/table.js";
import { disclosure, foldEntries, rebuiltMark } from "/static/views/changes/folds.js";
import { momentCell, momentDetail } from "/static/views/changes/moment.js";
import { toDate } from "/static/lib/format.js";
import { asButton, el, when } from "/static/lib/util.js";

const MANY_RULES = 3;
const KEEP = 10;
const COLUMNS = 6;

function signalTable(signals) {
  const rows = [];
  for (const dim of DIMENSIONS) {
    rows.push(el("tr", { class: "subhead" }, el("td", { colspan: 3 }, dim)));
    for (const s of signals.filter((x) => x.dimension === dim)) {
      rows.push(el("tr", { "data-signal": s.name },
        el("td", { class: "inline" }, s.label || s.name),
        el("td", { class: "num inline" },
          fmtSignal(s.name, s.before), el("span", { class: "faint" }, " → "), fmtSignal(s.name, s.after)),
        el("td", { class: "num inline" }, signalMark(s))));
    }
  }
  return el("table", { class: "list stack sig-table" },
    el("thead", {}, el("tr", {}, th("signal"), th("before → after", "the runs before the change → the runs after it (a median for volume, turns and minutes; a per-run mean or a share otherwise)", "num"), th(""))),
    el("tbody", {}, ...rows));
}

/** What changed; more than MANY_RULES rule entries read as a count that opens onto them. */
function whatCell(what, key, opened) {
  const rules = what.filter((w) => w.kind === "rule");
  if (rules.length <= MANY_RULES) return whatChanged(what);
  const rest = what.filter((w) => w.kind !== "rule");
  const added = rules.filter((w) => !w.from).length, removed = rules.filter((w) => !w.to).length;
  const parts = [added ? `+${added} added` : "", removed ? `−${removed} removed` : "",
                 `${rules.length - added - removed} revised`].filter(Boolean).join(" · ");
  const list = el("div", { class: "chg-rules" }, whatChanged(rules));
  const btn = el("button", { type: "button", class: "chg-rules-toggle", "data-rules": rules.length,
                             title: `${parts} — show them` }, `${rules.length} rules revised`);
  const { paint, toggle } = disclosure(opened, `rules:${key}`, (open) => {
    list.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
  });
  btn.addEventListener("click", toggle);
  paint();
  return el("span", { class: "chg-what" },
    rest.length ? [whatChanged(rest), el("span", { class: "faint" }, " · ")] : null, btn, list);
}

const shortVersion = (v) => String(v).replace(/\.0$/, "");

/** The engine releases that ran inside a change's windows, a range once there are more than two. */
function enginesNote(engines) {
  if (!engines.length) return null;
  const text = engines.length > 2
    ? `engine ${shortVersion(engines[0])}–${shortVersion(engines.at(-1))} (${engines.length} releases)`
    : `engine ${engines.join(" · ")}`;
  return el("div", { class: "chg-engines faint",
                     title: `engine releases that ran inside these windows: ${engines.join(", ")}` }, text);
}

/** A row whose whole width toggles, apart from the links and buttons inside it. */
const clickToggles = (toggle) => (e) => { if (!e.target.closest("a, button")) toggle(); };

/** Show a disclosure's state on its keyboard-reachable `head` and the triangle in it. */
function paintHead(head, tri, open) {
  tri.textContent = open ? "▾" : "▸";
  head.setAttribute("aria-expanded", String(open));
}

/** One change: its row and its folded detail. */
function changeRows(ch, opened) {
  const key = ch.run_id || ch.at;
  const detail = el("tr", { class: "chg-detail" },
    el("td", { colspan: COLUMNS }, signalTable(ch.signals || []), momentDetail(ch.frictions)));
  const tri = el("span", { class: "tri" });
  const { paint, toggle } = disclosure(opened, key, (open) => {
    detail.hidden = !open;
    paintHead(head, tri, open);
  });
  const head = el("span", { class: "chg-toggle", ...asButton(toggle),
                            title: "show the signals this verdict was judged on" },
    tri, when(ch.at, { mode: "rel" }));
  const row = el("tr", { class: `chg-row${ch.verdict === "too few runs" ? " quiet" : ""}`,
                         "data-change": key, onclick: clickToggles(toggle) },
    el("td", { class: "inline" }, head),
    el("td", {}, whatCell(ch.what || [], key, opened), enginesNote(ch.engines || [])),
    el("td", { class: "num inline", "data-label": "runs",
               title: `${ch.runs_before} runs before → ${ch.runs_after} after` },
      `${ch.runs_before} → ${ch.runs_after}`),
    el("td", { class: "inline" }, el("span", { class: "v-line" },
      verdictChip(ch.verdict), ch.reconstructed ? rebuiltMark() : null)),
    el("td", { class: "inline" }, dimMarks(ch.dimensions)),
    el("td", { class: "inline", "data-label": "failures" }, momentCell(ch.frictions)));
  paint();
  return [row, detail];
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function day(v) {
  const d = toDate(v);
  return d ? `${d.getDate()} ${MONTHS[d.getMonth()]}` : "";
}

/** Consecutive `too few runs` changes as ONE row that opens onto them. `group` is newest first; it
 *  is keyed by its OLDEST change, which a newer one joining it does not move. */
function groupRows(group, opened) {
  const oldest = group.at(-1);
  const members = group.flatMap((ch) => changeRows(ch, opened));
  for (const r of members) r.classList.add("in-group");
  const tri = el("span", { class: "tri" });
  const { paint, toggle } = disclosure(opened, `group:${oldest.run_id || oldest.at}`, (open) => {
    for (const r of members) r.classList.toggle("collapsed", !open);
    paintHead(head, tri, open);
  });
  const first = day(oldest.at), last = day(group[0].at);
  const head = el("span", { class: "chg-toggle", ...asButton(toggle),
                            title: "each came before either side had enough runs to judge — show them" },
    tri, el("span", { class: "v-glyph faint", "aria-hidden": "true" }, "∅"),
    `${group.length} changes came faster than it ran`,
    el("span", { class: "faint mono" }, ` · ${first === last ? first : `${first}–${last}`}`),
    group.some((ch) => ch.reconstructed) ? rebuiltMark() : null);
  const row = el("tr", { class: "chg-group", "data-group": group.length, onclick: clickToggles(toggle) },
    el("td", { colspan: COLUMNS }, head));
  paint();
  return [row, ...members];
}

/** Nothing could be said of the change, by its rates or by the moment test. */
const unjudged = (ch) => ch.verdict === "too few runs" && ch.frictions?.status !== "judged";

/** The changes as table entries, each run of consecutive unjudged ones as a single group. */
function entriesOf(changes, opened) {
  const entries = [];
  let group = [];
  const flush = () => {
    if (group.length > 1) entries.push(groupRows(group, opened));
    else if (group.length) entries.push(changeRows(group[0], opened));
    group = [];
  };
  for (const ch of changes) {
    if (unjudged(ch)) { group.push(ch); continue; }
    flush();
    entries.push(changeRows(ch, opened));
  }
  flush();
  return entries;
}

/** The table of a routine's `changes`, newest first; `opened` is the view's Set of what is open. */
export function changesTable(changes, opened) {
  const entries = entriesOf(changes, opened);
  return el("div", { class: "tablewrap" }, el("table", { class: "list stack chg-table" },
    el("thead", {}, el("tr", {}, th("when"), th("what changed"),
      th("runs", "runs judged before → after the change", "num"), th("verdict"),
      th("c · c · e", "correctness · completeness · effectiveness: + better, − worse, ± mixed, · same"),
      th("failures", "the moment test: did the failures that repeated before the change come back after it? ✓ gone, + new, ⚠ the window reached across other changes"))),
    el("tbody", {}, ...foldEntries(entries, {
      keep: KEEP, key: "changes", state: opened, closed: `show ${entries.length - KEEP} older`,
      opened: "show newest only" }))));
}
