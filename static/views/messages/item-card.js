// One item's card on the Messages page: a routine's finish SUMMARY, or a finding, decision or report,
// with its status, prose, origin and the changelog rows that addressed it. Its DOM id is `ref-<ID>`,
// which is where every reference to the item lands (ref-links.js). A finding takes the reviewer's
// comment; a decision is read-only here, and a report is evidence, not a conversation.

import { producedSection } from "/static/components/files/deliverables.js";
import { refHref, refLink } from "/static/components/ui/ref-links.js";
import { plural } from "/static/lib/format.js";
import { md, mdInline } from "/static/lib/md.js";
import { act, chip, el, when } from "/static/lib/util.js";
import { itemAge } from "/static/views/messages/item-age.js";

const STATUS_TONE = {
  open: "waiting_user", in_progress: "partial", addressed: "ok",
  settled: "ok", dropped: "idle", recurred: "failed", unknown: "",
};
//: A run's outcome, on a summary's card. `ok` is the ordinary case and gets no chip.
const OUTCOME_TONE = { partial: "partial", failed: "err", aborted: "err" };
const SEVERITIES = ["problem", "systemic", "redundancy", "improvement", "info"];

const FOLD_OVER_CHARS = 420;

/** The item's prose, or a summary's whole report. Its first block leads and a long rest folds behind
 *  it, so one item does not push the next off the screen. */
function detailBlock(item) {
  const text = item.detail || "";
  if (!text) return null;
  if (text.length <= FOLD_OVER_CHARS) return md(text, "md mt prose");
  // Split only at a line boundary — a cut inside a block would tear a table or leave a `**` open;
  // a body with no break folds whole.
  const blank = text.search(/\n\s*\n/);
  const cut = blank > 0 ? blank : text.indexOf("\n");
  const lead = cut > 0 ? text.slice(0, cut) : "";
  const rest = text.slice(lead.length).trimStart();
  const words = rest.split(/\s+/).filter(Boolean).length;
  return el("div", { class: "mt" },
    lead ? md(lead, "md prose") : null,
    el("details", { class: "mt" },
      el("summary", { class: "muted small" },
        lead ? `read the rest · ${words} words` : `read it · ${words} words`),
      md(rest, "md mt prose")));
}

/** One faint line of facts under a word that says what they are. */
const factLine = (label, facts) =>
  el("div", { class: "faint small mt", style: "display:flex;gap:8px;flex-wrap:wrap" },
    el("span", {}, label), facts);

function originLine(item) {
  const o = item.origin || {};
  const facts = [
    o.routine ? el("span", {}, o.routine) : null,
    o.run_id ? el("a", { href: `#/run/${o.run_id}`, title: "the run this item came from" }, "run ↗")
      : null,
    o.ts ? when(o.ts) : null,
    o.commit ? el("span", { class: "faint" }, `since ${String(o.commit).slice(0, 8)}`) : null,
  ].filter(Boolean);
  return facts.length ? factLine("origin", facts) : null;
}

/** The changes that touched this item, newest first. A link found by scanning a row's prose for ids
 *  is labelled as the guess it is. */
function addressedSection(item) {
  const rows = item.addressed || [];
  if (!rows.length) return null;
  const guesses = rows.filter((r) => r.link !== "explicit").length;
  return el("details", { class: "mt" },
    el("summary", { class: "muted small" }, `addressed · ${plural(rows.length, "change")}`,
      guesses ? ` (${guesses} matched by id scan)` : ""),
    rows.map((r) => el("div", { class: "addressed-item" },
      r.link === "explicit" ? chip("linked", "ok") : chip("best-effort", "partial"),
      el("span", { class: "p-text" }, mdInline(r.summary || r.title || "(change)")),
      r.commit ? el("span", { class: "faint small" }, String(r.commit).slice(0, 8)) : null,
      r.ts ? when(r.ts) : null)));
}

/** A report's routing: the report that took it over, or — where it is addressed — whether the
 *  target's run has picked it up and which rows it answers or settles. Null for an unaddressed one
 *  that nothing took over. */
function routingLine(item) {
  if (item.type !== "report") return null;
  const taker = item.superseded || {};
  if (taker.by) {
    return factLine("folded into", [
      el("a", { href: refHref(taker.by), title: "the report that took this over" }, taker.by),
      taker.to ? el("span", {}, `→ ${taker.to}`) : null,
      taker.ts ? when(taker.ts) : null]);
  }
  if (!item.to) return null;
  return factLine("routing", [
    el("span", {}, `${item.origin?.routine || "?"} → ${item.to}`),
    item.supersedes?.length ? el("span", {}, `takes over ${item.supersedes.join(", ")}`) : null,
    ...deliveryFacts(item),
    // closing an answer means the exchange ends there
    item.answers ? el("span", {}, `answers ${item.answers}${item.closes ? " — closes it" : ""}`) : null,
    item.settles?.length ? el("span", {}, `settles ${item.settles.join(", ")}`
      + (item.closes && !item.answers ? " — asks nothing back" : "")) : null,
    item.answered_by ? el("span", {}, `answered by ${item.answered_by}`) : null]);
}

