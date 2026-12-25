// The routine's JOBS (docs/jobs.md), where a person STEERS the list its runs keep: every job with
// its state, what the last run made of it, its workspace and the gate checks that watch it, and
// the pause / resume / done buttons. Mounted only while the routine's job layer is on.
//
// The server refuses a change while a run is live — the run settled at boot what it owes — so the
// buttons then give way to a line saying so.

import { api } from "/static/data/api.js";
import { th } from "/static/components/ui/table.js";
import { newestRead } from "/static/lib/latest.js";
import { chip, el, toastError, when } from "/static/lib/util.js";

const STATE_CHIP = { active: "idle", paused: "paused", done: "finished" };
const OUTCOME_CHIP = { advanced: "ok", "no-work": "idle", blocked: "paused", deferred: "partial" };

function lastCheckpoint({ last }) {
  if (!last) return el("span", { class: "muted" }, "never processed");
  return el("span", {}, chip(last.outcome, OUTCOME_CHIP[last.outcome] || ""), " ",
    when(last.at, { mode: "rel" }));
}

/** Where the job stands in the run that is on now, or the one that comes next. */
function runMark(job) {
  if (job.open) return chip("open now", "running");
  if (job.done) return chip(`this run: ${job.done}`, OUTCOME_CHIP[job.done] || "idle");
  return job.due ? chip("due", "queued") : null;
}

/** The buttons that steer one job; `running` is whether a run is live. */
function actions(job, { running, setState }) {
  if (running) return el("span", { class: "muted small" }, "editable between runs");
  const button = (label, state) => el("button", { class: "btn small", "data-job-action": state,
    onclick: () => setState(job.id, state) }, label);
  return job.state === "active"
    ? el("span", { class: "row" }, button("pause", "paused"), button("done", "done"))
    : button("resume", "active");
}

function jobRow(job, controls) {
  const summary = job.last?.summary || "";
  const note = job.carry ? `carried: ${job.carry}` : job.why?.length ? `due: ${job.why[0]}` : summary;
  return el("tr", { "data-job": job.id },
    el("td", {},
      el("div", {}, el("b", {}, job.title || job.id)),
      el("div", { class: "muted small mono" }, `${job.id} · ${job.workspace}/`
        + (job.checks?.length ? ` · watched by ${job.checks.join(", ")}` : " · no gate check")
        + (job.origin ? ` · formerly the routine ${job.origin}` : ""))),
    el("td", { class: "inline" }, chip(job.state, STATE_CHIP[job.state] || ""), " ", runMark(job)),
    el("td", { class: "inline" }, lastCheckpoint(job)),
    el("td", { class: "muted prose", title: summary,
               style: "max-width:380px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" },
      note),
    el("td", {}, actions(job, controls)));
}

function panel({ jobs = [], problems = [] }, controls) {
  const intro = el("p", { class: "muted small" }, jobs.length
    ? `${jobs.length} job(s). Every job due in a run is opened and checkpointed before `
      + "that run may finish; what a run never checkpointed is carried to the next."
    : "No jobs yet — the routine creates them with its job action as work comes up.");
  const warnings = problems.map((p) => el("div", { style: "color:var(--err)" }, `⚠ ${p}`));
  if (!jobs.length) return el("div", { class: "panel" }, intro, ...warnings);
  return el("div", { class: "panel", style: "padding:0", "data-jobs-panel": "" },
    el("div", { style: "padding:10px 14px 0" }, intro, ...warnings),
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack" },
        el("thead", {}, el("tr", {},
          ["job", "state", "last checkpoint", "notes", ""].map((h) => th(h)))),
        el("tbody", {}, jobs.map((job) => jobRow(job, controls))))));
}

/** Mount the panel into `host`; `active` is whether a run is live now. Returns `{ reload, dispose }`:
 *  `reload({ running })` re-reads the jobs, moving that fact when it is given. */
export function mountJobs(host, slug, { active = false } = {}) {
  const reads = newestRead();
  let busy = active;

  async function setState(id, state) {
    try {
      await api(`/api/routines/${slug}/jobs/${encodeURIComponent(id)}`,
        { method: "PATCH", body: { state } });
      reload();
    } catch (err) { toastError(err); }
  }

  async function reload({ running } = {}) {
    if (running !== undefined) busy = running;
    const isNewest = reads.begin();
    let data;
    try { data = await api(`/api/routines/${slug}/jobs`); }
    catch (err) {
      if (isNewest()) host.replaceChildren(
        el("div", { class: "panel err" }, `jobs could not be read: ${err.message}`));
      return;
    }
    if (isNewest()) host.replaceChildren(panel(data, { running: busy, setState }));
  }

  reload();
  return { reload, dispose: reads.dispose };
}
