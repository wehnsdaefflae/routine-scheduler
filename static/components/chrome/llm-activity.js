// The LLM activity dock: a hideable mirror of the model calls in flight across the whole backend, on
// every page. The daemon's task centre is the one truth and nothing here starts work: bus events move
// the mirror, and a periodic re-read of GET /api/llm-tasks catches what the bus dropped and prunes
// what is over. An event that arrives while that read is out is applied again on top of it, because the
// snapshot may be older. It fills `#llm-tasks`, a slot in the docks column that base.css alone positions.

import { api } from "/static/data/api.js";
import { fmtTokens } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { asButton, el, storage } from "/static/lib/util.js";

const KEY_OPEN = "llm-tasks-open";   // "1" = the panel is open, else only the pill
const RECONCILE_MS = 10000;
const RENDER_MS = 80;                // events come in bursts: one paint for each

// The statuses of a call that has not ended, as rsched/daemon/llm_tasks.py's IN_FLIGHT. A retrying
// call counts: it is what holds the run up.
const IN_FLIGHT = new Set(["running", "retrying"]);
const inFlight = (calls) => calls.filter((t) => IN_FLIGHT.has(t.status)).length;

/** The mirror: `processes` (a run, a routine build) and `calls`, by id, as the server words them. */
function createMirror() {
  const processes = new Map();
  const calls = new Map();
  const expanded = new Set();   // the processes whose calls are listed

  function applyProcess(ev) {
    if (ev.phase === "opened") {
      processes.set(ev.id, { id: ev.id, kind: ev.kind, label: ev.label, run_id: ev.run_id,
                             closed: false });
      // a run has too many turns to list unasked
      if (ev.kind === "run") expanded.delete(ev.id);
      else expanded.add(ev.id);
    } else if (ev.phase === "closed") {
      const p = processes.get(ev.id);
      if (p) { p.closed = true; if (ev.error) p.error = ev.error; }
      // a call still in flight when its process ended was killed with it
      for (const t of calls.values()) {
        if (t.process_id === ev.id && IN_FLIGHT.has(t.status)) t.status = "error";
      }
    }
  }

  return {
    /** Take one bus event; false when it is not about a model call. */
    apply(ev) {
      if (ev.event === "llm_task") calls.set(ev.id, { ...calls.get(ev.id), ...ev });
      else if (ev.event === "llm_process") applyProcess(ev);
      else return false;
      return true;
    },
    /** Replace everything with the server's snapshot; what the reader unfolded stays unfolded. */
    load(snap) {
      processes.clear();
      for (const p of snap.processes || []) processes.set(p.id, p);
      calls.clear();
      for (const t of snap.tasks || []) calls.set(t.id, t);
      for (const id of [...expanded]) if (!processes.has(id)) expanded.delete(id);
    },
    running: () => inFlight([...calls.values()]),
    isExpanded: (id) => expanded.has(id),
    toggle(id) { if (!expanded.delete(id)) expanded.add(id); },
    /** Every process with its calls, and the calls that belong to none. */
    grouped() {
      const groups = new Map([...processes.values()].map((p) => [p.id, { process: p, calls: [] }]));
      const loose = [];
      for (const t of calls.values()) (groups.get(t.process_id)?.calls || loose).push(t);
      return { groups: [...groups.values()], loose };
    },
  };
}

const statusDot = (status) => el("span", { class: `lt-dot ${status}`, "aria-hidden": "true" });

/** Which attempt a retried call is on and what ended the one before, which tells a hung call from a
 *  slow one; null on a first attempt. */
function retryNote(t) {
  if (!t.attempt || t.attempt < 2) return null;
  const attempt = `attempt ${t.attempt}${t.tries ? ` of ${t.tries}` : ""}`;
  return el("span", { class: "lt-attempt", title: t.after || "" },
    t.after ? `${attempt} — after ${t.after}` : attempt);
}

function callRow(t) {
  const status = t.status || "running";
  const model = [t.endpoint, t.model].filter(Boolean).join(" / ");
  return el("div", { class: `lt-task ${status}`, "data-lt-status": status },
    statusDot(status),
    el("div", { class: "lt-task-body" },
      el("div", { class: "lt-purpose" }, t.purpose || "LLM call"),
      el("div", { class: "lt-meta" },
        model ? el("span", { class: "lt-model" }, model) : null,
        retryNote(t),
        t.usage ? el("span", { class: "lt-usage" }, fmtTokens(t.usage)) : null,
        t.error ? el("span", { class: "lt-err" }, t.error) : null)));
}

/** What a process's calls are doing, in words: a bare done/total reads as nothing happening while
 *  every call is in flight. */
