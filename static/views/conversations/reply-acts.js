// What a reply's own controls (reply-controls.js) DO: ⑂ fork the conversation at that reply, ⟲ rewind it
// to there, ⚑ redo it on the uncensored model. The clicked reply names the turn, so nobody types one.
// All three wait for a finished reply; the two that cut the conversation ask first.

import { chooseDialog, confirmDialog, openModal } from "/static/components/ui/dialog.js";
import { modelOption } from "/static/components/ui/model-picker.js";
import { api } from "/static/data/api.js";
import { navigate, remount } from "/static/lib/router.js";
import { el, toast, toastError } from "/static/lib/util.js";

//: how long a cut run has to start again before the view re-reads it
const REMOUNT_MS = 800;

const refuse = (message) => toast(message, 4000, { error: true });

/** The view again, not the page: a cut changes this transcript and nothing else on screen. */
const remountSoon = () => setTimeout(remount, REMOUNT_MS);

/** Ask for a branch's NAME and an OPTIONAL first instruction. Resolves `{ name, instruction }`, or null
 *  on cancel. */
function forkDialog(parentName) {
  return new Promise((resolve) => {
    const msg = el("div", { class: "dlg-msg" }, "Branch this conversation from here.");
    const name = el("input", { type: "text", "data-nopersist": true,
      placeholder: "the branch's name" });
    name.value = `${parentName} (branch)`;
    const instruction = el("textarea", { "data-nopersist": true,
      placeholder: "what the branch should do first (optional)" });
    const ok = el("button", { class: "btn primary" }, "branch");
    const cancel = el("button", { class: "btn" }, "cancel");
    const panel = el("div", { class: "panel" }, msg,
      el("div", { class: "fork-form" },
        el("label", {}, "name"), name,
        el("label", {}, "first instruction"), instruction,
        el("div", { class: "fork-hint" },
          "with an instruction the branch starts working at once; leave it empty and it opens "
          + "idle, waiting for you")),
      el("div", { class: "row mt", style: "justify-content:flex-end; gap:8px" }, cancel, ok));
    const done = (value) => { close(); resolve(value); };
    ok.onclick = () => done({ name: name.value.trim(), instruction: instruction.value.trim() });
    cancel.onclick = () => done(null);
    // Enter confirms from the NAME only: in the instruction it is a newline
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target === name) { e.preventDefault(); ok.onclick(); }
    });
    const close = openModal(panel, { label: msg, focus: name, onCancel: () => done(null) });
  });
}

/** Fork the conversation `slug` at `turn` and open the branch; given an instruction it starts at once.
 *  `name` is the parent's title, which the dialog proposes a name from. */
export async function forkAt(slug, turn, { isLive, name }) {
  if (isLive()) {
    refuse("this conversation is mid-reply — branch it once the reply has finished");
    return;
  }
  if (!Number.isInteger(turn) || turn < 1) {
    refuse("a branch needs a turn number (1 or higher)");
    return;
  }
  const asked = await forkDialog(name);
  if (asked == null) return;
  try {
    const r = await api(`/api/conversations/${slug}/branch`,
      { method: "POST", body: { turn, name: asked.name, instruction: asked.instruction } });
    toast(r.started
      ? `branched at turn ${r.at_turn} — the branch is working on your instruction`
      : `branched at turn ${r.at_turn} — opening the branch`);
    navigate(`#/conversations/${r.slug}`);
  } catch (err) { toastError(err); }
}

/** Rewind the run `runId` to `turn`: every later reply is archived (reversible) and the conversation
 *  re-opens live from there. */
export async function rewindTo(runId, turn, { isLive }) {
  if (isLive()) {
    refuse("this conversation is mid-reply — rewind it once the reply has finished");
    return;
  }
  if (!runId || !Number.isInteger(turn) || turn < 1) {
    refuse("a rewind needs a finished turn to cut at");
    return;
  }
  const ok = await confirmDialog(
    `Rewind to turn ${turn}? Every reply after this one is archived (reversible) and the `
    + "conversation re-opens live from here.", { confirmLabel: "rewind" });
  if (!ok) return;
  try {
    const r = await api(`/api/runs/${runId}/rewind`, { method: "POST", body: { turn } });
    toast(`rewound to turn ${r.kept_through_turn} — reopening…`);
    remountSoon();
  } catch (err) { toastError(err); }
}

/** The flag's warning: every consequence in the order it happens, the irreversible one last. */
function flagWarning(message, takeover) {
  return el("div", { class: "flag-gate" },
    el("p", {}, el("strong", {}, "Flag this reply as a refusal?")),
    el("p", {}, "This reply and every reply after it are discarded — archived beside the "
      + "transcript, reversible by hand."),
    el("p", {}, "The message that produced it is re-sent:"),
    el("blockquote", { class: "flag-quote" }, message),
    el("p", {}, takeover),
    el("p", {}, "Actions already taken after that point — files written, messages sent — are ",
      el("strong", {}, "NOT"), " undone."));
}

/** The model that takes over once the person agreed, or a falsy value when they did not. A conversation
 *  without an uncensored model gets one picked here. */
async function confirmFlag(plan, { catalog, catalogMeta }) {
  const confirmLabel = "flag & re-send";
  if (plan.model) {
    const ok = await confirmDialog(flagWarning(plan.message, [el("strong", {}, plan.model),
      " answers it, and becomes this conversation's main model from now on."]), { confirmLabel });
    return ok ? plan.model : null;
  }
  const pick = el("select", { class: "flag-pick", "data-nopersist": "",
    "aria-label": "the model that takes over" },
    el("option", { value: "" }, "pick the model that takes over…"),
    catalog.map((n) => modelOption(n, catalogMeta[n])));
  return chooseDialog(flagWarning(plan.message,
    "This conversation has no uncensored model. Pick one below: it answers the message, and "
    + "becomes this conversation's uncensored and main model from now on."), pick, { confirmLabel });
}

/** Flag `reply` as a refusal: it and every later reply are archived, its message is re-sent, and the
 *  conversation's uncensored model answers it and stays the main model.
 *
 *  `reply` is `{ turn, ts }`: a reply that ran no turn of its own shares the number of the one before
 *  it. The warning quotes the message the SERVER says it will re-send, never the browser's reading. */
export async function flagRefusal(runId, reply, { isLive, catalog, catalogMeta }) {
  if (isLive()) {
    refuse("this conversation is mid-reply — flag a reply once the reply has finished");
    return;
  }
  if (!runId || !Number.isInteger(reply.turn)) {
    refuse("a flag needs a finished reply");
    return;
  }
  const { turn, ts } = reply;
  try {
    const plan = await api(`/api/runs/${runId}/flag-refusal?${
      new URLSearchParams({ turn: String(turn), ts })}`);
    const model = await confirmFlag(plan, { catalog, catalogMeta });
    if (!model) return;
    const r = await api(`/api/runs/${runId}/flag-refusal`, { method: "POST",
      body: { turn, ts, ...(plan.model ? {} : { model }) } });
    toast(`flagged as a refusal — ${r.model} takes over and answers your message…`, 5000);
    remountSoon();
  } catch (err) { toastError(err); }
}
