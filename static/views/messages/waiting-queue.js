// "Waiting for the next run": the whole inbox of the self-audit routine, each message editable and
// withdrawable until a run consumes it — and the feedback this page sends there. A comment on a
// finding and the answer to a decision are STRUCTURED (`kind`, `target`, `choice`): their text is
// composed from those fields, so they are edited through the audit channel, and every other message
// through the routine's own.

import { attachmentRow, revokeBlobs } from "/static/components/files/attachments.js";
import { clampedBody } from "/static/components/ui/clamped-body.js";
import { api } from "/static/data/api.js";
import { act, chip, el, toast, when } from "/static/lib/util.js";

const COMPOSED_DECISION = /^\[AUDIT decision · ([^\]]+)\]/;

/**
 * The queue of one page: `{ section, comment, withdraw, dispose }`. `reload` re-reads the page after
 * every write. `section(messages, routine)` draws what is queued in `routine`'s inbox, or null for an
 * empty one; `dispose` frees the last drawing's attachment thumbnails.
 */
export function waitingQueue({ reload }) {
  const blobs = [];                 // the object URLs of the drawing on screen
  let slug = "";

  const messageUrl = (id) => `/api/routines/${slug}/messages/${encodeURIComponent(id)}`;

  async function rewriteFeedback(id, body, said) {
    await api(`/api/audit/feedback/${encodeURIComponent(id)}`, { method: "PUT", body });
    toast(`${said} — still queued for the next run`);
    await reload();
  }

  async function rewriteMessage(id, text) {
    await api(messageUrl(id), { method: "PUT", body: { text } });
    toast("updated — still queued for the next run");
    await reload();
  }

  /** Withdraw a queued message: no run ever sees it. */
  async function withdraw(id) {
    await api(messageUrl(id), { method: "DELETE" });
    toast("withdrawn — the run won't see it");
    await reload();
  }

  /** Comment on finding `target`, rewriting the comment `queued` where one still waits. */
  async function comment(target, text, queued) {
    const body = { kind: "comment", target, text };
    if (queued) { await rewriteFeedback(queued.id, body, "comment updated"); return; }
    const sent = await api("/api/audit/feedback", { method: "POST", body });
    toast(sent.delivery === "mid-run"
      ? "comment sent → inbox → the RUNNING self-audit picks it up this run"
      : "comment sent → inbox → consumed by the next self-audit run", 4200);
    await reload();
  }

  function row(m) {
    const node = el("div", { class: "pending-item" });
    const drop = el("button", { class: "btn small ghost",
      title: "remove from the inbox — the run never sees it" }, "withdraw");
    drop.onclick = () => act(drop, () => withdraw(m.id));
    const edit = el("button", { class: "btn small ghost",
      onclick: () => openEditor(node, m, drop) }, "edit");
    // it waits on a machine, so it is `queued`, never the chip that summons a person
    const { node: text, toggle: more } = clampedBody(m.text);
    const files = attachmentRow(m.attachments, (rel) =>
      `/api/routines/${slug}/attachment?path=${encodeURIComponent(rel)}`, blobs);
    node.append(...[chip("queued", "idle"), text, files, m.ts ? when(m.ts) : null, more, edit, drop]
      .filter(Boolean));
    return node;
  }

  /** Turn a row into its editor; saving or cancelling redraws the page. */
  function openEditor(node, m, drop) {
    const area = el("textarea", { rows: 2, style: "min-height:auto;flex:1" });
    area.value = m.kind ? m.raw : m.text;
    const save = el("button", { class: "btn small primary" }, "save");
    save.onclick = () => {
      if (!area.value.trim() && !m.choice) return;   // a decision may stand on its choice alone
      act(save, () => (m.kind
        ? rewriteFeedback(m.id,
            { kind: m.kind, target: m.target, choice: m.choice, text: area.value }, "updated")
        : rewriteMessage(m.id, area.value)));
    };
    node.replaceChildren(chip("queued", "idle"), area, save,
      el("button", { class: "btn small ghost", onclick: () => reload() }, "cancel"), drop);
    area.focus();
  }

  function section(messages, routine) {
    slug = routine;
    revokeBlobs(blobs);             // the rows about to be replaced held these
    if (!messages.length) return null;
    return el("div", {},
      el("h2", {}, `Waiting for the next run · ${messages.length}`),
      el("div", { class: "panel" },
        el("div", { class: "set-desc muted small" },
          "the self-audit routine's whole inbox — every queued message stays editable and withdrawable right here until a run consumes it (then it disappears from this list)"),
        messages.map(row)));
  }

  return { section, comment, withdraw, dispose: () => revokeBlobs(blobs) };
}

/** `item → its queued message`: the comment waiting on a finding, or the answer waiting on a
 *  decision; the latest where there are several. A free-text edit from the routine's own page drops
 *  an answer's fields, so its composed text still says which decision it belongs to. */
export function queuedByItem(messages) {
  const comments = new Map(), answers = new Map();
  for (const m of messages) {
    if (m.kind === "decision" && m.target) answers.set(m.target, m);
    else if (m.kind === "comment" && m.target) comments.set(m.target, m);
    else {
      const composed = COMPOSED_DECISION.exec(m.text);
      if (composed) answers.set(composed[1].trim(), m);
    }
  }
  return (item) => (item.type === "decision" ? answers : comments).get(item.id);
}
