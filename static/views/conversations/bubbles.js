// The chat's message BUBBLES: the person's message, its optimistic echo, and the assistant's reply.
// Which event becomes which bubble is chat.js's.

import { attachmentRow } from "/static/components/files/attachments.js";
import { mountInlineImages } from "/static/components/files/inline-images.js";
import { mountLiveBlocks } from "/static/components/files/live-frame.js";
import { referButton, refQuote, splitRef } from "/static/components/transcript/message-parts.js";
import { copyGlyph } from "/static/components/ui/copy-button.js";
import { md } from "/static/components/ui/prose.js";
import { fmtTime, fmtTokens } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { branchFromHere, flagBtn, rewindBtn } from "/static/views/conversations/reply-controls.js";

//: a reply whose first line carries this marker says the subject changed; the rest names the topic
const NEW_TOPIC = /^\s*\[new-topic\]\s*(.*)$/;
//: the block the server appends to a message that came with files
const ATTACH_BLOCK = /\n?\n?\[attached files[^\]]*\]\n((?:- .*\n?)+)/;

/** What the person TYPED: a message without the reference line and the attachment block it is dressed
 *  with. The one shape in which a sent message and its transcript event are compared. */
export function typedBody(text) {
  return splitRef(text || "").body.replace(ATTACH_BLOCK, "").trim();
}

/** Give every fenced code block its own copy button — outside the <code>, so a copy never holds the
 *  glyph. */
function withFenceButtons(bodyNode) {
  for (const pre of bodyNode.querySelectorAll("pre")) {
    const code = pre.querySelector("code");
    pre.append(copyGlyph(() => (code || pre).textContent, "copy-fence", "copy code block"));
  }
  return bodyNode;
}

/** The files of a message by name only, for a message whose event names no attachments. */
function nameChips(block) {
  return el("div", { class: "msg-attach" }, block.trim().split("\n").map((line) => {
    const path = line.replace(/^- /, "").trim();
    return el("span", { class: "attach-chip", title: path }, "📎 ", path.split("/").pop());
  }));
}

/** The person's message. `attachments` and `fileUrl` render its files for real (`blobs` collects the
 *  object URLs the caller must revoke); without them the names stand in. */
export function userBubble(text, { onRefer, attachments, fileUrl, blobs } = {}) {
  const { ref, body: rest } = splitRef(text);
  const block = ATTACH_BLOCK.exec(rest);
  const body = block ? rest.replace(ATTACH_BLOCK, "").trimEnd() : rest;
  return el("div", { class: "msg user" },
    refQuote(ref),
    withFenceButtons(mountInlineImages(el("div", { class: "msg-body" }, md(body)),
                                       fileUrl, blobs)),
    attachmentRow(attachments, fileUrl, blobs) || (block ? nameChips(block[1]) : null),
    referButton(onRefer, "my earlier message", typedBody(text)),
    copyGlyph(() => body));
}

/** The bubble of a message no transcript event carries yet. With `controls` ({ onRevise(text),
 *  onWithdraw(), onCancel() }) the still-queued message can be rewritten or taken back. */
export function userEcho(text, controls) {
  const node = userBubble(text);
  node.classList.add("pending");
  const hint = el("div", { class: "pending-hint" }, "✓ sent");
  node.append(hint);
  if (!controls) return node;
  const separator = () => el("span", { class: "pending-sep" }, " · ");
  const button = (label, onclick, title) =>
    el("button", { class: "pending-act", onclick, ...(title ? { title } : {}) }, label);
  const edit = () => {
    const box = el("textarea", { class: "pending-edit" });
    box.value = text;
    node.replaceChildren(box, el("div", { class: "pending-hint" },
      button("save", () => controls.onRevise(box.value)), button("cancel", () => controls.onCancel())));
    box.focus();
  };
  hint.append(separator(),
    button("revise", edit, "rewrite this message — it keeps its place in the queue"), separator(),
    button("withdraw", () => controls.onWithdraw(), "withdraw it — the model never sees it"));
  return node;
}

/** The new topic a reply's first line announces (null for none), and the reply without that line. */
function splitTopic(summary) {
  const [first, ...rest] = summary.split("\n");
  const m = NEW_TOPIC.exec(first);
  return m ? { topic: m[1].trim() || "new conversation", text: rest.join("\n").trim() }
           : { topic: null, text: summary };
}

/** The assistant's reply — a `finish` event. `onFork()` starts a new conversation from an announced
 *  topic; `onRefer`, `onBranch`, `onRewind` and `onFlag` are the reply's own controls. `fileUrl`
 *  and `blobs` show the pictures the reply's own markdown names, instead of their filenames. */
export function replyBubble(ev, { onFork, onRefer, onBranch, onRewind, onFlag,
                                  fileUrl, blobs }) {
  const p = ev.payload || {};
  const { topic, text } = splitTopic(p.summary || "");
  return el("div", { class: "msg assistant" },
    refQuote(p.reply_to),
    topic ? el("div", { class: "topic-shift" },
      el("span", {}, "⤴ this looks like a new topic"),
      onFork ? el("button", { class: "btn small", onclick: () => onFork() }, `fork: ${topic}`) : null) : null,
    // live fences become frames BEFORE the copy buttons go on: what is left a <pre> is code, and
    // the pictures the reply NAMED are mounted with them: a visual answer is shown, not listed
    withFenceButtons(mountInlineImages(
      mountLiveBlocks(el("div", { class: "msg-body" }, md(text || "(no reply text)"))),
      fileUrl, blobs)),
    el("div", { class: "msg-meta" },
      p.status && p.status !== "ok" ? el("span", { class: `chip ${p.status}` }, p.status) : null,
      el("span", {}, `${ev.turns ?? "?"} turns`),
      ev.usage_total ? el("span", {}, fmtTokens(ev.usage_total)) : null,
      ev.ts ? el("span", { title: ev.ts }, fmtTime(ev.ts)) : null,
      branchFromHere(ev.turns, onBranch)),
    referButton(onRefer, `your reply${ev.ts ? ` at ${fmtTime(ev.ts)}` : ""}`, text.split("\n")[0]),
    copyGlyph(() => text),
    rewindBtn(ev.turns, onRewind),
    flagBtn(ev, onFlag));
}
