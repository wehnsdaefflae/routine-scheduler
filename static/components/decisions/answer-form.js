// The ONE answer form — every surface that lets the user answer a question (Decisions
// page, run view, conversation, clarify session, transcript inline, chat inline) builds its form
// here instead of hand-rolling a copy. The component owns the core: input + option
// buttons + default line + ask-back + submit + keyboard + draft persistence + error
// toast. Page chrome (meta chips, expires notes, lifecycle controls, settled states)
// stays with the host, which gets `{ node, input, submit, setSettled }` back — `input`
// so a host can manage focus order, `setSettled` so a bus event can close the form.
//
// IT RENDERS THROUGH A2UI (D321 step 1). The controls are no longer built as DOM here: they are
// DECLARED as a surface (`answer-surface.js`), fed to a `SurfaceStore` exactly as a transport
// would feed an agent's stream, and drawn by the protocol's renderer. This is the form every
// other ask surface builds on, so converting it is what makes the rest inherit the A2UI answer
// path instead of each re-deriving one.
//
// IT IS THE FORM'S INTERNAL RENDERER, NOT A SECOND MODE. The returned contract is unchanged and
// no host was touched: a surface the host opts into would be the comparison-rendering-beside-the-
// card shape the operator has explicitly moved past, and it would leave six surfaces answering
// through two code paths — which is how the one answer shape forks.
//
// WHAT THE PROTOCOL CANNOT OWN, and why the field is still this module's node. The renderer
// repaints a whole surface on every write to the data model, so an A2UI-drawn `TextField` is a
// NEW element after each keystroke. This field's IDENTITY is the contract: the Decisions page
// keeps `form.input` in its arrow-key order and reads `.value` for a decline reason, form
// persistence keys the draft on its `data-persist`, and the phone layout rule sizes it by its
// class. So the field (and whatever the host passes as extra controls) is mounted into the
// surface through a `HostSlot` — the same node handed back on every paint, which is what lets a
// repaint the protocol causes leave a half-typed answer, its caret and its draft alone.
//
// THE ANSWER STILL TRAVELS ONE ROUTE. Every gesture is an A2UI agent EVENT, and this module turns
// each into the `submitText` its host injected — the host's own call to
// `POST /api/questions/{qid}/answer`. The surface posts nothing: `answerfile.write` is the only
// writer of the inbox's `answer-*` file, and a form that posted its own body would break that.

import { api } from "/static/data/api.js";
import { answerSurface, EVENTS } from "/static/components/decisions/answer-surface.js";
import { configProposal } from "/static/components/decisions/config-proposal.js";
import { dropSlot, hostSlot } from "/static/a2ui/widgets-answer.js";
import { forgetField } from "/static/lib/formpersist.js";
import { markAnswered } from "/static/data/questions-store.js";
import { md } from "/static/lib/md.js";
import { mountSurface } from "/static/a2ui/render.js";
import { SurfaceStore } from "/static/a2ui/surface.js";
import { el, toast, toastError, when } from "/static/lib/util.js";

//: One surface id per FORM: two forms for the same decision live on one page (a card's own, and
//: one a view mounts beside it), and a shared id is the integrity error the store is right to
//: raise.
let forms = 0;

