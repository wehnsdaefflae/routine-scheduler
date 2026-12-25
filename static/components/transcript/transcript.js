// The transcript of a run: one row per event the engine writes (runs/transcript.py EVENT_TYPES), an
// action and its observation sharing one turn box. An event type this console does not know adds
// nothing and breaks nothing.
//
// Beside it: turn-box.js (a turn), question-rows.js (questions, answerable in place), child-fold.js
// (a child run's conversation), obs-records.js and obs-accounting.js (the words of the neutral rows).

import { closingAsks } from "/static/components/decisions/closing-asks.js";
import { attachmentRow, revokeBlobs } from "/static/components/files/attachments.js";
import { childFold } from "/static/components/transcript/child-fold.js";
import { accountingLine } from "/static/components/transcript/obs-accounting.js";
import { OVERSIGHT_TEXT, actionCancelledText, compactionText, headerText, stagesSkippedText }
  from "/static/components/transcript/obs-records.js";
import { createQuestionRows } from "/static/components/transcript/question-rows.js";
import { observationRows, turnBox } from "/static/components/transcript/turn-box.js";
import { md } from "/static/components/ui/prose.js";
import { fmtTokens } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

// A message that refers to an earlier one LEADS with one quoted line, `> re <label>: <snippet>`, and a
// blank line: plain markdown the model reads too. Composers prepend it, renderers split it off.
const REF_LINE = /^> re ([^\n]+)\n\n?/;
const REF_SNIPPET_CHARS = 160;

/** A message as `{ ref, body }`; `ref` is null when it refers to nothing. */
export function splitRef(text) {
  const m = REF_LINE.exec(text || "");
  return m ? { ref: m[1], body: (text || "").slice(m[0].length) } : { ref: null, body: text || "" };
}

/** The "refer to" button of a message, handing `{ label, snippet }` to the view's composer; null where
 *  the view has none. */
export function referButton(onRefer, label, snippet) {
  if (!onRefer) return null;
  return el("button", { class: "refer-btn", title: "refer to this in your next message",
    onclick: () => onRefer({ label,
      snippet: String(snippet || "").replace(/\s+/g, " ").trim().slice(0, REF_SNIPPET_CHARS) }) }, "↩");
}

/** What the operator's ⚑ on a conversation reply did (engine/models/refusal.py), in the one sentence
 *  the chat and the transcript both show. */
export function operatorFlagText(p) {
  return `⚑ you flagged the reply at turn ${p.turn ?? "?"}${p.model ? ` (${p.model})` : ""} `
    + "as a refusal — it and everything after it were archived and your message was re-sent; "
    + `${p.takeover_model || "the uncensored model"} carries the conversation from here`;
}

/**
 * A transcript in `container`, fed event by event. Every option is optional, and what it enables is
 * absent without it:
 *   answer(qid, text, decision)  answering a question in its row
 *   loadSub(n, offset)           unfolding a child run; `n` may be a nested path ("2/1"), and it
 *                                resolves `{ events, offset }`
 *   isLive()                     the run is live: clocks tick and unfolded children keep reading
 *   cancelAction(turn)           the ✕ that stops a running call
 *   onRefer({ label, snippet })  the "refer to" button on every message
 *   fileUrl(rel)                 thumbnails and links for a message's files, by their route
 *   slug, runId, sub             whose transcript this is: the routine (its reminders are linked, a row
 *                                can be reported to it), the run and the child, for a row's address
 *   blobs                        the array holding the thumbnails' object URLs, when another
 *                                transcript owns it
 *
 * Returns `add(ev)`, `destroy()` (frees the object URLs), `closeQuestion` and `reconcileQuestions`
 * (question-rows.js).
 */
