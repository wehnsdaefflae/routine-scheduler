// The pinned panel of the question a run is blocked on, on the run page and in a conversation.

import { answerForm } from "/static/components/decisions/answer-form.js";
import { configProposal } from "/static/components/decisions/config-proposal.js";
import { md } from "/static/lib/md.js";
import { el, when } from "/static/lib/util.js";

//: What a pinned question is, when it is not a plain one.
const PANEL_TAGS = {
  "util-approval": "[util approval]",
  "request": "[access request]",
  "command-approval": "[root command]",
};

const painted = new WeakMap();   // box -> the question its panel was made from

/** The panel for `q`: prompt, expiry, the config proposal when it carries one, and the answer form.
 *  Renders into `box`, replacing what is there; no question clears it. The one that already stands
 *  there stays: a run states its question again in every state event, and painting it anew would
 *  show a change applied here as still to be approved.
 *
 *  The apply control sits ABOVE the form because answering never applies a patch, and answering
 *  resumes the run, which clears this panel. */
export function questionPanel(box, q, { onAnswered } = {}) {
  const asked = q ? JSON.stringify(q) : "";
  if (asked && box.firstChild && painted.get(box) === asked) return;
  painted.set(box, asked);
  box.replaceChildren();
  if (!q) return;
  const form = answerForm(q, {
    askBack: true,
    toastText: (i) => (i ? "sent — the model will reply and re-ask" : "answer sent"),
    onSuccess: () => { box.replaceChildren(); onAnswered?.(); },
  });
  const configSlot = el("div", {});
  const configBar = configProposal(q, {
    host: configSlot,
    clearWarn: () => configSlot.closest(".panel")?.classList.remove("warn"),
  });
  if (configBar) {
    configSlot.append(configBar, el("div", { class: "small faint mt" },
      "answering never applies it — take the change here first; afterwards the proposal "
      + "waits on the Decisions page"));
  }
  box.append(el("div", { class: "panel warn mt" },
    el("div", { class: "evlabel" },
      "❓ ", PANEL_TAGS[q.type] ? el("strong", {}, PANEL_TAGS[q.type]) : null),
    md(q.question || "", "md prose"),
    q.expires ? el("div", { class: "faint small" },
      "the run continues without you ", when(q.expires, { mode: "rel" }),
      configBar ? " — the proposed change stays unapplied unless you take it" : "",
      " — also answerable on the Decisions page") : null,
    configSlot,
    form.node));
}
