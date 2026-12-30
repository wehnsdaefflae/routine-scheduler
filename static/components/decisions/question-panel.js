// The pinned panel of the question a run is blocked on, on the run page and in a conversation.

import { answerForm } from "/static/components/decisions/answer-form.js";
import { canApply, proposalSlot } from "/static/components/decisions/config-proposal.js";
import { questionFileUrl } from "/static/components/decisions/question-files.js";
import { revokeBlobs } from "/static/components/files/attachments.js";
import { mountInlineImages } from "/static/components/files/inline-images.js";
import { md } from "/static/lib/md.js";
import { el, when } from "/static/lib/util.js";

//: What a pinned question is, when it is not a plain one.
const PANEL_TAGS = {
  "util-approval": "[util approval]",
  "request": "[access request]",
  "command-approval": "[root command]",
};

const painted = new WeakMap();   // box -> the question its panel was made from

//: The object URLs of the pictures the standing panel shows. One question is pinned at a time, and
//: the panel is rebuilt only when that question CHANGES, so freeing them there bounds the set.
const panelBlobs = [];

/** The panel for `q`: prompt, expiry, the config proposal when it carries one, and the answer form.
 *  Renders into `box`, replacing what is there; no question clears it. The one that already stands
 *  there stays: a run states its question again in every state event, and painting it anew would
 *  show a change applied here as still to be approved. */
export function questionPanel(box, q, { onAnswered } = {}) {
  const asked = q ? JSON.stringify(q) : "";
  if (asked && box.firstChild && painted.get(box) === asked) return;
  painted.set(box, asked);
  revokeBlobs(panelBlobs);     // the panel being replaced held them
  box.replaceChildren();
  if (!q) return;
  const form = answerForm(q, {
    askBack: true,
    toastText: (i) => (i ? "sent — the model will reply and re-ask" : "answer sent"),
    onSuccess: () => { box.replaceChildren(); onAnswered?.(); },
  });
  const proposal = proposalSlot(q, {
    clearWarn: () => proposal.closest(".panel")?.classList.remove("warn"),
  });
  box.append(el("div", { class: "panel warn mt" },
    el("div", { class: "evlabel" },
      "❓ ", PANEL_TAGS[q.type] ? el("strong", {}, PANEL_TAGS[q.type]) : null),
    // a pinned question may ask about a picture: it is shown here, not named
    mountInlineImages(md(q.question || "", "md prose"), questionFileUrl(q), panelBlobs),
    q.expires ? el("div", { class: "faint small" },
      "the run continues without you ", when(q.expires, { mode: "rel" }),
      proposal ? ` — the proposed change stays unapplied${canApply(q) ? " unless you take it" : ""}`
        : "",
      " — also answerable on the Decisions page") : null,
    proposal,
    form.node));
}
