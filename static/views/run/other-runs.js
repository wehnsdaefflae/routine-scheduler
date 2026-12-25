// The run page's OTHER RUNS menu: every routine, each opening onto its latest runs, so a reader moves
// between runs without leaving the page. The routine being read arrives open; any other reads its runs
// when it is opened, so the menu costs one run list however many routines there are.

import { api } from "/static/data/api.js";
import { fmtAbs } from "/static/lib/format.js";
import { moreMenu } from "/static/components/ui/more-menu.js";
import { el } from "/static/lib/util.js";

// a reading list; the routine's own page has them all
const RUNS_SHOWN = 12;

const dot = (state) => el("span", { class: `dot ${state}`, role: "img", title: state,
                                    "aria-label": `state: ${state}` });
const note = (text) => el("div", { class: "rr-none" }, text);

function runRow(run, here) {
  return el("a", { class: `rr-run${here ? " on" : ""}`, href: `#/run/${run.run_id}` },
    dot(run.state),
    el("span", { class: "rr-when" }, fmtAbs(run.ts)),
    el("span", { class: "rr-state" }, run.state));
}

/** One routine: a row that opens onto its runs. The way to its own page is a link beside the name,
 *  because a name that navigated could never open the row. */
function routineNode(routine, { slug, runId }) {
  const reading = routine.slug === slug;
  const runs = el("div", { class: "rr-runs" });
  const box = el("details", { class: "rr-node", "data-routine": routine.slug, open: reading },
    el("summary", { class: `rr-row${reading ? " on" : ""}` },
      dot(routine.active_state || routine.last_run?.state || "idle"),
      el("span", { class: "rr-name" }, routine.name || routine.slug),
      el("a", { class: "rr-open", href: `#/routine/${routine.slug}`, title: `open ${routine.slug}`,
                onclick: (e) => e.stopPropagation() }, "↗")),
    runs);
  let asked = false;
  async function fill() {
    if (asked) return;
    asked = true;
    try {
      const rows = await api(
        `/api/runs?routine=${encodeURIComponent(routine.slug)}&limit=${RUNS_SHOWN}`);
      runs.replaceChildren(...(rows.length ? rows.map((r) => runRow(r, r.run_id === runId))
        : [note("no runs yet")]));
    } catch (err) {
      asked = false;   // folding and opening the row asks again
      runs.replaceChildren(note(`couldn't read runs: ${err.message}`));
    }
  }
  box.addEventListener("toggle", () => { if (box.open) fill(); });
  if (reading) fill();
  return box;
}

/** Put the menu into `host` once the routine list is read; a run that is not a routine's gets none. */
export async function mountOtherRuns(host, { slug, runId }) {
  let routines;
  try { routines = await api("/api/routines"); }
  catch { return; }   // navigation only: the run page stands without it
  if (!routines.some((r) => r.slug === slug)) return;
  const menu = moreMenu("every routine and its previous runs",
    [el("div", { class: "rr-list" }, routines.map((r) => routineNode(r, { slug, runId })))],
    { face: "Other runs" });
  menu.classList.add("rr-menu");
  host.append(menu);
}