export function answerForm(q, {
  control = "textarea",        // "textarea" (Ctrl+Enter sends) | "input" (Enter sends)
  placeholder = "your answer… (Ctrl+Enter sends)",
  numbered = false,            // option buttons labeled "1 · a" + digit keys 1-9 prefill
  defaultLine = true,          // "↪ without an answer: …" under the options (if q.default)
  askBack = false,             // the intermediate-reply button (submit(true))
  quick = false,               // buttons-only strip: the option / typed-decision buttons
  //                              submit as usual, but no free-text row and no ask-back.
  //                              For the chat/transcript inline rendering of a BLOCKING
  //                              question — the pinned panel keeps the one full form
  //                              (F264) while the decision stays one click away where the
  //                              user is actually reading (R132).
  onArrow = null,              // (±1) => — ArrowUp/Down focus moves (Decisions page)
  submitText,                  // REQUIRED: async (text, intermediate, decision) — the API call
  //                              (decision set = an access-request button; text is null then)
  toastText = null,            // (intermediate) => string | null — success toast
  onSuccess = null,            // (text, intermediate) => — host's post-send behavior
  extraControls = null,        // node(s) beside the send button (lifecycle etc.)
} = {}) {
  const options = q.options || [];
  // An ACCESS REQUEST (the record carries grant-entity ids): the typed decisions replace
  // free-form options. `recreate:` entities never offer "allow forever" — a fresh
  // deletion must always outrank an old grant, so that class is per-run only. Once-
  // grantable classes also offer "allow once": turn-action ones (action/util/runs, D65)
  // are revoked after exactly one matching action; secret/fs ones (D76)
  // are spent — coarser, as approved — by the next util invocation that receives them
  // (declared-env injection / mounted roots) or a file action under the fs root.
  // connection/machine grants stay four-state (a binding, not a spendable use).
  const request = Array.isArray(q.request) ? q.request : [];
  const ONCE_CLASSES = ["action:", "util:", "runs:", "secret:", "fs-read:", "fs-write:"];
  const onceOk = request.length > 0
    && request.every((e) => ONCE_CLASSES.some((p) => e.startsWith(p)));
  const DECISIONS = [
    ["allow_now", "allow now", "grant it for the asking run only — nothing persists"],
    ["allow_once", "allow once", "grant exactly ONE matching action — the engine revokes it the moment it is used"],
    ["allow_forever", "allow forever", "record the grant in the routine's config"],
    ["deny_now", "deny now", "decline for this run — the routine works without it"],
    ["deny_forever", "never", "decline forever — the routine stops asking for this"],
  ].filter(([key]) => (key !== "allow_forever" || !request.every((e) => e.startsWith("recreate:")))
    && (key !== "allow_once" || onceOk));
  // ALWAYS a textarea (user order 2026-08-15, F346): an answer is prose, and a one-line
  // slot punishes any thought longer than a word. `control` now ONLY sets the Enter
  // behavior ("input": Enter always sends; "textarea": Ctrl/Cmd+Enter sends, Enter breaks line).
  // Flex lives on the .answer-input class, not inline — inline flex would beat the
  // mobile full-width stylesheet rule (F238).
  //
  // It is THIS module's element and not one the renderer draws, for the reason the header gives:
  // a repaint must not replace the field a host is holding, a draft is keyed on, or a caret sits
  // in. It reaches the surface as a host slot.
  const input = el("textarea", { rows: "1", placeholder,
    "data-persist": `answer-${q.qid}`, class: "answer-input" });
  // What the host puts beside the send button is the HOST's vocabulary (the Decisions page's
  // brief field, its lifecycle controls) and must not become the answer form's, so it rides the
  // surface the same way the field does: as a node, in a slot.
  const extras = extraControls ? el("div", { class: "row", style: "gap:8px" },
                                    ...[extraControls].flat().filter(Boolean)) : null;

  forms += 1;
  const surfaceId = `answer:${q.qid ?? "none"}:${forms}`;
  const fieldSlot = hostSlot(input);
  const extrasSlot = extras ? hostSlot(extras) : null;
  const store = new SurfaceStore();
  const node = el("div", { "data-answer-form": String(q.qid ?? "") });

  // ONE answer in flight, whichever control starts it — send, ask back, an option, a typed
  // decision or a key. Only the button pressed used to be disabled, so a double-click on an
  // option (or Enter pressed twice) posted the answer twice: two toasts, two onSuccess — and on
  // the Decisions page the second spliced ANOTHER question's input out of the arrow-key order.
  // A sent answer leaves the form locked (the host settles it); a failed one unlocks it.
  //
  // The lock travels as DATA now: one write to `/sending`, and every control that could start a
  // second answer is drawn disabled on the repaint that follows. Nothing iterates over buttons,
  // so a control added to the surface later cannot be the one the loop forgot.
  let sending = false;
  const lock = (on) => {
    if (!store.get(surfaceId)) return;        // settled: the surface is gone, nothing to lock
    store.apply({ updateDataModel: { surfaceId, path: "/sending", value: Boolean(on) } });
  };
  // A sent answer is recorded in the shared store, so an /api/questions read that STARTED
  // before the POST cannot repaint this question as open and put a fresh enabled button under
  // the cursor (F780). It goes through the ONE exit every success path already takes, because
  // a recording forgotten at one of four call sites is the defect back on that surface alone.
  // An INTERMEDIATE reply is deliberately not recorded: that question stays open by design.
  const settled = (text, intermediate) => {
    if (!intermediate) markAnswered(q.qid, text);
    onSuccess?.(text, intermediate);
  };
  const decide = async (decision) => {
    if (sending) return;
    sending = true;
    lock(true);
    try {
      await submitText(null, false, decision);
      forgetField(input);
      const phrase = DECISIONS.find(([key]) => key === decision)?.[1] || decision;
      const note = toastText?.(false);
      if (note) toast(note);
      settled(phrase, false);
    } catch (err) {
      if (err.status === 404) {   // already resolved elsewhere (answered on another surface,
        // expired, or the run moved on) — a benign end-state. Settle the card instead of a red
        // error toast (which also logs a UI-friction trace event) + re-enabled buttons that
        // only invite a doomed retry (F259).
        toast("already answered elsewhere");
        const phrase = DECISIONS.find(([key]) => key === decision)?.[1] || decision;
        settled(phrase, false);
        return;
      }
      toastError(err);
      sending = false;
      lock(false);
    }
  };

  const submit = async (intermediate = false) => {
    const text = input.value.trim();
    if (!text || sending) return;
    sending = true;
    lock(true);
    try {
      await submitText(text, intermediate);
      forgetField(input);   // submitted — the draft must never refill this field
      const note = toastText?.(intermediate);
      if (note) toast(note);
      settled(text, intermediate);
    } catch (err) {
      if (err.status === 404) {   // already resolved elsewhere — benign end-state, not an error (F259)
        toast("already answered elsewhere");
        forgetField(input);
        settled(text, intermediate);
        return;
      }
      toastError(err);
      sending = false;
      lock(false);
    }
  };

  // The surface's agent events, routed. An event this host does not handle is REPORTED in place
  // and nothing is posted: an agent naming an event with no handler is a protocol mismatch, and
  // the surface saying so is how that gets found — swallowing it is how a decision looks
  // answered and is not.
  const onEvent = (event) => {
    if (event.name === EVENTS.option) {
      // one-click decision (F189): clicking an option SUBMITS it — free text stays possible via
      // the input; digit keys still only prefill (editable before Enter).
      input.value = String(event.context?.option ?? "");
      submit(false);
      return;
    }
    if (event.name === EVENTS.submit) { submit(false); return; }
    if (event.name === EVENTS.askBack) { submit(true); return; }
    if (event.name === EVENTS.grant) { decide(String(event.context?.decision ?? "")); return; }
    node.append(el("div", { class: "a2-error", "data-code": "UNKNOWN_EVENT" },
                   `this surface sent "${event.name}", which this host does not handle`));
  };

  const message = answerSurface(q, { surfaceId, fieldSlot, extrasSlot, options, request,
                                     decisions: DECISIONS, numbered, defaultLine,
                                     askBack: askBack && !quick, quick });
  let renderer = null;
  try {
    store.apply(message);
    renderer = mountSurface(node, store, surfaceId, { onEvent });
  } catch (error) {
    // A PROTOCOL error is worth showing with its code: it means the envelope composed beside
    // this module is not one the renderer accepts, which is a defect in one of the two rather
    // than a problem with the question. The form is unusable either way — saying so beats an
    // empty frame, which is the one state a reader cannot tell from "nothing is being asked".
    node.append(el("div", { class: "a2-error", "data-code": error?.code || "PROTOCOL_ERROR" },
                   error?.message || "this question could not be drawn"));
  }

  input.onkeydown = (e) => {
    if (e.key === "Enter" && (control === "input" || e.ctrlKey || e.metaKey)) {
      e.preventDefault(); submit(false);
    } else if (onArrow && e.key === "ArrowDown") { e.preventDefault(); onArrow(1); }
    else if (onArrow && e.key === "ArrowUp") { e.preventDefault(); onArrow(-1); }
    else if (numbered && /^[1-9]$/.test(e.key) && !input.value && options[+e.key - 1]) {
      e.preventDefault(); input.value = options[+e.key - 1];
    }
  };

  // Settling is the protocol's own `deleteSurface`, not a node swap: a question that has been
  // answered is not a question, and the renderer's subscription repaints the surface empty —
  // which is also what detaches the field, so no settled form can be typed into. The renderer
  // and the store are this form's alone, so dropping the node drops the only subscriber; the
  // slots are released here because that table outlives the form.
  const setSettled = (note) => {
    if (store.get(surfaceId)) store.apply({ deleteSurface: { surfaceId } });
    renderer?.destroy();
    dropSlot(fieldSlot);
    if (extrasSlot) dropSlot(extrasSlot);
    node.replaceChildren(el("span", { class: "faint small" }, note));
  };
  return { node, input, submit, setSettled };
}


