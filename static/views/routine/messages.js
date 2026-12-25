// The four message folders of one routine (docs/messages.md). INBOX waits for the next run and is
// the operator's to edit or withdraw until a run drains it. OUTBOX holds reports this routine
// addressed to another that have not been picked up: retractable, never editable, because a report
// is the run's own utterance. READ and RECEIVED are what was consumed on either side: history.

import { api } from "/static/data/api.js";
import { attachmentRow, revokeBlobs } from "/static/components/files/attachments.js";
import { clampedBody } from "/static/components/ui/clamped-body.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { refHref } from "/static/components/ui/ref-links.js";
import { newestRead } from "/static/lib/latest.js";
import { el, toast, toastError, when } from "/static/lib/util.js";

// each folder: its tab's label, what it holds (the tab's tooltip), what an empty one says, and how
// one of its messages is drawn
const FOLDERS = {
  inbox: { label: "Inbox", card: inboxCard,
    hint: "waiting for the next run — drained at boot (or a live run's next turn boundary); write, edit or withdraw freely until then",
    empty: "nothing waiting — the next run boots with an empty inbox" },
  outbox: { label: "Outbox", card: outboxCard,
    hint: "reports this routine addressed to another routine, not yet picked up — retractable until the recipient's run drains them",
    empty: "no pending hand-offs — every addressed report was picked up (or none was filed)" },
  read: { label: "Read", card: readCard,
    hint: "already consumed by this routine's runs, newest first — history, not a work queue",
    empty: "no consumed messages yet — they appear here once a run drains its inbox" },
  received: { label: "Received", card: receivedCard,
    hint: "reports this routine filed that the recipient's run has picked up",
    empty: "nothing picked up yet — a delivered report moves here from the outbox" },
};

/** Mount the folders into `host`. Returns `{ reload, destroy }`; `destroy` retires the reads still
 *  out and frees the attachment thumbnails, whose decoded images live until their URL is revoked. */
export function mountMessages(host, slug) {
  const tabs = el("div", { class: "msg-tabs" });
  const body = el("div", {});
  host.append(tabs, body);
  const reads = newestRead();
  const blobs = [];
  let data = {};
  let folder = "inbox";
  const ctx = { slug, blobs, reload, repaint: render };

  async function reload() {
    const isNewest = reads.begin();
    let next;
    try { next = await api(`/api/routines/${slug}/messages`); }
    catch (err) {
      if (isNewest()) body.replaceChildren(el("div", { class: "muted small" },
        `couldn't load the messages — ${err.message}`));
      return;
    }
    if (!isNewest()) return;
    data = next;
    render();
  }

  function render() {
    revokeBlobs(blobs);          // the rows about to be replaced held these
    tabs.replaceChildren(...Object.entries(FOLDERS).map(([name, { label, hint }]) =>
      el("button", { type: "button", class: "msg-tab", title: hint,
        "aria-pressed": String(folder === name), onclick: () => { folder = name; render(); } },
        label, " ", el("span", { class: "msg-tab-n" }, String((data[name] || []).length)))));
    const rows = data[folder] || [];
    const { card, empty } = FOLDERS[folder];
    body.replaceChildren(rows.length
      ? el("div", { class: "msg-list" }, rows.map((m) => card(m, ctx)))
      : el("div", { class: "msg-empty" }, empty));
  }

  reload();
  return { reload, destroy: () => { reads.dispose(); revokeBlobs(blobs); } };
}

// ---- one message ---------------------------------------------------------------------------

const messageUrl = (slug, m) =>
  `/api/routines/${slug}/messages/${encodeURIComponent(String(m.file || "").replace(/\.json$/, ""))}`;
const sender = (m) => (/^web(-|$)/.test(m.from || "") ? "you" : m.from || "user");

/** A message's head: whose it is, the report behind it (`reportHint` is that link's tooltip), when,
 *  then what the folder adds. */
function head(source, m, { reportHint = null }, ...rest) {
  return el("div", { class: "msg-head" },
    el("span", { class: "msg-src" }, source),
    m.report ? el("a", { class: "ref-link", href: refHref(m.report),
      title: reportHint }, m.report) : null,
    m.ts ? when(m.ts, { mode: "rel" }) : null, ...rest);
}

