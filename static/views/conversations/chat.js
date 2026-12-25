// The chat-first transcript of a conversation: messages and replies are the conversation, the tool
// work between them folds away (work-fold.js), and questions, hand-backs and command results stand
// where they happened.

import { answerForm } from "/static/components/decisions/answer-form.js";
import { isDeliverable } from "/static/components/files/artifacts.js";
import { revokeBlobs } from "/static/components/files/attachments.js";
import { isLiveArtifact, liveArtifactCard } from "/static/components/files/live-frame.js";
import { operatorFlagText, referButton } from "/static/components/transcript/transcript.js";
import { md } from "/static/components/ui/prose.js";
import { el } from "/static/lib/util.js";
import { replyBubble, typedBody, userBubble } from "/static/views/conversations/bubbles.js";
import { commandResult } from "/static/views/conversations/command-result.js";
import { handbackCard, isHandback } from "/static/views/conversations/handback-card.js";
import { workFolds } from "/static/views/conversations/work-fold.js";

/** Mount a chat into `container`; feed it transcript events with `add(ev)`.
 *
 * Every option may be absent, and its control is then not offered:
 *   slug, isLive(), loadSub(n, offset), fileUrl(rel)  what the shared transcript and files need
 *   answer(qid, text, decision)   answer a question where it was asked
 *   onArtifact(path)              a write landed in a deliverable directory
 *   openArtifact(path)            open one landed file in the artifacts panel
 *   onFork(lastUserText)          start a NEW conversation from a topic shift
 *   onBranch(turn), onRewind(turn), onFlag({ turn, ts })   a reply's own controls
 *   onRefer({ label, snippet })   "refer to" on a message or a single step
 */
export function createChat(container, opts = {}) {
  const root = el("div", { class: "chat" });
  container.append(root);
  const blobs = [];        // the object URLs of every thumbnail, the folds' included: destroy() frees them
  let lastUser = "";       // the newest message, which a fork starts from
  const folds = workFolds(root, { answer: opts.answer, loadSub: opts.loadSub, isLive: opts.isLive,
    onRefer: opts.onRefer, fileUrl: opts.fileUrl, blobs, slug: opts.slug });

  /** Something that stands at chat level: it ends the group of work before it. */
  function show(node, status) {
    folds.close(status);
    root.append(node);
  }

  const inlineForms = new Map();   // qid -> its answerForm, until the answer settles it
  function settleQuestion(qid, note) {
    inlineForms.get(qid)?.setSettled(note);
    inlineForms.delete(qid);
  }

  function questionInline(ev) {
    const p = ev.payload;
    const head = el("div", { class: "msg-body" },
      el("div", { class: "evlabel" }, "❓"), md(p.question || ""),
      p.default ? el("div", { class: "faint small" }, `↪ without an answer: ${p.default}`) : null);
    if (!opts.answer || !p.qid) return head;
    const common = {
      defaultLine: false,          // the head already shows the default
      submitText: (text, _intermediate, decision) => opts.answer(p.qid, text, decision),
      onSuccess: (text) => settleQuestion(p.qid, `✅ answered: ${text}`),
    };
    if (p.mode !== "deferred") {
      // The panel above the composer owns a blocking question's ONE full form. The bubble adds only
      // the one-click buttons, where the reader is; a free-text question has none.
      if (!(p.options?.length || (Array.isArray(p.request) && p.request.length))) return head;
      const strip = answerForm(p, { ...common, quick: true });
      inlineForms.set(p.qid, strip);
      return el("div", {}, head, strip.node);
    }
    const form = answerForm(p, { ...common, placeholder: "answer… (Ctrl+Enter sends)" });
    inlineForms.set(p.qid, form);
    return el("div", {}, head, form.node);
  }

  function injection(p) {
    // a child's result, not the person speaking
    if (isHandback(p.via)) return handbackCard(p, { openArtifact: opts.openArtifact });
    if (p.source === "engine") return el("div", { class: "ev system" }, `— ${p.text} —`);
    if (p.command) {
      return el("div", { class: "msg user cmd" }, el("div", { class: "msg-body" }, p.text || ""));
    }
    lastUser = typedBody(p.text);
    return userBubble(p.text || "", { onRefer: opts.onRefer, attachments: p.attachments,
                                      fileUrl: opts.fileUrl, blobs });
  }

  function observation(ev, p) {
    const landed = (p.kind === "write_file" || p.kind === "edit_file") && !p.error
      && isDeliverable(p.path) && opts.onArtifact;
    if (landed) opts.onArtifact(p.path);
    // a live artifact is shown where it landed too: the reader asked for a diagram, not a filename
    if (landed && isLiveArtifact(p.path)) show(liveArtifactCard(p.path, opts.fileUrl));
    else if (p.user_command) show(commandResult(p));    // asked for by the person: never folded
    else folds.addIfOpen(ev);
  }

  //: by event type; a type not named here is trace detail and goes into the fold
  const handlers = {
    header() {},
    user_injection: (_ev, p) => show(injection(p)),
    finish: (ev, p) => show(replyBubble(ev, { ...opts,
      onFork: opts.onFork && (() => opts.onFork(lastUser)) }), p.status),
    assistant_action(ev, p) { if (p.kind !== "finish") folds.step(ev); },   // the finish EVENT is the reply
    observation,
    question: (ev, p) => show(el("div", { class: "msg question-msg" }, questionInline(ev),
      referButton(opts.onRefer, "your question", p.question))),
    refusal(ev, p) {
      // the person's own flag is a fact of the conversation; an automatic refusal is one reply's detail
      if (p.where === "operator") {
        show(el("div", { class: "ev refusal operator-flag" }, operatorFlagText(p)));
      } else folds.add(ev);
    },
    answer(_ev, p) {
      // wherever it was given, an answer settles the inline form; a dialog reply keeps it open
      if (!p.intermediate) settleQuestion(p.qid, "");
      root.append(el("div", { class: "ev answer" }, p.intermediate
        ? `💬 you (dialog): ${p.text}` : `✅ you answered: ${p.text}`));
    },
  };

  return {
    add(ev) {
      if (Object.hasOwn(handlers, ev.type)) handlers[ev.type](ev, ev.payload || {});
      else folds.add(ev);
    },
    /** The reply is over: nothing more joins the open group of work. */
    finishOpenFold() { folds.close(); },
    /** The view's teardown. */
    destroy() { revokeBlobs(blobs); },
  };
}
