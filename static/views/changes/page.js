// Changes: the DEVELOPMENT view of the fleet (#/changes). Did a change help? The server finds every
// change from the runs' own fingerprints and judges it on the runs before against the runs after it;
// this page shows the fleet's weeks, each engine release, each model, effort and rule change, and
// the routines with a measured change, each leading to its own view (#/changes/<slug>).
//
// "≈" marks a reading drawn on runs rebuilt from history, and an archived routine still counts: it
// is named, unlinked. The history reaches back months, so each list shows its newest rows and folds
// the rest; a list the reader unfolded stays unfolded across the re-read a finished run brings.

import { api } from "/static/data/api.js";
import { verdictChip, whatText } from "/static/components/ui/change-marks.js";
import { th } from "/static/components/ui/table.js";
import { disclosure, foldEntries, none, rebuiltMark } from "/static/views/changes/folds.js";
import { onRunFinished } from "/static/views/changes/run-finished.js";
import { sparkStrip } from "/static/views/changes/sparkline.js";
import { FLEET_SERIES } from "/static/views/changes/week-series.js";
import { plural } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el, emptyState, skeleton, when } from "/static/lib/util.js";

const QUIET = new Set(["too few runs", ""]);
const MANY_QUIET = 3;

function table(cls, heads, rows) {
  return el("div", { class: "tablewrap" },
    el("table", { class: `list stack ${cls}` },
      el("thead", {}, el("tr", {}, ...heads)), el("tbody", {}, ...rows)));
}

/** ×0.50 — after ÷ before, each routine's runs read against its own median. */
const ratio = (r) => (r == null ? "—" : `×${r.toFixed(2)}`);
/** +10 pp — the change of the owed-lines-met share, in percentage points. */
function points(d) {
  if (d == null) return "—";
  const pp = Math.round(d * 100);
  return pp === 0 ? "±0 pp" : `${pp > 0 ? "+" : "−"}${Math.abs(pp)} pp`;
}

/** A routine's name as a chip: linked to its development view while it exists, muted and
 *  unlinked once archived (its runs still count). An archive is named `<slug>-<stamp>`. */
function routineChip(name, verdict, archived) {
  if (!archived.has(name)) {
    return verdictChip(verdict, { text: name, href: `#/changes/${encodeURIComponent(name)}` });
  }
  const slug = name.replace(/-\d{8}-\d{6}$/, "");
  const chip = verdictChip(verdict, { text: `${slug} (archived)` });
  chip.classList.add("v-archived");
  chip.dataset.archived = name;
  chip.title = `${name} — archived; its runs still count. ${chip.title}`;
  return chip;
}

/** One release, judged on the pooled runs of the routines that held still around it. */
function releaseRow(r) {
  const n = (r.routines || []).length;
  const notes = [
    r.smeared ? el("span", { title: "the median number of OTHER releases inside the judged windows — the verdict covers that stretch, not this release alone" },
      `+${plural(r.smeared, "release")} in window`) : null,
    r.confounded ? el("span", { title: `${plural(r.confounded, "routine")} changed at the same run, left out — their recipe, config or rules changed with the release` },
      `${r.confounded} left out`) : null,
  ].filter(Boolean);
  return el("tr", { "data-release": r.release, class: r.verdict === "too few runs" ? "quiet" : null },
    el("td", { class: "mono inline" }, r.release),
    el("td", { class: "inline" }, when(r.first_seen, { mode: "rel" })),
    el("td", { class: "num inline", "data-label": "routines",
               title: `${(r.routines || []).join(", ") || "none held still"} — pooled ${r.runs_before} runs before → ${r.runs_after} after` },
      String(n)),
    el("td", { class: "inline" }, el("span", { class: "v-line" },
      verdictChip(r.verdict), r.reconstructed ? rebuiltMark() : null)),
    el("td", { class: "num inline", "data-label": "volume" }, ratio(r.volume_ratio)),
    el("td", { class: "num inline", "data-label": "met" }, points(r.met_rate_delta)),
    el("td", { class: "chg-notes faint small" }, ...notes.flatMap((x, i) => (i ? [" · ", x] : [x]))));
}

function releases(rows, folds) {
  if (!rows.length) return none("no release has reached a routine that held still around it yet");
  return table("chg-releases", [
    th("release"), th("first seen"),
    th("routines", "routines whose behaviour key held still around the release — their runs pooled", "num"),
    th("verdict", "judged on the pooled runs before → after the release"),
    th("volume", "context volume per run after ÷ before, each routine against its own median", "num"),
    th("met", "change of the owed lines met", "num"), th("")],
  foldEntries(rows.map((r) => [releaseRow(r)]), {
    keep: 12, key: "releases", state: folds, closed: `show all ${rows.length} releases` }));
}

/** The routines a change reached, each with its own verdict; the quiet ones ("too few runs")
 *  fold into one count once there are more than MANY_QUIET (`key` in `folds` while open). */