function callCount(calls) {
  const running = inFlight(calls);
  const failed = calls.filter((c) => c.status === "error").length;
  if (running) return `${running} running`;
  if (failed) return failed === calls.length ? `${failed} failed` : `${failed} of ${calls.length} failed`;
  return calls.length ? `${calls.length} done` : "no calls";
}

function processRow({ process: p, calls }, isOpen, onToggle) {
  const failed = p.error || calls.some((c) => c.status === "error");
  const state = !p.closed ? "running" : failed ? "error" : "done";
  return el("div", { class: "lt-proc" },
    el("div", { class: `lt-proc-head ${state}`, onclick: onToggle, ...asButton(onToggle),
                "aria-expanded": String(isOpen), "data-lt-proc": p.id },
      el("span", { class: "lt-caret" }, isOpen ? "▾" : "▸"),
      statusDot(state),
      el("span", { class: "lt-proc-label" }, p.label || p.id),
      el("span", { class: "lt-proc-count" }, callCount(calls))),
    isOpen ? el("div", { class: "lt-proc-children" }, calls.map(callRow)) : null);
}

/** Fill the dock's slot and keep it current, once, at boot. */
export function initLlmActivity() {
  const slot = document.getElementById("llm-tasks");
  if (!slot) return;
  const mirror = createMirror();
  const reads = newestRead();
  let open = storage.get(KEY_OPEN) === "1";
  let paintTimer = null;
  let sinceRead = null;   // the events since the newest read began, null while none is out

  const pill = el("button", { class: "lt-pill", type: "button", title: "LLM activity",
                              onclick: () => setOpen(true) });
  const panel = el("div", { class: "lt-panel", hidden: true });
  slot.replaceChildren(pill, panel);
  slot.hidden = false;

  function setOpen(v) {
    open = v;
    storage.set(KEY_OPEN, v ? "1" : "0");
    render();
  }

  function renderPill(running) {
    pill.className = `lt-pill${running ? " active" : ""}`;
    pill.replaceChildren(el("span", { class: "lt-bolt", "aria-hidden": "true" }, "⚡"),
      el("span", { class: "lt-pill-n" }, running ? String(running) : "LLM"));
  }

  function renderPanel(running) {
    const { groups, loose } = mirror.grouped();
    const rows = [
      ...groups.map((g) => processRow(g, mirror.isExpanded(g.process.id),
        () => { mirror.toggle(g.process.id); render(); })),
      ...loose.map(callRow)];
    // every event rebuilds the panel: the control the keyboard is on keeps the focus
    const held = panel.contains(document.activeElement) ? document.activeElement : null;
    panel.replaceChildren(
      el("div", { class: "lt-head" },
        el("span", { class: "lt-title" }, "LLM activity"),
        el("span", { class: "lt-head-n" }, running ? `${running} running` : "idle"),
        el("button", { class: "lt-close", type: "button", title: "collapse",
                       onclick: () => setOpen(false) }, "–")),
      rows.length ? el("div", { class: "lt-list" }, rows)
        : el("div", { class: "lt-empty" }, "No LLM calls in flight."));
    if (held) {
      const same = held.dataset.ltProc
        ? [...panel.querySelectorAll("[data-lt-proc]")].find((n) => n.dataset.ltProc === held.dataset.ltProc)
        : panel.querySelector(".lt-close");
      same?.focus({ preventScroll: true });
    }
  }

  function render() {
    pill.hidden = open;   // one handle at a time
    panel.hidden = !open;
    (open ? renderPanel : renderPill)(mirror.running());
  }

  async function reconcile() {
    const isNewest = reads.begin();
    sinceRead = [];
    let snap = null;
    try { snap = await api("/api/llm-tasks"); }
    catch { /* the daemon lamp reports the link */ }
    if (!isNewest()) return;
    const missed = sinceRead;
    sinceRead = null;
    if (!snap) return;
    mirror.load(snap);
    missed.forEach(mirror.apply);
    render();
  }

  window.addEventListener("rsched-bus", (e) => {
    const ev = e.detail || {};
    if (!mirror.apply(ev)) return;
    sinceRead?.push(ev);
    if (paintTimer) return;
    paintTimer = setTimeout(() => { paintTimer = null; render(); }, RENDER_MS);
  });
  render();
  reconcile();
  // only for a dock somebody can see: a background tab skips the re-read and catches up on return
  const whileSeen = () => { if (!document.hidden) reconcile(); };
  setInterval(whileSeen, RECONCILE_MS);
  document.addEventListener("visibilitychange", whileSeen);
}