/** The blocking-question panel (run view + conversation — the same decision-record shape):
 * the ❓ prompt, the util-approval tag when the record is one, the timeout/Decisions line
 * when it expires, the CONFIG PROPOSAL with its apply control when the record carries one,
 * and the shared answer form. Renders into `box` (cleared first); a null question just
 * clears it.
 *
 * F807/R3060: a blocking question carrying a `config_patch` used to render here as prose with
 * no proposal and no control, because the live question published into status.json carried no
 * patch (`engine/asks/protocol.py` now publishes `config_bridge.live_fields`). The operator — who
 * is READING the conversation the run is waiting in — could answer here and apply only on the
 * Decisions page, and nothing on this card said so. The apply control sits ABOVE the form
 * because answering is not applying (R2189, the operator's ruling of 2026-10-05): the patch
 * has to be taken before the answer resumes the run and the engine clears this card.
 */
export function questionPanel(box, q, { onAnswered } = {}) {
  box.replaceChildren();
  if (!q) return;
  const form = answerForm(q, {
    submitText: (text, intermediate, decision) => api(`/api/questions/${q.qid}/answer`,
      { method: "POST", body: decision ? { decision } : { text, intermediate } }),
    askBack: true,
    toastText: (i) => (i ? "sent — the model will reply and re-ask" : "answer sent"),
    onSuccess: () => { box.replaceChildren(); onAnswered?.(); },
  });
  // The config bridge, from the ONE factory the Decisions page mounts (components/
  // config-proposal.js): the proposal body, the surface routing and the honesty gate that
  // verifies every key landed. `host` is the panel's own slot, so the applied receipt
  // replaces the proposal here rather than landing beside it.
  const configSlot = el("div", {});
  const configBar = configProposal(q, {
    host: configSlot,
    clearWarn: () => configSlot.closest(".panel")?.classList.remove("warn"),
    onApplied: () => {},
  });
  if (configBar) {
    configSlot.append(configBar, el("div", { class: "small faint mt" },
      "answering never applies it — take the change here first; afterwards the proposal "
      + "waits on the Decisions page"));
  }
  // Label on its own line, body as a BLOCK: a question is prose the user has to read before
  // deciding; a run that lays out a table of counts or a numbered list before asking gets it
  // rendered rather than shown as literal pipes. The label cannot share a line with a block.
  box.append(el("div", { class: "panel warn mt" },
    el("div", { class: "evlabel" },
      "❓ ", q.type === "util-approval" ? el("strong", {}, "[util approval]")
        : q.type === "request" ? el("strong", {}, "[access request]")
        : q.type === "command-approval" ? el("strong", {}, "[root command]") : null),
    md(q.question || "", "md prose"),
    q.expires ? el("div", { class: "faint small" },
      "the run continues without you ", when(q.expires, { mode: "rel" }),
      configBar ? " — the proposed change stays unapplied unless you take it" : "",
      " — also answerable on the Decisions page") : null,
    configSlot,
    form.node));
}
