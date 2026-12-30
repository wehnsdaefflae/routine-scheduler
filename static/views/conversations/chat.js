// The chat-first transcript of a conversation: messages and replies are the conversation, the tool
// work between them folds away (work-fold.js), and questions, hand-backs and command results stand
// where they happened.

import { inlineQuestions } from "/static/components/decisions/inline-questions.js";
import { isDeliverable } from "/static/components/files/artifacts.js";
import { revokeBlobs } from "/static/components/files/attachments.js";
import { mountInlineImages } from "/static/components/files/inline-images.js";
import { isLiveArtifact, liveArtifactCard } from "/static/components/files/live-frame.js";
import { operatorFlagText, referButton } from "/static/components/transcript/message-parts.js";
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
  // every qid this chat has already drawn a bubble for: a conversation is resumed in place and the
  // thread shows the NEWEST run, so a question still open from an EARLIER one has a record and a
  // Decisions card but no event here — and the person is sitting in front of this thread
  const shownQuestions = new Set();
  const fromStore = new Map();   // qid -> the bubble drawn from the store, until its event arrives
  const folds = workFolds(root, { answer: opts.answer, loadSub: opts.loadSub, isLive: opts.isLive,
    onRefer: opts.onRefer, fileUrl: opts.fileUrl, blobs, slug: opts.slug });

  /** Something that stands at chat level: it ends the group of work before it. */
  function show(node, status) {
    folds.close(status);
    root.append(node);
  }

  const { questionControls, closeQuestion, stop: stopQuestions } = inlineQuestions(opts.answer,
    { slug: opts.slug, placeholder: "answer… (Ctrl+Enter sends)" });

  function questionInline(p) {
    // a question about a picture SHOWS it: the run named the file in its own words, and the person
    // is being asked to decide about the thing, not about its filename
    const head = mountInlineImages(el("div", { class: "msg-body" },
      el("div", { class: "evlabel" }, "❓"), md(p.question || ""),
      p.default ? el("div", { class: "faint small" }, `↪ without an answer: ${p.default}`) : null),
      opts.fileUrl, blobs);
    const controls = questionControls(p);
    return controls ? el("div", {}, head, controls) : head;
  }

  /** One question's row, the same whether its event replayed or the store listed it. */
  function questionBubble(p) {
    return el("div", { class: "msg question-msg" }, questionInline(p),
      referButton(opts.onRefer, "your question", p.question));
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
    else if (p.hook_action) folds.add(ev);    // a rule's action answers no step, so none need be open
    else folds.addIfOpen(ev);
  }

  //: by event type; a type not named here is trace detail and goes into the fold
  const handlers = {
    header() {},
    user_injection: (_ev, p) => show(injection(p)),
    finish: (ev, p) => show(replyBubble(ev, { ...opts, blobs,
      onFork: opts.onFork && (() => opts.onFork(lastUser)) }), p.status),
    assistant_action(ev, p) { if (p.kind !== "finish") folds.step(ev); },   // the finish EVENT is the reply
    observation,
    question(_ev, p) {
      if (p.qid) {
        shownQuestions.add(p.qid);
        // the store's read can land before the transcript replays, so this question may already
        // stand as a store-drawn bubble: its own event places it where it was asked
        fromStore.get(p.qid)?.remove();
        fromStore.delete(p.qid);
      }
      show(questionBubble(p));
    },
    refusal(ev, p) {
      // the person's own flag is a fact of the conversation; an automatic refusal is one reply's detail
      if (p.where === "operator") {
        show(el("div", { class: "ev refusal operator-flag" }, operatorFlagText(p)));
      } else folds.add(ev);
    },
    answer(_ev, p) {
      // wherever it was given, an answer settles the inline form; a dialog reply keeps it open
      if (!p.intermediate) closeQuestion(p.qid);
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
    /** Draw a bubble for every still-open question of this conversation that no event here asked —
     *  one left by an earlier run. Same bubble and same answer path as a question of this run; a
     *  qid already drawn is skipped, so repeated reads add nothing. */
    showOpenQuestions(items) {
      for (const q of items || []) {
        if (!q.qid || q.answered || shownQuestions.has(q.qid) || fromStore.has(q.qid)) continue;
        const node = questionBubble({ ...q, mode: q.mode || "deferred" });
        fromStore.set(q.qid, node);
        show(node);
      }
    },
    /** The view's teardown. */
    destroy() { stopQuestions(); revokeBlobs(blobs); },
  };
}
