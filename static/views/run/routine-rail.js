// The run page's OTHER RUNS menu: every routine beside the run you are reading, each expandable
// to its previous runs (F619) — the counterpart of the conversation list beside a chat, folded
// into one menu in the run's head so the transcript has the page's width.
//
// The routine being read arrives OPEN, because its own runs are why the menu is there; every
// other row opens on click and reads ITS runs only then, so arriving on a run page costs ONE
// request however many routines the instance has. A run whose slug is NOT a routine (a
// conversation's run, a detached task's) gets no menu at all. No poller: a routine list does not
// change while a reader looks at one run.

import { api } from "/static/data/api.js";
import { fmtAbs } from "/static/lib/format.js";
import { moreMenu } from "/static/components/ui/more-menu.js";
import { el } from "/static/lib/util.js";

//: how far back a row expands. The rail answers "what did this routine do before this run",
//: which is a reading list, not an archive — the routine's own page carries the full index.
const RUNS_N = 12;

/** A state dot in the console's one shape for one, as the conversation list mounts it. */
function dot(state) {
  return el("span", { class: `dot ${state}`, role: "img", title: state,
                      "aria-label": `state: ${state}` });
}

/** Append the menu to `navHost` (the run page's head) and fill it; `{ host, ready }`. */
export function createRoutineRail(navHost, { runId }) {
  const slug = String(runId).split(":")[0];
  const list = el("div", { class: "rr-list" });
  const host = moreMenu("every routine and its previous runs", [list], { face: "Other runs" });
  host.classList.add("rr-menu");
  host.hidden = true;                   // shown once the read says this is a routine's run
  navHost.append(host);
  const drop = () => host.remove();

  /** One previous run: where it lands, when it ran, and what became of it. */
  function runRow(r) {
    const row = el("a", { class: "rr-run", href: `#/run/${r.run_id}` },
      dot(r.state),
      el("span", { class: "rr-when" }, fmtAbs(r.ts)),
      el("span", { class: "rr-state" }, r.state));
    if (r.run_id === runId) row.classList.add("on");
    return row;
  }

  /** One routine: its row, and the runs the row expands to. */
  function node(info) {
    const runs = el("div", { class: "rr-runs" });
    const name = el("span", { class: "rr-name" }, info.name || info.slug);
    // The row is the EXPANDER, so the way to the routine's own page is its own link: a name
    // that navigated would mean the one click this rail exists for never expands anything.
    const open = el("a", { class: "rr-open", href: `#/routine/${info.slug}`,
                           title: `open ${info.slug}`,
                           onclick: (e) => e.stopPropagation() }, "↗");
    const state = info.active_state || (info.last_run && info.last_run.state) || "idle";
    const row = el("summary", { class: "rr-row" }, dot(state), name, open);
    const box = el("details", { class: "rr-node", "data-routine": info.slug }, row, runs);
    if (info.slug === slug) {
      row.classList.add("on");
      box.open = true;                  // the routine being read arrives at its own runs
    }

    let loaded = false;
    async function fill() {
      if (loaded) return;
      loaded = true;
      let rows;
      try {
        rows = await api(`/api/runs?routine=${encodeURIComponent(info.slug)}&limit=${RUNS_N}`);
      } catch (err) {
        loaded = false;                 // a failed read is retried by folding and reopening
        runs.replaceChildren(el("div", { class: "rr-none" }, `couldn't read runs: ${err.message}`));
        return;
      }
      runs.replaceChildren(...(rows.length
        ? rows.map(runRow)
        : [el("div", { class: "rr-none" }, "no runs yet")]));
    }
    box.addEventListener("toggle", () => { if (box.open) fill(); });
    if (box.open) fill();
    return box;
  }

  const ready = (async () => {
    let routines;
    try {
      routines = await api("/api/routines");
    } catch {
      drop();                           // the rail is navigation: a failed read leaves the run alone
      return;
    }
    if (!routines.some((r) => r.slug === slug)) {
      drop();                           // not a routine's run — see the module note
      return;
    }
    list.replaceChildren(...routines.map(node));
    host.hidden = false;
  })();

  return { host, ready };
}
