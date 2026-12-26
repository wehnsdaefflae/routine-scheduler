// The parts of a message the run transcript and the conversation chat both draw: its reference to an
// earlier message, the button that makes one, and the sentence about a flagged reply.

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

/** The quoted line of a message that refers to `ref`, null for one that refers to nothing. */
export const refQuote = (ref) => (ref
  ? el("div", { class: "reply-ref", title: ref }, "↩ ", ref) : null);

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
