// The ONE answer form: every surface where the operator answers a question builds it here, so the
// answer has one shape and one route. The form owns the field, the option and access-decision
// buttons, the send, the draft and the one-answer-in-flight lock; the host owns everything around
// it. The controls are declared as an A2UI surface (answer-surface.js) and drawn by its renderer.
//
// The typed field stays this module's own element, lent to the surface: the renderer replaces
// what it drew on every repaint, and hosts hold that element for focus order, draft key and caret.

import { filePicker } from "/static/components/files/file-picker.js";
import { api, apiUpload } from "/static/data/api.js";
import { answerSurface, EVENTS } from "/static/components/decisions/answer-surface.js";
import { surfaceHost } from "/static/components/decisions/surface-host.js";
import { dropSlot, hostSlot } from "/static/a2ui/widgets-answer.js";
import { forgetField } from "/static/lib/formpersist.js";
import { markAnswered } from "/static/data/questions-store.js";
import { el, toast, toastError } from "/static/lib/util.js";

//: The entity classes whose single use the engine recognises, so a one-time grant can be spent. A
//: connection or a machine is a binding, not a use.
const ONCE_CLASSES = ["action:", "util:", "runs:", "secret:", "fs-read:", "fs-write:"];

//: The answers to an access request: [decision value, button label, what it does].
const ACCESS_DECISIONS = [
  ["allow_now", "allow now", "grant it for the asking run only — nothing persists"],
  ["allow_once", "allow once",
   "grant exactly ONE matching action — the engine revokes it the moment it is used"],
  ["allow_forever", "allow forever", "record the grant in the routine's config"],
  ["deny_now", "deny now", "decline for this run — the routine works without it"],
  ["deny_forever", "never", "decline forever — the routine stops asking for this"],
];

/** The decisions `request` (entity ids) may be given. Recreating a deleted util is never granted
 *  forever: a fresh deletion must outrank an old grant. */
function accessDecisions(request) {
  const once = request.length > 0
    && request.every((id) => ONCE_CLASSES.some((prefix) => id.startsWith(prefix)));
  const recreates = request.every((id) => id.startsWith("recreate:"));
  return ACCESS_DECISIONS.filter(([key]) => (key !== "allow_forever" || !recreates)
    && (key !== "allow_once" || once));
}

/** The answer route's own POST, as the `submitText` of every host that adds nothing to it. */
const postAnswer = (qid) => (text, intermediate, decision, attachments = []) =>
  api(`/api/questions/${qid}/answer`, { method: "POST",
    body: decision ? { decision }
      : { text, intermediate, ...(attachments.length ? { attachments } : {}) } });

/** Store the files this answer carries and return their rels — the two-step the answer route takes
 *  (`web/questions/attaching.py`): the bytes go up first, the answer then names them. A failure
 *  throws, so the answer is never filed promising files that are not there. */
async function uploadAnswerFiles(qid, files) {
  if (!files.length) return [];
  const form = new FormData();
  for (const f of files) form.append("files", f);
  const out = await apiUpload(`/api/questions/${qid}/attachments`, form);
  return out.attachments || [];
}

/** Build the form for `q`. Returns `{ node, input, submit, setSettled }`: `input` for a host that
 *  manages focus, `submit(intermediate)` for one with its own send button, `setSettled(note)` to
 *  close the form when the answer arrived another way. */
