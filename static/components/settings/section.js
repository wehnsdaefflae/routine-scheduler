// A titled settings section: an <h2> and its panel, built one way for the routine page, the
// new-conversation composer and Settings, so a setting reads the same wherever it appears.

import { el } from "/static/lib/util.js";

//: A description longer than this folds on a narrow screen; below it, folding saves nothing.
const LEAD_MAX = 160;

/** The section as a list of nodes, to spread into a parent. `title` is a string, or `{title, id}`
 *  to stamp the heading `sec-<id>`: the address every jump to the section aims at, which outlives a
 *  rewording. `description` is a string or its parts (nodes among them). Without a `body` it is the
 *  heading and a standalone description, for a caller that appends its own panels. */
export function settingsSection(title, description, ...body) {
  const { title: words, id } = title && typeof title === "object" ? title : { title };
  const heading = el("h2", { id: id ? `sec-${id}` : null }, words);
  if (!body.length) {
    return description ? [heading, el("p", { class: "set-desc muted small" }, description)] : [heading];
  }
  return [heading, el("div", { class: "panel" }, sectionAbout(description), ...body.filter(Boolean))];
}

/** The section's explanation. Below 861px a long one is its first sentence with the rest a tap away:
 *  beside the controls it is a paragraph, but stacked above them it is a screen of prose. */
function sectionAbout(description) {
  if (!description) return null;
  const parts = [description].flat().filter(Boolean);
  const chars = parts.reduce((n, part) => n + (typeof part === "string" ? part.length : 0), 0);
  const [lead, ...rest] = parts;
  if (window.matchMedia("(min-width: 861px)").matches || chars <= LEAD_MAX
      || typeof lead !== "string") {
    return el("p", { class: "set-desc muted small" }, ...parts);
  }
  const stop = lead.search(/[.?!](\s|$)/);
  const space = lead.lastIndexOf(" ", LEAD_MAX);
  const cut = stop > 0 && stop < LEAD_MAX ? stop + 1 : (space > 0 ? space : LEAD_MAX);
  return el("details", { class: "set-about" },
    el("summary", { class: "set-desc muted small" },
      lead.slice(0, cut).trim(), el("span", { class: "faint" }, " more…")),
    el("p", { class: "set-desc muted small" }, lead.slice(cut).trim(), ...rest));
}
