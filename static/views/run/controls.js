// The run page's acts on the RUN itself: pause, abort and supervise while it is live; resume, rewind
// and undo once it has ended. An act answers with the server's own sentence, a refusal included.

import { api } from "/static/data/api.js";
import { confirmDialog, promptDialog } from "/static/components/ui/dialog.js";
import { TERMINAL } from "/static/lib/states.js";
import { act, el, toast } from "/static/lib/util.js";

/** Stops the run between turns, and releases it: one button for the two, by the state it is in. */
function pauseButton(runUrl) {
  let paused = false;
  const btn = el("button", { class: "btn small" }, "⏸ pause");
  btn.onclick = () => act(btn, () => api(`${runUrl}/${paused ? "resume" : "pause"}`, { method: "POST" }));
  return { btn, setPaused(now) {
    paused = now;
    btn.textContent = paused ? "▶ resume" : "⏸ pause";
  } };
}

function abortButton(runUrl, runId) {
  const btn = el("button", { class: "btn small danger armed" }, "✕ abort");
  btn.onclick = async () => {
    if (!(await confirmDialog(`Abort ${runId}?`, { confirmLabel: "abort" }))) return;
    act(btn, () => api(`${runUrl}/abort`, { method: "POST" }));
  };
  return btn;
}

/** Continues an ended run where it left off. It stays disabled once accepted: the page remounts. */
function resumeButton(runUrl, onReopened) {
  const btn = el("button", { class: "btn small", hidden: true }, "↻ resume run");
  btn.onclick = async () => {
    const accepted = await act(btn, () => api(`${runUrl}/resume-run`, { method: "POST" }));
    if (!accepted) return;
    btn.disabled = true;
    toast("resuming where it left off — reconnecting…");
    onReopened();
  };
  return btn;
}

/** Asks the live run for one supervisory rung at its next turn boundary. A request recorded on the
 *  run, because a routine has one active run at a time: a supervising second run is refused. */
function superviseButton(runUrl) {
  const btn = el("button", { class: "btn small", "data-supervise": "1",
    title: "ask for a supervisory rung at this run's next turn boundary" }, "👁 supervise");
  btn.onclick = async () => {
    const r = await act(btn, () => api(`${runUrl}/supervise`, { method: "POST" }));
    if (r) toast(r.supervise || "a rung runs at the next turn boundary", 5000);
  };
  return btn;
}

/** Reverts what the run wrote: its deliverables and the recipe, never `state/`. The plan is read
 *  before anything is asked, so the confirmation names the files, and a refusal says its reason
 *  where a disabled button could not. */
function undoButton(runUrl, runId) {
  const btn = el("button", { class: "btn small", hidden: true,
    title: "revert what this run wrote (deliverables and recipe; never state/)" }, "⤺ undo");
  btn.onclick = async () => {
    const plan = await act(btn, () => api(`${runUrl}/undo`));
    if (!plan) return;
    if (!plan.ok) { toast(plan.why || "nothing to undo", 8000, { error: true }); return; }
    const paths = plan.paths || [];
    const kept = (plan.protected || []).length;
    const ok = await confirmDialog(
      `Undo ${runId}? It reverts ${paths.length} file(s) — ${paths.join(", ")} — across `
      + `${(plan.commits || []).length} commit(s)`
      + (kept ? `, and leaves ${kept} state/ file(s) exactly as they are.` : ".")
      + " The run's own commits stay in the history, so this undo is itself undoable.",
      { confirmLabel: "undo the run" });
    if (!ok) return;
    const r = await act(btn, () => api(`${runUrl}/undo`, { method: "POST" }));
    if (r) toast(r.why || "undone", 6000);
  };
  return btn;
}

/** Re-opens an ended run live from a chosen turn: the remedy for one that died or derailed late in a
 *  conversation worth keeping. What came after the turn is archived. */
function rewindButton(runUrl, runId, onReopened) {
  const btn = el("button", { class: "btn small", hidden: true,
    title: "rewind to a chosen turn and continue from there" }, "⟲ rewind");
  btn.onclick = async () => {
    const answer = await promptDialog(
      `Rewind ${runId}: keep the transcript through which turn? Everything after it is `
      + "archived and the run re-opens live from that point.", { placeholder: "turn number" });
    if (answer == null) return;
    const turn = parseInt(answer, 10);
    if (!Number.isInteger(turn) || turn < 1) {
      toast("enter a turn number (1 or higher)", 4000, { error: true });
      return;
    }
    const r = await act(btn, () => api(`${runUrl}/rewind`, { method: "POST", body: { turn } }));
    if (!r) return;
    toast(`rewound to turn ${r.kept_through_turn} — reconnecting…`);
    onReopened();
  };
  return btn;
}

/** `{ inHead, inMenu, setState(state) }`: the buttons of the page's head, those of its ⋯ menu, and
 *  what shows which. `onReopened()` is called when an ended run was accepted back to life. */
export function createRunControls(runId, { onReopened }) {
  const runUrl = `/api/runs/${runId}`;
  const pause = pauseButton(runUrl);
  const abort = abortButton(runUrl, runId);
  const resume = resumeButton(runUrl, onReopened);
  const supervise = superviseButton(runUrl);
  const rewind = rewindButton(runUrl, runId, onReopened);
  const undo = undoButton(runUrl, runId);
  return {
    inHead: [pause.btn, abort, resume, supervise],
    inMenu: [rewind, undo],
    setState(state) {
      const ended = TERMINAL.has(state);
      for (const btn of [pause.btn, abort, supervise]) btn.hidden = ended;
      for (const btn of [resume, rewind, undo]) btn.hidden = !ended;
      pause.setPaused(state === "paused");
    },
  };
}