function reachedChips(routines, archived, folds, key) {
  const entries = Object.entries(routines || {});
  const loud = entries.filter(([, v]) => !QUIET.has(v));
  const quiet = entries.filter(([, v]) => QUIET.has(v));
  const chips = loud.map(([name, v]) => routineChip(name, v, archived));
  if (quiet.length <= MANY_QUIET) {
    chips.push(...quiet.map(([name, v]) => routineChip(name, v, archived)));
    return el("span", { class: "v-chips" }, ...chips);
  }
  const rest = el("span", { class: "v-chips" }, ...quiet.map(([name, v]) => routineChip(name, v, archived)));
  const more = el("button", { type: "button", class: "chip bare disabled v-more",
                              title: `${quiet.length} routines met it too soon to judge on their own runs — show them` },
    `∅ ${quiet.length} too few runs`);
  const { paint, toggle } = disclosure(folds, key, (open) => {
    rest.hidden = !open;
    more.setAttribute("aria-expanded", String(open));
  });
  more.addEventListener("click", toggle);
  paint();
  return el("span", { class: "v-chips" }, ...chips, more, rest);
}

/** One model, effort or rule change: the verdict where it was the ONLY change at that run, and under
 *  it the batch's where it came with others. */
function fleetRow(r, archived, folds) {
  const reach = Object.keys(r.routines || {}).length;
  const t = r.together;
  return el("tr", { "data-change": `${r.kind}:${r.name}`, "data-to": r.to || "",
                    class: r.verdict === "too few runs" && !t ? "quiet" : null },
    el("td", { class: "mono inline", title: `${r.from || "—"} → ${r.to || "—"}` }, whatText(r),
      r.kind === "rule" && r.from && r.to   // a rule revised twice is two rows: which text it became
        ? el("span", { class: "faint" }, ` →${r.to.slice(0, 7)}`) : null),
    el("td", { class: "inline" }, when(r.at, { mode: "rel" })),
    el("td", {},
      el("div", { class: "v-line" }, verdictChip(r.verdict), r.reconstructed ? rebuiltMark() : null,
        el("span", { class: "faint small mono", "data-alone": r.alone,
                     title: `the verdict is pooled over the ${plural(r.alone, "routine")} where this was the ONLY change at that run — ${r.runs_before} runs before → ${r.runs_after} after` },
          `alone in ${r.alone} of ${reach}`)),
      t ? el("div", { class: "v-line v-together faint small", "data-together": t.verdict,
                      title: `pooled over every routine it reached, where it changed together with other things — what the batch did: ${t.runs_before} runs before → ${t.runs_after} after` },
        "with other changes:", verdictChip(t.verdict), t.reconstructed ? rebuiltMark() : null,
        el("span", { class: "mono" }, `(${plural(reach, "routine")})`)) : null),
    el("td", {}, reachedChips(r.routines, archived, folds, `quiet:${r.kind}:${r.name}:${r.from}:${r.to}`)));
}

function fleet(rows, archived, folds) {
  if (!rows.length) return none("no model, effort or rule change measured yet");
  return table("chg-fleet", [th("change"), th("since"),
    th("verdict", "pooled where this was the only change; the batch's verdict below it"),
    th("routines", "each routine that met this change, with its own verdict")],
  foldEntries(rows.map((r) => [fleetRow(r, archived, folds)]), {
    keep: 10, key: "fleet", state: folds, closed: `show all ${rows.length} changes` }));
}

function routines(rows) {
  if (!rows.length) return none("no routine has a measured change yet");
  return table("chg-routines", [th("routine"), th("changes", "", "num"), th("latest"), th("when")],
    rows.map((r) => el("tr", { "data-routine": r.routine },
      el("td", { class: "inline" },
        el("a", { class: "mono", href: `#/changes/${encodeURIComponent(r.routine)}` }, r.routine)),
      el("td", { class: "num inline", "data-label": "changes" }, String(r.changes)),
      el("td", { class: "inline" }, verdictChip(r.latest)),
      el("td", { class: "inline" }, when(r.at, { mode: "rel" })))));
}

/** The page; its teardown stops the re-read. */
export async function render(view) {
  view.classList.add("dev-view");
  const count = el("span", { class: "mono faint" });
  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("div", { class: "kicker dev" }, "development"),
      el("h1", {}, "Changes"),
      el("div", { class: "sub" },
        "Each change judged on its routine's runs before against after — flag-first, nothing reverts on its own. ",
        count))));
  const body = el("div", {}, skeleton(["40%", "100%", "100%", "60%"]));
  view.append(body);

  const folds = new Set();        // the lists a reader unfolded survive a live re-read
  const reads = newestRead();
  async function load() {
    const isNewest = reads.begin();
    let data;
    try { data = await api("/api/changes"); }
    catch (err) {
      if (isNewest()) body.replaceChildren(emptyState("✕", "changes unavailable", err.message));
      return;
    }
    if (!isNewest()) return;
    count.textContent = data.measured_runs ? `${data.measured_runs} measured runs` : "";
    if (!data.measured_runs) {
      body.replaceChildren(el("div", { class: "dev-none muted", "data-unmeasured": "" },
        "Nothing measured yet — measurement starts with the runs recorded from this release on."));
      return;
    }
    const archived = new Set(data.archived || []);
    const weeks = data.timeline || [];
    body.replaceChildren(...[
      weeks.length ? el("h2", { id: "sec-weeks" }, "Weeks") : null,
      sparkStrip(weeks, FLEET_SERIES),
      el("h2", { id: "sec-releases" }, "Releases"), releases(data.releases || [], folds),
      el("h2", { id: "sec-fleet" }, "Model & rule changes"), fleet(data.fleet || [], archived, folds),
      el("h2", { id: "sec-routines" }, "Routines"), routines(data.routines || []),
    ].filter(Boolean));
  }

  await load();
  const stop = onRunFinished(() => { load().catch(() => {}); });
  return () => { reads.dispose(); stop(); };
}
