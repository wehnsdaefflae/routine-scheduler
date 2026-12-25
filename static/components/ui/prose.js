// Console prose: md.js's renderers with every item id the index knows linked to its item. A surface
// adopts the links by importing `md`/`mdInline` from HERE — same names, same signatures — and one
// that must stay unlinked imports md.js, which is a pure renderer and knows nothing of items.

import { linkifyKnownRefs } from "/static/components/ui/ref-links.js";
import { md as mdOnly, mdInline as mdInlineOnly } from "/static/lib/md.js";

/** A block of prose — a finish summary, a model's reply — with its item ids linked. */
export function md(text, cls = "md") {
  return linkifyKnownRefs(mdOnly(text, cls));
}

/** One line of prose — a run's narration, a question — with its item ids linked. */
export function mdInline(text) {
  return linkifyKnownRefs(mdInlineOnly(text));
}
