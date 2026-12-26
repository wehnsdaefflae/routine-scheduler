// The question rows of a run's transcript: the question as it was asked, over its controls
// (components/decisions/inline-questions.js).

import { inlineQuestions } from "/static/components/decisions/inline-questions.js";
import { md } from "/static/components/ui/prose.js";
import { el } from "/static/lib/util.js";

function questionHead(p) {
  const label = p.type === "util-approval" ? `${p.mode} · util approval` : p.mode;
  return el("div", {}, el("div", { class: "evlabel" }, `❓ [${label}]`),
    md(p.question || "", "md prose"),
    p.options?.length
      ? el("div", { class: "faint small" }, `options: ${p.options.join(" | ")}`) : null,
    p.default
      ? el("div", { class: "faint small" }, `without an answer: ${p.default}`) : null);
}

/** The question rows of the transcript of `slug`, read-only without `answer(qid, text, decision)`. */
export function createQuestionRows(answer, slug) {
  const { questionControls, closeQuestion, reconcileQuestions, stop } = inlineQuestions(answer, {
    slug,
    placeholder: "answer here — or on the Decisions page… (Ctrl+Enter sends)",
    deferredNote: " (queued for the next run)" });

  function questionNode(ev) {
    const head = questionHead(ev.payload);
    const controls = questionControls(ev.payload);
    return el("div", { class: "ev question" }, controls ? el("div", {}, head) : head, controls);
  }

  return { questionNode, closeQuestion, reconcileQuestions, stop };
}
