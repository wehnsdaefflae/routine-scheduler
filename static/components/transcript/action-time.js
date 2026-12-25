// How long an action has been running against its kind's operation limit — elapsed time, not a kill
// countdown — and, on a call still running, the ✕ that stops that one call. The two live together
// because this is what knows both facts the ✕ needs: the view is live, and the call has not ended.

import { limitFor, limitsKnown, onLimits } from "/static/data/action-limits.js";
import { el } from "/static/lib/util.js";

// The kinds a cancel can reach: a jailed child process the engine polls while it waits. Everything
// else is work inside the turn, with no process to stop.
const CANCELLABLE = ["util", "script", "shell"];

const DRAW_MS = 250;

const duration = (seconds) => seconds < 60 ? `${Math.floor(seconds)}s`
  : `${Math.floor(seconds / 60)}m ${Math.floor(seconds % 60)}s`;

/** The clock of one `assistant_action` event: `{ node, stop(ts, complete) }`. It ticks while the
 *  row is mounted and `isLive()`; `stop` freezes it at the time the call ended. `cancelAction(turn)`
 *  sends the cancel; it is keyed by turn, so one can never land on the next call. */
export function actionTime(ev, isLive = () => false, cancelAction = null) {
  const action = ev.payload || {};
  // Asked at every draw: the served limits may land after the first one.
  const limit = () => limitFor(action);
  const started = Date.parse(ev.ts);
  const turn = Number.isFinite(Number(ev.turn)) ? Number(ev.turn) : null;
  const bar = el("progress", { class: "action-time-bar", max: limit() || 1, value: 0,
    "aria-label": "Elapsed action time compared with operation timeout" });
  const label = el("span", { class: "action-time-label" });
  // A replayed row never BUILDS the control: a hidden button is still in the DOM, one
  // `hidden = false` away from offering a cancel for a turn long past.
  const cancelable = cancelAction && turn !== null && CANCELLABLE.includes(action.kind) && isLive();
  const cancel = cancelable
    ? el("button", { class: "action-cancel", type: "button", hidden: true,
        title: `Stop this ${action.kind} call (turn ${turn}). The run itself carries on.`,
        "aria-label": `Cancel the ${action.kind} call of turn ${turn}`, onclick: sendCancel }, "✕")
    : null;
  const node = el("div", { class: "action-time faint small",
    title: "Elapsed since the action was recorded. Operation limits exclude approval and setup time; this is not a kill countdown." }, bar, label, cancel);

  let timer = null;
  let stopped = false;
  let last = null;       // the arguments of the last draw, for the redraw once the limits land
  let cancelNote = "";   // what became of a cancel; part of every draw, or the next tick erases it

  function draw(end, complete = false) {
    last = [end, complete];
    const cap = limit();
    const elapsed = Number.isFinite(started) ? Math.max(0, (end - started) / 1000) : null;
    // Three states: a limit, a known absence of one, and not knowing yet, which claims nothing.
    const deadline = cap ? ` · ${duration(cap)} operation limit`
      : (limitsKnown() ? " · no fixed action deadline" : "");
    label.textContent = (cancelNote ? `${cancelNote} · ` : "") + (complete ? "completed · " : "")
      + (elapsed === null ? "time unavailable" : `${duration(elapsed)} elapsed`) + deadline;
    bar.max = cap || 1;
    bar.hidden = !cap || elapsed === null;
    if (cap && elapsed !== null) bar.value = Math.min(cap, elapsed);
  }

  function stop(ts, complete = true) {
    stopped = true;
    clearInterval(timer);
    node.classList.remove("running");
    if (cancel) cancel.hidden = true;   // its turn is past: the ✕ would stop nothing
    cancelNote = "";
    const end = Date.parse(ts);
    draw(Number.isFinite(end) ? end : Date.now(), complete);
  }

  async function sendCancel() {
    cancel.disabled = true;
    cancel.textContent = "…";
    let note;
    try {
      await cancelAction(turn);
      cancel.hidden = true;
      // The engine polls for the cancel, so the call ends shortly after this, not now.
      note = `cancel sent for turn ${turn} — stopping…`;
    } catch (err) {
      cancel.disabled = false;
      note = `cancel failed: ${err?.message || err}`;
    }
    cancel.textContent = "✕";
    if (stopped) return;   // the call ended while the cancel was out; its row says so already
    cancelNote = note;
    draw(Date.now());
  }

  draw(Date.now());
  onLimits(() => { if (last) draw(...last); });
  queueMicrotask(() => {
    if (stopped || !node.isConnected || !isLive()) return;
    node.classList.add("running");
    if (cancel) cancel.hidden = false;
    timer = setInterval(() => {
      if (!node.isConnected || !isLive()) return stop(null, false);
      draw(Date.now());
    }, DRAW_MS);
  });
  return { node, stop };
}
