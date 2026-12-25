// The two halves of a `view_image` turn: the files it opened, shown with the ACTION because which
// file was opened is part of what was done, and where the model's reading of them is.

import { attachmentRow } from "/static/components/files/attachments.js";
import { el } from "/static/lib/util.js";

/** The files action `a` opened: their paths, and each file openable through `fileUrl` (names alone
 *  where the mount serves no files). An action naming none shows `brief`. */
export function imageLinks(a, fileUrl, blobs, brief = "") {
  const rels = Array.isArray(a.paths) && a.paths.length
    ? a.paths : a.path ? [String(a.path)] : [];
  if (!rels.length) return el("span", { class: "muted" }, brief);
  const names = el("span", { class: "muted" }, rels.join(", ").slice(0, 200));
  const files = attachmentRow(rels, fileUrl, blobs);
  return files ? el("span", { class: "img-links" }, names, files) : names;
}

/** For an image shown DIRECTLY to a multimodal model: a pointer to the next turn, where its reading
 *  is — this observation records none. Null when the row carries its own answer (the vision util's
 *  description), when nothing was shown, or when the turn is unknown. A button addressed by
 *  `data-turn-link` (turn-link.js), because a mount without a run has no href to give. */
export function imageAnswer(o, ev) {
  const direct = (o.files || []).some((f) => f.native && !f.error);
  const turn = Number(ev?.turn);
  if (!direct || o.media_replayed || !Number.isFinite(turn)) return null;
  const next = turn + 1;
  return el("button", { class: "obs-answer-link", "data-turn-link": String(next),
    title: `the model was shown this image directly — jump to turn ${next}, where it says `
      + "what it read off it" },
    `↳ shown directly to the model — its reading is turn ${next}`);
}