const attachments = (m, { slug, blobs }) => attachmentRow(m.attachments,
  (rel) => `/api/routines/${slug}/attachment?path=${encodeURIComponent(rel)}`, blobs);

function inboxCard(m, ctx) {
  const { slug, reload } = ctx;
  const { node: text, toggle: more } = clampedBody(m.text, "msg-text");
  const edit = el("button", { class: "btn small ghost",
    title: "rewrite the message in place — same file, same queue position",
    onclick: () => {
      card.replaceChildren(...inboxEditor(m, inboxHead(), ctx));
      card.querySelector("textarea").focus();
    } }, "edit");
  const drop = el("button", { class: "btn small ghost",
    title: "remove it from the inbox — the run never sees it" }, "withdraw");
  drop.onclick = async () => {
    drop.disabled = true;
    try {
      await api(messageUrl(slug, m), { method: "DELETE" });
      toast("withdrawn — the run won't see it");
      await reload();
    } catch (err) { toastError(err); drop.disabled = false; }
  };
  const inboxHead = () => head(sender(m), m, { reportHint: "the delivered report behind this message" },
    el("span", { class: "msg-ops" }, ...[more, edit, drop].filter(Boolean)));
  const card = el("div", { class: "msg-item inbox" }, inboxHead(), text, attachments(m, ctx));
  return card;
}

/** The card's content while its text is rewritten; saving or cancelling repaints the list. */
function inboxEditor(m, headNode, { slug, reload, repaint }) {
  const area = el("textarea", { class: "code", rows: 3, style: "min-height:auto" });
  area.value = m.text || "";
  const save = el("button", { class: "btn small primary" }, "save");
  save.onclick = async () => {
    if (!area.value.trim()) return;
    save.disabled = true;
    try {
      await api(messageUrl(slug, m), { method: "PUT", body: { text: area.value } });
      toast("updated — still queued for the next run");
      await reload();
    } catch (err) { toastError(err); save.disabled = false; }
  };
  return [headNode, area, el("div", { class: "row mt", style: "gap:6px" }, save,
    el("button", { class: "btn small ghost", onclick: repaint }, "cancel"))];
}

function readCard(m, ctx) {
  const { node: text, toggle: more } = clampedBody(m.text, "msg-text");
  return el("div", { class: "msg-item read" },
    head(sender(m), m, {},
      m.run_ts ? el("a", { href: `#/run/${ctx.slug}:${m.run_ts}`,
        title: "the run that consumed it" }, "consumed by run ↗") : null,
      more ? el("span", { class: "msg-ops" }, more) : null),
    text, attachments(m, ctx));
}

/** A report addressed to another routine, from the ledger: a title and its detail. */
function reportCard(folder, m, ...headRest) {
  return el("div", { class: `msg-item ${folder}` },
    head(`→ ${m.to || "?"}`, m, {}, ...headRest),
    m.title ? el("div", { class: "msg-title" }, m.title) : null,
    m.text ? el("div", { class: "msg-detail" }, m.text) : null);
}

function outboxCard(m, { slug, reload }) {
  const retract = el("button", { class: "btn small ghost",
    title: "withdraw the pending delivery — the recipient never sees it; the ledger "
      + "records the retraction and the item reads dropped" }, "retract");
  retract.onclick = async () => {
    if (!(await confirmDialog(
      `Retract ${m.report} before ${m.to} picks it up? To send a correction instead, `
      + "write your own message into that routine's inbox.",
      { confirmLabel: "retract", danger: true }))) return;
    retract.disabled = true;
    try {
      await api(`/api/routines/${slug}/outbox/${m.report}`, { method: "DELETE" });
      toast(`${m.report} retracted — ${m.to} never sees it`);
      await reload();
    } catch (err) { toastError(err, 5000); retract.disabled = false; }
  };
  return reportCard("outbox", m, el("span", { class: "msg-ops" }, retract));
}

function receivedCard(m) {
  const { delivered } = m;
  return reportCard("received", m,
    delivered ? el("a", { href: `#/run/${delivered.run_id}`,
      title: "the recipient's run that picked it up" }, "picked up ↗") : null,
    delivered?.ts ? when(delivered.ts, { mode: "rel" }) : null);
}
