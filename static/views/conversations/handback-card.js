// A HAND-BACK as what it is: a child's result landing in this conversation, not the person speaking. A
// branch and a detached task both deliver an inbox message whose `via` names the channel; the two
// differ in wording and in where the link goes, not in shape.

import { el } from "/static/lib/util.js";
import { md } from "/static/lib/md.js";

//: via → how the card introduces itself. A via with no entry here is not a hand-back.
const CHANNELS = {
  branch: {
    noun: "branch",
    href: (slug) => `#/conversations/${slug}`,
    hint: "a branch handed its result back — its conversation stays its own, nothing was merged",
  },
  background: {
    noun: "background task",
    href: () => "",
    hint: "a detached background task finished and handed its result back",
  },
};

/** Whether a message that came `via` this channel is a hand-back. */
export const isHandback = (via) => Object.hasOwn(CHANNELS, String(via || ""));

/** The child's own summary: the message without its headline and its "Collected into your artifacts/"
 *  paragraph, both of which the card says itself. The paragraphs are those rsched/runs/handback.py
 *  builds the message from. */
function summaryOf(text) {
  const parts = String(text || "").split("\n\n").map((p) => p.trim()).filter(Boolean);
  return parts.slice(1).filter((p) => !p.startsWith("Collected into your artifacts/:")).join("\n\n");
}

/** The card for ONE hand-back (`isHandback(p.via)`). `p` is the `user_injection` payload, whose
 *  `handback` record names the child and the files it landed ({ name, slug, paths }).
 *  `openArtifact(path)` opens one in the artifacts panel, which holds the auth header an anchor lacks. */
export function handbackCard(p, { openArtifact } = {}) {
  const channel = CHANNELS[p.via];
  const rec = p.handback || {};
  const name = String(rec.name || rec.slug || "");
  const href = channel.href(String(rec.slug || ""));
  const label = name
    ? el("span", {}, `${channel.noun} “`,
        href ? el("a", { href }, name) : el("span", {}, name), "” handed back")
    : el("span", {}, `a ${channel.noun} handed back`);
  const paths = (rec.paths || []).map(String);
  const files = paths.length
    ? el("div", { class: "msg-attach" }, ...paths.map((path) => el("button", {
        type: "button", class: "attach-chip", title: path,
        onclick: () => openArtifact?.(path),
      }, "📎 ", path.split("/").pop())))
    : null;
  const summary = summaryOf(p.text);
  return el("div", { class: "ev subrun handback-card" },
    el("div", { class: "evlabel" }, "↩ ", label),
    summary ? el("div", { class: "msg-body" }, md(summary)) : null,
    files,
    el("div", { class: "faint small" }, channel.hint));
}
