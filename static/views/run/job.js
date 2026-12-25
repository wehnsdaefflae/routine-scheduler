// The rail's JOBS section: which of the routine's jobs this run is working on, is owed, or
// checkpointed (docs/jobs.md). It reads the routine's job store, as the routine page's panel does: the
// run's own status names only the open job, and the engine clears that when the run ends.

import { api } from "/static/data/api.js";
import { pollWhileLive } from "/static/lib/poll.js";
import { chip, el } from "/static/lib/util.js";

const POLL_MS = 5000;
const LAST_MS = 1500;
const STATE_CHIP = { active: "idle", paused: "paused", done: "finished" };
const OUTCOME_CHIP = { advanced: "ok", "no-work": "idle", blocked: "paused", deferred: "partial" };
// what it is doing NOW leads
const RANK = { open: 0, due: 1, done: 2 };

/** What this run has to do with one job as `{ mark, note, outcome? }`, or null. The store's ledger
 *  belongs to the routine's LATEST run; an older one is known by the entry it left in the job's
 *  history, which keeps only the last few. */
function partOf(job, runId, ledgerIsOurs) {
  if (!ledgerIsOurs) {
    const entry = (job.history || []).find((h) => h.run === runId);
    return entry ? { mark: "done", outcome: entry.outcome, note: entry.summary } : null;
  }
  if (job.open) return { mark: "open", note: job.carry || job.brief };
  if (job.done) return { mark: "done", outcome: job.done, note: job.last?.summary };
  return job.due ? { mark: "due", note: job.why?.[0] } : null;
}

function markChip({ mark, outcome }) {
  if (mark === "open") return chip("working on it now", "running");
  if (mark === "due") return chip("due this run", "queued");
  return chip(outcome || "checkpointed", OUTCOME_CHIP[outcome] || "");
}

function jobNode({ job, part }) {
  return el("div", { "data-run-job": job.id, "data-job-mark": part.mark },
    el("div", { class: "rj-title" }, el("b", {}, job.title || job.id)),
    el("div", { class: "small" }, markChip(part), " ", chip(job.state, STATE_CHIP[job.state] || "")),
    el("div", { class: "rj-where faint small mono" }, `${job.id} · ${job.workspace || ""}`),
    // the rail is narrow and a brief is a paragraph: the whole of it is the tooltip
    part.note ? el("div", { class: "faint small prose", title: part.note }, part.note) : null);
}

function jobNodes(store, runId) {
  if (store.enabled === false) return [];
  const ledgerIsOurs = store.run?.run_id === runId;
  return (store.jobs || []).map((job) => ({ job, part: partOf(job, runId, ledgerIsOurs) }))
    .filter(({ part }) => part)
    .sort((a, b) => RANK[a.part.mark] - RANK[b.part.mark])
    .map(jobNode);
}

/** Add the section if the first read finds a job this run has to do with, and then keep it current:
 *  while the run is live, and once more after it ended, whose close-out settles the open job. Most
 *  routines keep no jobs; one read tells, and nothing asks again. */
export function mountRunJob(rail, { slug, runId, isLive }) {
  const host = el("div", { class: "runjob" });
  return pollWhileLive(host, async (mayPaint) => {
    const store = await api(`/api/routines/${slug}/jobs`);
    const added = rail.has("jobs");
    if (added && !mayPaint()) return;
    const nodes = jobNodes(store, runId);
    if (!added && !nodes.length) return;
    host.replaceChildren(...nodes);
    if (added) rail.toggle("jobs", nodes.length > 0);
    else rail.add("jobs", host);
  }, { isLive, everyMs: POLL_MS, lastMs: LAST_MS });
}