function deliveryFacts({ delivered, retracted }) {
  if (delivered?.run_id) {
    return [el("a", { href: `#/run/${delivered.run_id}`, title: "the run that picked it up" },
      "picked up ↗"), delivered.ts ? when(delivered.ts) : null];
  }
  if (retracted?.ts) {
    return [el("span", {}, "retracted — the target never saw it"), when(retracted.ts)];
  }
  return [el("span", { class: "faint" }, "not picked up yet — waits for the target's next run")];
}

function refsLine(item) {
  if (!item.refs?.length) return null;
  return el("div", { class: "row mt", style: "gap:6px" },
    el("span", { class: "faint small" }, "refers to"), item.refs.map((r) => refLink(r)));
}

/** The reviewer's comment on a finding. One still queued stays in the box: saving rewrites that same
 *  message. */
function commentBox(queued, { onComment, onWithdraw }) {
  const note = el("textarea", { placeholder: "leave a comment on this finding…", rows: 2,
    style: "min-height:auto" });
  if (queued) note.value = queued.raw;
  const save = el("button", { class: "btn small primary" },
    queued ? "update comment" : "send comment");
  save.onclick = () => { if (note.value.trim()) act(save, () => onComment(note.value)); };
  const drop = el("button", { class: "btn small ghost",
    title: "remove from the inbox — the run never sees it" }, "withdraw");
  drop.onclick = () => act(drop, onWithdraw);
  return el("div", {},
    queued ? el("div", { class: "faint small mt" },
      "queued for the next run — edit or withdraw it until then") : null,
    el("div", { class: `row ${queued ? "" : "mt"}`, style: "gap:8px;align-items:flex-end" },
      el("div", { style: "flex:1" }, note), save, queued ? drop : null));
}

/** What the card's status chip says, and its colour. A summary is READ rather than worked on, and an
 *  answered decision stays answered once a run has drained the message that answered it. */
function statusChip(item, { queued, answered }) {
  const status = item.status || "unknown";
  if (item.type === "summary") {
    return status === "settled" ? chip("read", "idle") : chip("unread", "waiting_user");
  }
  if (queued && item.type === "decision") return chip("answer queued", "partial");
  if (answered && status === "open") return chip("answered", "ok");
  return chip(status, STATUS_TONE[status] ?? "");
}

/** Marks a summary read, or unread again. */
function readButton(item, onRead) {
  const read = item.status === "settled";
  const btn = el("button", {
    class: `btn small ${read ? "ghost" : ""}`,
    title: read
      ? "mark unread — brings this routine's message back to the unread view"
      : "mark read — it comes back on its own when this routine finishes a newer run",
    onclick: () => act(btn, () => onRead(!read)),
  }, read ? "unread" : "✓ read");
  return btn;
}

function cardHead(item, { queued, answered, onRead }) {
  const isSummary = item.type === "summary";
  return el("div", { class: "row spread" },
    el("div", { class: "row", style: "gap:9px" },
      statusChip(item, { queued, answered }),
      chip(item.type, "idle"),
      SEVERITIES.includes(item.severity) ? chip(item.severity, `sev-${item.severity}`) : null,
      isSummary && OUTCOME_TONE[item.outcome]
        ? chip(item.outcome, OUTCOME_TONE[item.outcome]) : null,
      el("strong", { class: "prose" }, item.title || item.id)),
    el("div", { class: "row", style: "gap:8px" },
      isSummary ? readButton(item, onRead) : null,
      isSummary
        ? el("a", { class: "faint small", href: `#/run/${item.id}` }, "open the run")
        : el("span", { class: "faint small" }, item.id)));
}

/**
 * The card for one `/api/items` row. `queued` is this item's message still waiting in the
 * self-audit inbox, `answered` whether a decision has its answer on record. The writes reject on
 * failure, which the card says: `onRead(read)` for a summary, `onComment(text)` and `onWithdraw()`
 * for a finding.
 */
export function itemCard(item, { queued, answered, onRead, onComment, onWithdraw }) {
  const undecided = item.type === "decision" && !["settled", "dropped"].includes(item.status);
  return el("div", { class: "panel mt", id: `ref-${item.id}` },
    cardHead(item, { queued, answered, onRead }),
    item.archive_only ? el("div", { class: "faint small mt" },
      "archive — no entry in the current report; what is known comes from the changelog below")
      : null,
    detailBlock(item),
    item.type === "summary" ? producedSection(item.deliverables, item.id) : null,
    item.recurred ? el("div", { class: "faint small mt", "data-recurred": "" },
      `came back: ${item.recurred.targets.join(", ")} still reads after ${item.recurred.change}`
      + ` on ${item.recurred.routine} (its change contract: ${item.recurred.contract_verdict})`)
      : null,
    item.evidence?.length ? el("div", { class: "row mt", style: "gap:6px" },
      el("span", { class: "faint small" }, "evidence"),
      item.evidence.map((e) => el("span", { class: "ref-tag" }, String(e)))) : null,
    item.options?.length && undecided
      ? el("div", { class: "faint small mt" }, `options: ${item.options.map(String).join("  ·  ")}`)
      : null,
    item.resolution ? el("div", { class: "muted small mt" }, `resolution: ${item.resolution}`) : null,
    routingLine(item),
    refsLine(item),
    originLine(item),
    itemAge(item),
    addressedSection(item),
    item.type === "finding" ? commentBox(queued, { onComment, onWithdraw }) : null);
}