export function createTranscript(container, options = {}) {
  const opts = { ...options, blobs: options.blobs ?? [] };
  const root = el("div", { class: "transcript" });
  container.append(root);
  let openTurn = null;    // the turn box awaiting its observation
  let openClock = null;   // … and its running clock
  let lastPhase = null;
  const referBtn = (label, snippet) => referButton(opts.onRefer, label, snippet);
  const { questionNode, closeQuestion, reconcileQuestions } = createQuestionRows(opts.answer);

  function stopClock(ts, complete) {
    openClock?.stop(ts, complete);
    openClock = null;
  }

  function addTurn(ev) {
    stopClock(ev.ts, false);
    // The stream is chaptered by the phase the run was in: a change draws a labelled divider.
    if (ev.phase && ev.phase !== lastPhase) {
      lastPhase = ev.phase;
      root.append(el("div", { class: "phase-divider" }, el("span", {}, ev.phase)));
    }
    const turn = turnBox(ev, opts, referBtn);
    root.append(turn.node);
    openClock = turn.clock;
    openTurn = ev.payload.kind === "finish" ? null : turn.node;
  }

  function addObservation(ev) {
    const rows = observationRows(ev);
    stopClock(ev.ts);
    if (openTurn) openTurn.append(...rows);
    else root.append(el("div", { class: "turn" }, rows));
    openTurn = null;
  }

  function addFinish(ev) {
    stopClock(ev.ts);
    const p = ev.payload;
    root.append(el("div", { class: `finish-banner ${p.status}` },
      el("strong", {}, `finish: ${p.status}`),
      el("div", { class: "mt", style: "margin-top:6px" }, md(p.summary || "")),
      el("div", { class: "muted", style: "margin-top:6px" },
        `${ev.turns ?? "?"} turns · ${fmtTokens(ev.usage_total)}`),
      referBtn(`your ${p.status} finish summary`, (p.summary || "").split("\n")[0]),
      closingAsks(p.closing_asks)));
  }

  /** A child run's line. Its conversation is a transcript of its own, sharing this one's object URLs
   *  and naming the child in each row's address. */
  function childNode(ev, head, extra) {
    const n = ev.payload.n;
    const { loadSub, isLive, fileUrl, blobs, slug, runId, sub } = opts;
    return childFold({ n, head, extra, loadSub, isLive,
      mountChild: (box) => createTranscript(box, {
        loadSub: (nested, offset) => loadSub(`${n}/${nested}`, offset),
        isLive, fileUrl, blobs, slug, runId, sub: sub ? `${sub}/${n}` : n }) });
  }

  const evlabel = (text) => el("div", { class: "evlabel" }, text);
  const neutral = (attr, text) => el("div", { class: "ev compaction", [attr]: "" }, text);
  const oversight = (attr, text) => el("div", { class: "ev oversight", [attr]: "" }, text);

  // One renderer per event type that is a row of its own. The class is the row's palette: the error
  // one for a mechanism that broke, the injection one for a person reaching in, the neutral one for a
  // state change on the record.
  const SIMPLE = {
    user_injection: (ev) => {
      const p = ev.payload;
      if (p.source === "engine") return el("div", { class: "ev system" }, `— ${p.text} —`);
      const { ref, body } = splitRef(p.text);
      // An oversight rung's directive arrives on the same event as the operator's messages; only the
      // channel says who is speaking.
      const rung = p.via === "oversight";
      return el("div", { class: `ev injection${rung ? " oversight" : ""}`,
                         ...(rung ? { "data-oversight-directive": "" } : {}) },
        ref ? el("div", { class: "reply-ref", title: ref }, "↩ ", ref) : null,
        evlabel(rung ? `↑ oversight directive (${p.source || "a rung above"}): ` : "📨 user: "),
        md(body),
        attachmentRow(p.attachments, opts.fileUrl, opts.blobs));
    },
    question: questionNode,
    answer: (ev) => {
      const p = ev.payload;
      if (!p.intermediate) closeQuestion(p.qid);   // a reply in a dialog leaves the question open
      return el("div", { class: "ev answer" },
        evlabel(p.intermediate ? `💬 reply (${p.source}, dialog): ` : `✅ answer (${p.source}): `),
        md(p.text || ""));
    },
    error: (ev) => {
      const p = ev.payload;
      return el("div", { class: "ev error" },
        el("div", {},
          `error (${p.where}${p.attempt ? `, attempt ${p.attempt}` : ""}`
          + `${p.provider ? `, via ${p.provider}` : ""}): ${p.message}`),
        // what the model actually sent, under the reason it was rejected
        p.raw ? el("details", { class: "raw" },
          el("summary", {}, "attempted reply"), el("pre", {}, p.raw)) : null);
    },
    refusal: (ev) => {
      const p = ev.payload;
      if (p.where === "operator") {
        return el("div", { class: "ev refusal operator-flag" }, operatorFlagText(p));
      }
      return el("div", { class: "ev refusal" },
        el("div", {},
          `⛔ refusal flagged (${p.where}${p.model ? ` · ${p.model}` : ""}): ${p.message || ""}`),
        p.isolated ? el("div", { class: "faint small" },
          `isolated ${p.isolated_kind || "fragment"}: “${p.isolated}”`
          + (p.referred ? ` → fragment referred to the ${p.harness_model || "uncensored"} harness`
                        : " — not referred")) : null,
        p.isolation_error ? el("div", { class: "faint small" },
          `isolation failed: ${p.isolation_error} — nothing referred`) : null,
        p.harness_reply ? el("details", { class: "raw" },
          el("summary", {}, "harness reply (diagnostic — not an answer)"),
          el("pre", {}, p.harness_reply)) : null);
    },
    compaction: (ev) => el("div", { class: "ev compaction" }, compactionText(ev.payload)),
    child_start: (ev) => {
      const p = ev.payload;
      return el("div", { class: "ev subrun" }, childNode(ev,
        `${p.mode === "sequential" ? "→" : "↳"} child ${p.n} "${p.label}" started `
        + `(${p.workflow}, depth ${p.depth})`));
    },
    child_end: (ev) => {
      const p = ev.payload;
      return el("div", { class: "ev subrun" }, childNode(ev,
        `${p.mode === "sequential" ? "→" : "↰"} child ${p.n} "${p.label}" ${p.status} — `
        + `${p.turns} turns, ${fmtTokens(p.usage)}`,
        md(p.summary || "(no summary)", "obs md")));
    },
    stopping_update: (ev) => neutral("data-accounting-event", accountingLine(ev.payload || {})),
    stages_skipped: (ev) => neutral("data-stages-skipped", stagesSkippedText(ev.payload)),
    oversight_dispatch: (ev) => oversight("data-oversight-dispatch",
      OVERSIGHT_TEXT.dispatch(ev.payload)),
    oversight_directive: (ev) => oversight("data-oversight-verdict",
      OVERSIGHT_TEXT.directive(ev.payload)),
    oversight_skipped: (ev) => neutral("data-oversight-skipped", OVERSIGHT_TEXT.skipped(ev.payload)),
    oversight_no_directive: (ev) => neutral("data-oversight-none", OVERSIGHT_TEXT.none(ev.payload)),
    oversight_failed: (ev) => el("div", { class: "ev error", "data-oversight-failed": "" },
      OVERSIGHT_TEXT.failed(ev.payload)),
    action_cancelled: (ev) => el("div", { class: "ev cancelled", "data-action-cancelled": "" },
      actionCancelledText(ev.payload)),
    header: (ev) => el("div", { class: "ev system" }, headerText(ev)),
  };

  // The label and snippet a "refer to" on one of these rows quotes — worded for the MODEL that reads
  // the quote later ("your question").
  const REFER_SIMPLE = {
    user_injection: (ev) => ev.payload.source === "engine" ? null
      : ["the earlier user message", splitRef(ev.payload.text).body],
    question: (ev) => ["your question", ev.payload.question],
    answer: (ev) => ["the user's answer", ev.payload.text],
  };

  function addSimple(ev) {
    const node = SIMPLE[ev.type]?.(ev);
    if (!node) return;
    const refer = REFER_SIMPLE[ev.type]?.(ev);
    const btn = refer && referBtn(...refer);
    if (btn) node.append(btn);
    root.append(node);
  }

  return {
    add(ev) {
      if (ev.type === "assistant_action") addTurn(ev);
      else if (ev.type === "observation") addObservation(ev);
      else if (ev.type === "finish") addFinish(ev);
      else addSimple(ev);
    },
    destroy() { revokeBlobs(opts.blobs); },
    closeQuestion,
    reconcileQuestions,
  };
}