export function answerForm(q, {
  control = "textarea",        // "textarea" (Ctrl+Enter sends) | "input" (Enter sends)
  placeholder = "your answer… (Ctrl+Enter sends)",
  numbered = false,            // option buttons labeled "1 · a" + digit keys 1-9 prefill
  defaultLine = true,          // "↪ without an answer: …" under the options (if q.default)
  askBack = false,             // the intermediate-reply button (submit(true))
  quick = false,               // buttons only, for a question whose full form is pinned elsewhere
  attach = false,              // offer the file picker: the answer may carry a photograph of the
  //                              thing being asked about, delivered like a message's attachments
  onArrow = null,              // (±1) => — ArrowUp/Down focus moves (Decisions page)
  submitText = postAnswer(q.qid),  // async (text, intermediate, decision, attachments):
  //                              `decision` is an access request's button, and `text` is null
  //                              then; `attachments` are the rels of the files already uploaded
  //                              for this answer (always [] where the host offers no picker)
  toastText = null,            // (intermediate) => string | null — success toast
  onSuccess = null,            // (text, intermediate) => — host's post-send behavior
  extraControls = null,        // node(s) beside the send button (lifecycle etc.)
} = {}) {
  const options = q.options || [];
  const request = Array.isArray(q.request) ? q.request : [];
  const decisions = accessDecisions(request);
  // Always a textarea: an answer is prose. `control` only says what Enter does. Its flex sits on
  // the class, because an inline one would beat the phone layout's full-width rule.
  const input = el("textarea", { rows: "1", placeholder,
    "data-persist": `answer-${q.qid}`, class: "answer-input" });
  // The composer's own picker, so attaching to an answer is the gesture attaching to a message is
  // — a dialog, removable chips, and paste-to-attach into the answer box.
  const files = attach ? filePicker() : null;
  if (files) files.wirePaste(input);
  const hostControls = [files?.picker, extraControls].flat().filter(Boolean);
  const extras = hostControls.length ? el("div", { class: "row", style: "gap:8px" },
                                          ...hostControls) : null;
  const fieldSlot = hostSlot(input);
  const extrasSlot = extras ? hostSlot(extras) : null;
  const node = el("div", { "data-answer-form": String(q.qid ?? "") });

  // ONE answer in flight, whichever control started it. A sent answer leaves the form locked for
  // the host to settle; a failed one unlocks it.
  let sending = false;
  const lock = (on) => { sending = on; surface.set("/sending", on); };

  /** Post one answer and settle. A 404 is a benign end: the question was resolved elsewhere, so
   *  the card settles instead of offering a retry that can only fail again. */
  const send = async (post, said, intermediate) => {
    if (sending) return;
    lock(true);
    try {
      await post();
      const note = toastText?.(intermediate);
      if (note) toast(note);
    } catch (err) {
      if (err.status !== 404) { toastError(err); lock(false); return; }
      toast("already answered elsewhere");
    }
    forgetField(input);        // the draft of a sent answer must never refill this field
    // recorded in the store, so a read begun before the POST cannot repaint the question as open;
    // an intermediate reply is not, because that question stays open
    if (!intermediate) markAnswered(q.qid, said);
    onSuccess?.(said, intermediate);
  };
  const decide = (decision) => send(() => submitText(null, false, decision),
    decisions.find(([key]) => key === decision)?.[1] || decision, false);
  const submit = async (intermediate = false) => {
    const text = input.value.trim();
    const picked = files?.files() || [];
    // A PHOTOGRAPH IS AN ANSWER: a question about a thing is answered by showing the thing, so
    // files with no words still send. The bytes go up first; a failed upload leaves the form as
    // it was, with the files still attached, instead of filing an answer that promises them.
    if (!text && !picked.length) return;
    await send(async () => {
      const rels = await uploadAnswerFiles(q.qid, picked);
      await submitText(text, intermediate, null, rels);
      files?.clearFiles();
    }, text || `${picked.length} file${picked.length === 1 ? "" : "s"}`, intermediate);
  };

  const surface = surfaceHost(node, {
    kind: "answer", qid: q.qid, what: "this question",
    handlers: {
      // clicking an option SENDS it; the digit keys only prefill, so that text can be edited
      [EVENTS.option]: ({ option }) => { input.value = String(option ?? ""); submit(false); },
      [EVENTS.submit]: () => submit(false),
      [EVENTS.askBack]: () => submit(true),
      [EVENTS.grant]: ({ decision }) => decide(String(decision ?? "")),
    },
  });
  surface.show((surfaceId) => answerSurface(q, { surfaceId, fieldSlot, extrasSlot, options,
                                                 request, decisions, numbered, defaultLine,
                                                 askBack: askBack && !quick, quick }));

  input.onkeydown = (e) => {
    if (e.key === "Enter" && (control === "input" || e.ctrlKey || e.metaKey)) {
      e.preventDefault(); submit(false);
    } else if (onArrow && e.key === "ArrowDown") { e.preventDefault(); onArrow(1); }
    else if (onArrow && e.key === "ArrowUp") { e.preventDefault(); onArrow(-1); }
    else if (numbered && /^[1-9]$/.test(e.key) && !input.value && options[+e.key - 1]) {
      e.preventDefault(); input.value = options[+e.key - 1];
    }
  };

  const setSettled = (note) => {
    surface.close();
    dropSlot(fieldSlot);
    if (extrasSlot) dropSlot(extrasSlot);
    node.replaceChildren(el("span", { class: "faint small" }, note));
  };
  return { node, input, submit, setSettled };
}
