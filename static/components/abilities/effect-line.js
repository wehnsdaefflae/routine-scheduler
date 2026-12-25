// What a toggle MEANS, beside every ability and rule checkbox: what the routine does with it on, what
// it does with it off, and when to hold it. The side the control stands on is emphasised, so the row
// reads as "this is what you have, and this is what you would have instead".

import { el } from "/static/lib/util.js";

const side = (cls, label, text, attrs = {}) => el("div", { class: `effect-side${cls}`, ...attrs },
  el("span", { class: "effect-tag" }, label), el("span", { class: "effect-text" }, text));

/** The lines of a library doc row (`{slug, summary, effect: {with, without, when}}`), with the control
 *  standing `on` or off. A doc without an `effect:` shows its title, marked as the gap it is. */
export function effectLine(doc, on) {
  const { with: held, without, when } = doc.effect || {};
  const active = (is) => (is ? " active" : "");
  const lines = held || without ? [
    held ? side(active(on), "on", held, { "data-effect-side": "with" }) : null,
    without ? side(active(!on), "off", without, { "data-effect-side": "without" }) : null,
    // `advice`, because `.when` is the console's timestamp class and forbids wrapping
    when ? side(" advice", "when", when) : null,
  ] : [el("span", { class: "effect-text missing" },
         `${doc.summary || "(no description)"} — this doc has no effect: block yet`)];
  return el("div", { class: "effect-line", "data-effect": doc.slug }, lines);
}
