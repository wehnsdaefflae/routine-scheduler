// The rail's BACKGROUND section: one row per detached task this conversation owns — its state and
// running time while it goes, then whether its result was handed back, and the files that landed.
// It reads when a run of one of its tasks starts or finishes, never on a timer; the only timer makes a
// live row's running time tick, and stops with the last live row.

import { api } from "/static/data/api.js";
import { fmtDur, toDate } from "/static/lib/format.js";
import { chip, el, toast, toastError } from "/static/lib/util.js";

//: The task states that mean the job is still going. Not lib/states.js: a task's `pending` (no run
//: yet) and `queued` (no directory yet) are not run states.
const LIVE = new Set(["pending", "queued", "starting", "running", "waiting_user", "paused"]);

//: how long after a cancel the task's new state has to be there
const AFTER_CANCEL_MS = 800;

/** True when `runId` (`<slug>:<ts>`) is a run of one of the tasks `taskids`, or of one this section has
 *  not seen yet: a task's id names its owner, `bg-<owner slug>-<random>`. */
function ownsRun(runId, taskids, ownerSlug) {
  const slug = String(runId || "").split(":")[0];
  return Boolean(slug) && (taskids.includes(slug) || slug.startsWith(`bg-${ownerSlug}-`));
}

function paintElapsed(node) {
  node.textContent = fmtDur((Date.now() - Number(node.dataset.since)) / 1000);
}

function elapsedNode(task) {
  const since = toDate(task.started);
  if (!since) return null;
  const node = el("span", { class: "bg-task-elapsed", title: "running for" });
  node.dataset.since = String(since.getTime());
  paintElapsed(node);
  return node;
}

/** Whether the RESULT arrived, which "finished" does not say: the hand-back is a later step. */
function deliveryNode(task) {
  return task.delivered
    ? el("span", { class: "bg-task-delivery on",
        title: "its result was handed back into this conversation" }, "delivered")
    : el("span", { class: "bg-task-delivery",
        title: "finished — its result has not reached this conversation yet" }, "awaiting delivery");
}

/** The section, mounted into `body` and shown by `rail` only while there is a task.
 *  `openArtifact(path)` opens a landed file in the artifacts panel: the file route needs the console's
 *  auth header, so an anchor cannot. Returns `{ paint, refresh, stop }`. */
export function createBackgroundTasks(body, { slug, rail, openArtifact }) {
  let rows = [];
  let tick = null;
  let stopped = false;

  function cancelButton(task) {
    const btn = el("button", { class: "bg-cancel", title: "cancel this background task" }, "✕");
    btn.onclick = async () => {
      btn.disabled = true;
      try { await api(`/api/conversations/${slug}/background/${task.taskid}/cancel`, { method: "POST" }); }
      catch (err) { toastError(err); btn.disabled = false; return; }
      toast("cancelling background task…");
      setTimeout(refresh, AFTER_CANCEL_MS);
    };
    return btn;
  }

  function taskNode(task) {
    const live = LIVE.has(task.state);
    const files = task.delivered ? task.files || [] : [];
    return el("div", { class: "bg-task-card", "data-taskid": task.taskid },
      el("div", { class: "bg-task" },
        chip(task.state, task.state),
        el("span", { class: "bg-task-label", title: task.summary || "" }, task.label),
        live ? cancelButton(task) : null),
      el("div", { class: "bg-task-meta" },
        live ? elapsedNode(task) : deliveryNode(task),
        task.run_id ? el("a", { class: "bg-task-run", href: `#/run/${task.run_id}`,
          title: `the task's own run page (${task.run_id})` }, "run") : null,
        ...files.map((path) => el("button", { type: "button", class: "attach-chip", title: path,
          onclick: () => openArtifact(path) }, "📎 ", String(path).split("/").pop()))));
  }

  function armTick() {
    clearInterval(tick);
    tick = !rows.some((t) => LIVE.has(t.state) && t.started) ? null : setInterval(() => {
      for (const n of body.querySelectorAll(".bg-task-elapsed")) paintElapsed(n);
    }, 1000);
  }

  function paint(next) {
    rows = Array.isArray(next) ? next : [];
    body.replaceChildren(...rows.map(taskNode));
    rail.toggle("background", rows.length > 0);
    armTick();
  }

  // One read at a time. A refresh asked for during a read is owed another one after it: the answer in
  // flight may predate what the event announced. However many were asked, one more is enough.
  let reading = false;
  let owed = false;
  async function refresh() {
    if (stopped) return;
    if (reading) { owed = true; return; }
    reading = true;
    try {
      const next = await api(`/api/conversations/${slug}/background`);
      if (!stopped) paint(next);
    } catch { /* transient — the last good render stands */ }
    reading = false;
    if (owed) { owed = false; refresh(); }
  }

  const onBus = (e) => {
    const ev = e.detail || {};
    if (ev.event !== "run_started" && ev.event !== "run_finished") return;
    if (ownsRun(ev.run_id, rows.map((t) => t.taskid), slug)) refresh();
  };
  window.addEventListener("rsched-bus", onBus);

  return {
    paint,
    refresh,
    /** The view's teardown; final — a read still in flight paints nothing and arms no timer. */
    stop() {
      stopped = true;
      window.removeEventListener("rsched-bus", onBus);
      clearInterval(tick);
    },
  };
}
