// Recipe health on a routine's development view: its runs bucketed by the recipe version that
// produced them, the regression flag on the newest change with its one-click roll-back, and the
// cautions (cautions.js), which answer the same question: is this routine's behaviour getting
// better or worse, and what changed.

import { api } from "/static/data/api.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { th } from "/static/components/ui/table.js";
import { landOn } from "/static/lib/landing.js";
import { cautionSections } from "/static/views/changes/cautions.js";
import { fmtNum, fmtPct } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el, queuedToast, toast, toastError } from "/static/lib/util.js";

const note = (text, cls = "") => el("div", { class: `muted small${cls}` }, text);

/** The share of this version's runs that went to their own process, marked when it reaches the
 *  fleet bar the payload serves; a dash when no run of it could be judged, which is not 0%. */
function overheadCell(b, bar) {
  if (b.overhead_median == null) {
    return el("td", { class: "num inline muted", "data-label": "med. process",
      title: b.runs ? "no run of this version was measured, or every one was too short to judge" : "" }, "—");
  }
  const over = bar != null && b.overhead_median >= bar;
  return el("td", { class: "num inline", "data-label": "med. process" },
    el("span", { class: over ? "health-over" : "",
      title: `median of ${b.overhead_runs} measured run(s) of this version`
        + (bar == null ? "" : ` · bar ${fmtPct(bar)}`) }, fmtPct(b.overhead_median)));
}

/** The median context volume of this version's runs; a dash when none recorded one, where the served
 *  median is a 0 that would read as the best possible version. */
function volumeCell(b) {
  return el("td", { class: "num inline", "data-label": "med. volume",
    title: b.volume_runs ? `median of ${b.volume_runs} run(s) of this version that recorded a volume`
      : b.runs ? "no run of this version recorded its volume" : "" },
  b.volume_runs ? fmtNum(b.volume_median) : "—");
}

function versionRow(b, { bar, canRevert, onRevert }) {
  const outcomes = ["ok", "partial", "failed", "aborted"].filter((k) => b[k]).map((k) => `${b[k]} ${k}`);
  return el("tr", {},
    el("td", { title: b.commit || "" },
      el("span", { class: "ref-tag" }, b.short || "?"),
      b.current ? el("span", { class: "chip ok", style: "margin-left:6px" }, "current") : null),
    el("td", { class: "muted", title: b.subject,
      style: "max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, b.subject || ""),
    el("td", { class: "muted inline" }, b.date ? String(b.date).slice(0, 10) : "—"),
    el("td", { class: "num inline", "data-label": "runs" }, String(b.runs)),
    el("td", {}, outcomes.join(" · ") || "—",
      b.inferred_runs ? el("span", { class: "muted small", title: "runs from before version stamping — attributed by date (can be off by one run around a change)" }, ` · ~${b.inferred_runs} date-mapped`) : null),
    el("td", { class: "num inline", "data-label": "med. turns" }, b.runs ? fmtNum(b.turns_median) : "—"),
    volumeCell(b),
    overheadCell(b, bar),
    el("td", { class: "num inline", "data-label": "asks", title: "decisions deferred to you during these runs" }, b.asks_deferred ? String(b.asks_deferred) : "—"),
    el("td", {}, canRevert
      ? el("button", { class: "btn small", title: "restore the recipe files to their state just before this change",
          onclick: () => onRevert(b.commit, b.short) }, "↩ roll back")
      : null));
}

function versionTable(versions, bar, onRevert) {
  const heads = ["version", "change", "date", "runs", "outcomes", "med. turns", "med. volume",
                 "med. process", "asks", ""];
  return el("div", { class: "tablewrap" },
    el("table", { class: "list stack" },
      el("thead", {}, el("tr", {}, ...heads.map((h) => th(h)))),
      el("tbody", {}, ...versions.map((b) => versionRow(b, {
        bar, onRevert, canRevert: b.current && versions.length > 1 && b.commit })))));
}

/** The banner on a flagged newest change. It only flags: rolling back is the reader's click. */
function regressionBanner(reg, onRevert) {
  return el("div", { class: "panel err", style: "margin-bottom:10px" },
    el("div", {}, `⚠ possible regression since recipe change ${reg.short} — "${reg.subject}"`),
    ...(reg.reasons || []).map((r) => el("div", { class: "small", style: "margin-top:4px" }, `· ${r}`)),
    el("div", { class: "row mt" },
      el("button", { class: "btn small danger", onclick: () => onRevert(reg.commit, reg.short) },
        "↩ roll back this change")));
}

/** Every node of the section for one health payload. */
function sections(h, { onRevert, onForget }) {
  const versions = h.versions || [];
  const parts = [];
  if (h.regression?.flagged) parts.push(regressionBanner(h.regression, onRevert));
  if (!h.tracked) {
    parts.push(note("no git history in this dir — recipe versions aren't tracked (conversations are unversioned by design)"));
  }
  if (versions.length) {
    parts.push(versionTable(versions, h.overhead_threshold, onRevert));
    if (versions.every((b) => !b.runs)) {
      parts.push(note("no runs recorded in the usage stream yet — health fills in as runs finish", " mt"));
    }
  } else if (h.tracked) {
    parts.push(note("no recipe-touching commits yet — versions appear once the recipe is committed"));
  }
  if (h.untracked?.runs) {
    parts.push(note(`${h.untracked.runs} run(s) could not be attributed to any recipe version`, " mt"));
  }
  return [...parts, ...cautionSections(h.cautions || {}, onForget)];
}

/** Fill `box` with the recipe health of `slug`; returns `{ reload, dispose }`, after which no read
 *  paints. `land` is a reminder's id: the FIRST paint lands on its row, once, so a live re-read
 *  never scrolls the reader again, and one no longer held is said instead. */
export function mountHealth(box, slug, { land = "" } = {}) {
  const routine = `/api/routines/${encodeURIComponent(slug)}`;
  const reads = newestRead();
  let toLand = land;

  async function reload() {
    const isNewest = reads.begin();
    let h;
    try { h = await api(`${routine}/health`); }
    catch (err) {
      if (isNewest()) box.replaceChildren(note(`health unavailable: ${err.message}`));
      return;
    }
    if (!isNewest()) return;
    box.replaceChildren(...sections(h, { onRevert, onForget }));
    if (toLand) landOnReminder(toLand);
    toLand = "";
  }

  function landOnReminder(id) {
    const row = box.querySelector(`tr[data-rem="${CSS.escape(id)}"]`);
    if (row) landOn(box.closest("#view") || box, row);
    else toast(`reminder ${id} is no longer held by ${slug} — it may have been deleted`, 5000);
  }

  async function onRevert(commit, label) {
    if (!(await confirmDialog(
      `Roll back recipe change ${label}? main.md / stages / tuning.yaml return to their state just before it (a new commit — nothing is lost). Config and state are untouched.`,
      { confirmLabel: "roll back" }))) return;
    try {
      queuedToast(await api(`${routine}/recipe/revert`, { method: "POST", body: { commit } }),
        "recipe rolled back");
      reload();
    } catch (err) { toastError(err, 5000); }
  }

  async function onForget(id, regex) {
    if (!(await confirmDialog(
      `Delete this routine's reminder ${id} (${regex})? Its tally goes with it — the `
      + "definition is what the counts are about. Runs stop being held on it immediately.",
      { confirmLabel: "delete" }))) return;
    try {
      await api(`${routine}/reminders/${id}`, { method: "DELETE" });
      toast("reminder deleted");
      reload();
    } catch (err) { toastError(err, 5000); }
  }

  reload();
  return { reload, dispose: reads.dispose };
}
