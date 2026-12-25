// Messages: the system-maintenance index (the Items page renamed, D74) — every self-audit
// finding (F) and decision (D), and every report (R) a run filed (addressed to the routine
// that owns it, or left for triage), with its status, purpose, origin and when it was
// addressed. It absorbed the Audit page in 0.106.0: the report header, the reviewer-feedback
// composer and the changelog all live here, and every F/D/R reference anywhere in the
// console lands on a card built by item-card.js.
//
// The feedback loop is explicit: everything submitted lands in the self-audit routine's
// inbox and is consumed by its next run — the "waiting for the next run" list shows the
// WHOLE queue (structured feedback, plain notes, engine deliveries), editable and
// withdrawable until then. A free note is a plain user message since D74 (created through
// the same generic endpoint every routine page uses); only the structured feedback kinds
// (finding comments, decision answers) keep their tagged channel, because their text is
// re-formatted from fields. Decisions are still ANSWERED on the Decisions page (one inbox,
// meta-badged); here they are read-only cards. Per-routine message folders live on each
// routine's own page (routine/messages.js).

import { api } from "/static/data/api.js";
import { clampedBody } from "/static/components/ui/clamped-body.js";
import { md, summaryLine } from "/static/lib/md.js";
import { setQuery } from "/static/lib/router.js";
import { ACTIVE } from "/static/views/messages/backlog-chips.js";
import { messagesFilters } from "/static/views/messages/filters.js";
import { itemCard } from "/static/views/messages/item-card.js";
import { newPass, queuedAttachmentRow, revokeQueued } from "/static/views/messages/queued-attachments.js";
import { orphanBanner } from "/static/views/messages/orphan-banner.js";
import { messagesPanels } from "/static/views/messages/panels.js";
import { focusRef, linkifyRefs } from "/static/components/ui/ref-links.js";
import { chip, el, emptyState, skeleton, toast, toastError, when } from "/static/lib/util.js";

export async function render(view, query = {}) {
  // Default to the ACTIVE backlog (open, in_progress, recurred) — a worklist first, an archive on
  // request: `?status=all` or any explicit status overrides (D75). A ?focus=<id> deep-link
  // exists to show THAT card, which may be archived, so it defaults to the whole set.
  const defaultStatus = query.focus ? "" : ACTIVE;
  // …and to SUMMARIES, what replaced the Summary page (operator order 2026-09-05): landing
  // here answers "what did everything I run last tell me", with the backlog one chip away —
  // a deliberate reversal of D75, because the backlog is a producer's view and the summaries
  // are the reader's. `status` and `type` need the SAME explicit-`all` sentinel, or clicking
  // the active summary chip off comes back on at the next reload.
  const defaultType = query.focus ? "" : "summary";
  // A row another report TOOK OVER is off every list by default — it is not a peer item, it
  // settles with its carrier, and the carrier's card names it. A ?focus deep-link must still
  // land on one, so a reflink to a folded row turns the filter on rather than 404ing visually.
  const filters = { type: query.type ? (query.type === "all" ? "" : query.type) : defaultType,
                    status: query.status ? (query.status === "all" ? "" : query.status)
                                         : defaultStatus,
                    routine: query.routine || "", owner: query.owner || "",
                    search: query.search || "",
                    // What a row is FOR, beside what it is: `issue` (raised about this
                    // instance) or `exchange` (a move in a thread between routines). No
                    // default — the two populations are shown together until one is asked for.
                    purpose: query.purpose || "",
                    folded: query.focus ? "1" : (query.folded === "1" ? "1" : "") };
  // An emptied filter must survive reload as a CHOICE, not fall back to the
  // default — so "" (show everything) is written to the URL as the explicit "all".
  const syncURL = () => setQuery({ ...filters, status: filters.status || "all",
                                   type: filters.type || "all",
                                   folded: filters.folded || "",
                                   focus: query.focus || "" });

  // F303: with one row per routine and no bulk action, clearing a read backlog was one click
  // per routine. Shown only while summaries are what you are looking at — it means nothing
  // over findings, which are settled by the work rather than by being read.
  const sweepBtn = el("button", { class: "btn small", hidden: true }, "✓ mark all read");
  sweepBtn.onclick = async () => {
    sweepBtn.disabled = true;
    try {
      const r = await api("/api/items/read-all", { method: "POST", body: {} });
      toast(r.marked ? `${r.marked} marked read` : "nothing left to mark");
      await load();
    } catch (err) { toastError(err, 5000); }
    sweepBtn.disabled = false;
  };

  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("h1", {}, "Messages"),
      el("div", { class: "sub" },
        "what your routines told you, and the findings, decisions and reports behind it")),
    el("div", { class: "row" }, sweepBtn,
      el("button", { class: "btn small", onclick: () => load() }, "↻ refresh"))));

  const header = el("div", {});
  // The bar owns the chips (type, PURPOSE, status, owner), the routine select and the search
  // box with its debounce: it mutates this view's own `filters` and calls back to sync the URL
  // and reload, so the chips and the URL cannot disagree about which filter is on.
  const bar = messagesFilters({ filters, onChange: () => { syncURL(); load(); } });
  const body = el("div", {});
  body.append(skeleton());
  // Outside every filter below: F793's orphan groups, then the two stream readings.
  const panels = messagesPanels();
  view.append(header, orphanBanner(), ...panels.nodes, bar.node, body);

  // ---- feedback → the routine's inbox → consumed by the next (or current) run -----------
  // Structured feedback (finding comments, decision answers) keeps the tagged audit
  // channel — its text is re-formatted from fields. Plain messages (the free note, or any
  // other queued message) go through the generic per-routine message endpoints (D74).
  let routineSlug = "self-audit";   // overwritten from the API response on every load
  async function submit(payload, okMsg) {
    const r = await api("/api/audit/feedback", { method: "POST", body: payload });
    toast(r.delivery === "mid-run"
      ? `${okMsg} → inbox → the RUNNING self-audit picks it up this run`
      : `${okMsg} → inbox → consumed by the next self-audit run`, 4200);
    await load();
  }
  async function updateFeedback(id, payload, okMsg) {
    await api(`/api/audit/feedback/${encodeURIComponent(id)}`, { method: "PUT", body: payload });
    toast(`${okMsg} — still queued for the next run`);
    await load();
  }
  async function updateMessage(id, text) {
    await api(`/api/routines/${routineSlug}/messages/${encodeURIComponent(id)}`,
      { method: "PUT", body: { text } });
    toast("updated — still queued for the next run");
    await load();
  }
  async function withdrawMessage(id) {
    await api(`/api/routines/${routineSlug}/messages/${encodeURIComponent(id)}`,
      { method: "DELETE" });
    toast("withdrawn — the run won't see it");
    await load();
  }

  // ---- sections ------------------------------------------------------------------------
  function pendingRow(p) {
    const row = el("div", { class: "pending-item" });
    const drop = el("button", { class: "btn small ghost",
      title: "remove from the inbox — the run never sees it" }, "withdraw");
    drop.onclick = async () => {
      drop.disabled = true;
      try { await withdrawMessage(p.id); }
      catch (err) { toastError(err); drop.disabled = false; }
    };
    const edit = el("button", { class: "btn small ghost" }, "edit");
    edit.onclick = () => {
      const ta = el("textarea", { rows: 2, style: "min-height:auto;flex:1" });
      ta.value = p.kind ? (p.raw || "") : (p.text || "");
      const save = el("button", { class: "btn small primary" }, "save");
      save.onclick = async () => {
        if (!ta.value.trim() && !p.choice) return;   // a decision may stand on its choice alone
        save.disabled = true;
        try {
          if (p.kind) await updateFeedback(p.id, { kind: p.kind, target: p.target, choice: p.choice, text: ta.value }, "updated");
          else await updateMessage(p.id, ta.value);
        } catch (err) { toastError(err); save.disabled = false; }
      };
      const cancel = el("button", { class: "btn small ghost", onclick: () => load() }, "cancel");
      row.replaceChildren(chip("queued", "idle"), ta, save, cancel, drop);
      ta.focus();
    };
    // A queued message waits on the routine's NEXT RUN — a machine, not a person — so it wears
    // `queued`, not the summons chip the console keeps for "answer me". The body is model or
    // operator prose, clamped to two lines with an expander: a 40-line report used to push the
    // items below it two screens down. Edit and withdraw are unmoved.
    const { node: text, toggle: more } = clampedBody(p.text);
    // filter(Boolean): append stringifies a null argument into the text "null" (el() drops
    // null children, append does not) — a queued item with no ts rendered a literal "null".
    // D275: and the files he attached, shown back here as on the routine's own panel.
    row.append(...[chip("queued", "idle"), text, queuedAttachmentRow(p, routineSlug),
      p.ts ? when(p.ts) : null, more, edit, drop].filter(Boolean));
    return row;
  }

  function pendingSection(pending) {
    if (!pending.length) return null;
    return el("div", {},
      el("h2", {}, `Waiting for the next run · ${pending.length}`),
      el("div", { class: "panel" },
        el("div", { class: "set-desc muted small" },
          "the self-audit routine's whole inbox — every queued message stays editable and withdrawable right here until a run consumes it (then it disappears from this list)"),
        ...pending.map(pendingRow)));
  }

  // The full changelog, including rows that name no item — an item's own history rides on its
  // card (`addressed`), but the archive as a whole stays readable here.
  function changelogSection(entries) {
    if (!(entries || []).length) return null;
    return el("details", { class: "mt" },
      el("summary", {}, el("strong", {}, `Changelog · ${entries.length} recorded changes`)),
      ...entries.map((c) => el("div", { class: "panel mt" },
        el("div", { class: "row spread" },
          // a changelog row's summary is written by the run that made the change, in the
          // markdown it writes everything else in — the item card already renders it
          el("strong", { class: "prose" }, summaryLine(c.summary || c.title, "(change)")),
          el("span", { class: "muted small" },
            c.ts ? when(c.ts) : null,
            c.commit ? ` · ${String(c.commit).slice(0, 8)}` : "")),
        c.detail ? md(c.detail, "md muted mt prose") : null)));
  }

  // "Message the next run" retired from this page (user order 2026-08-12): it duplicated
  // the generic Messages channel on self-audit's own routine page — write there instead.

  // ---- filters -------------------------------------------------------------------------
  // The bar is built above (it has to exist before `view.append` mounts it); the only thing
  // left here is the one control that is the PAGE's rather than the bar's.
  function renderFilterBar(data) {
    sweepBtn.hidden = filters.type !== "summary";
    bar.render(data);
  }

  // ---- load ----------------------------------------------------------------------------
  // Every chip, the routine select, the search box and each card action reload, and a slow
  // daemon answers them out of order: the read for the filter you LEFT used to land after the
  // one you chose and replace it, under chips that said otherwise. Only the newest one paints.
  let loadSeq = 0;
  async function load() {
    const seq = ++loadSeq;
    const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v));
    let data;
    try { data = await api(`/api/items?${qs}`); }
    catch (err) {
      if (seq === loadSeq) body.replaceChildren(emptyState("✕", "Couldn't load the items", err.message));
      return;
    }
    if (seq !== loadSeq) return;

    header.replaceChildren();
    body.replaceChildren();
    // report header: the current window, the summary, the last run. Without a self-audit routine
    // there is none — but every routine's summary is still served, and still listed below.
    const r = data.report;
    if (!data.exists) {
      header.append(emptyState("◌", "The self-audit routine isn't set up yet",
        "Once it's created (it ships with the install, under the meta tag) and has run, its findings and decisions appear here beside your routines' summaries — together with any bug report a run files."));
    } else if (r) {
      // Every other block on this page announces itself with a rule header; this one did not,
      // so the page opened on an unlabelled mono vitals line followed by seven lines of serif
      // in nobody's named voice. It is the last self-audit pass — say so, and let it fold the
      // way the changelog below it does.
      const meta = el("span", { class: "muted small" });
      if (r.since?.window) meta.append(`${r.since.window}  ·  `);
      if (r.generated) meta.append("generated ", when(r.generated));
      if (r.since?.commit) meta.append(`  ·  since ${String(r.since.commit).slice(0, 8)}`);
      header.append(el("h2", {}, `${data.routine || "self-audit"} · last pass`));
      header.append(r.summary
        ? el("details", { class: "panel", open: true, "data-report-summary": "" },
            el("summary", {}, meta), md(r.summary, "md prose mt"))
        : el("div", { style: "margin-bottom:4px" }, meta));
    } else {
      header.append(data.last_run
        ? emptyState("▢", "No report from the last run",
            `The last run (${data.last_run.state}) produced no report. Items known from the changelog and the report ledger are still listed below.`)
        : emptyState("◌", "Never ran",
            "The self-audit routine runs on its schedule (or hit ▶ run now on its page). Leave a prompt below for its first run."));
    }

    renderFilterBar(data);

    routineSlug = data.routine || routineSlug;
    const pending = newPass(data.queued || []);   // D275: last pass's thumbnails are dead
    // which decision ids already have an answer queued, and which findings a comment —
    // structured fields when present, text parse for messages queued before they existed
    const queuedDecisions = new Map();
    const queuedComments = new Map();   // finding id → latest queued comment (oldest first, last wins)
    for (const p of pending) {
      if (p.kind === "decision" && p.target) { queuedDecisions.set(p.target, p); continue; }
      if (p.kind === "comment" && p.target) { queuedComments.set(p.target, p); continue; }
      const m = /^\[AUDIT decision · ([^\]]+)\]\s*(.*)$/.exec(p.text || "");
      if (m) queuedDecisions.set(m[1].trim(), p);
    }
    const answered = new Set(data.answered_decisions || []);

    const pendingBox = pendingSection(pending);
    if (pendingBox) body.append(pendingBox);

    const items = data.items || [];
    const total = data.total ?? items.length;
    body.append(el("h2", {}, `Items · ${items.length}${total > items.length ? ` of ${total}` : ""}`));
    if (!items.length) {
      body.append(emptyState("▢", "Nothing matches these filters",
        "Clear the type / status / routine filters above."));
    } else {
      for (const item of items) {
        const queued = item.type === "decision" ? queuedDecisions.get(item.id)
          : queuedComments.get(item.id);
        body.append(itemCard(item, {
          queued,
          answered: answered.has(item.id),
          onRead: item.type !== "summary" ? null : async (read) => {
            try {
              await api(`/api/items/${item.id}/read`, { method: "POST", body: { read } });
              await load();
            } catch (err) { toastError(err); }
          },
          onSave: item.type === "finding" ? async (text, q) => {
            const payload = { kind: "comment", target: item.id, text };
            try {
              if (q) await updateFeedback(q.id, payload, "comment updated");
              else await submit(payload, "comment sent");
            } catch (err) { toastError(err); }
          } : null,
          onWithdraw: async (q, btn) => {
            try { await withdrawMessage(q.id); }
            catch (err) { toastError(err); if (btn) btn.disabled = false; }
          },
        }));
      }
    }

    const changelog = changelogSection(data.changelog);
    if (changelog) body.append(changelog);
    // every F63/D14/R7 mention in the report's prose becomes a link to its card above
    linkifyRefs(body);
    linkifyRefs(header);
  }

  await load();
  // arriving via a ref link (#/messages?focus=F63): land on the named card and flash it
  if (query.focus) focusRef(String(query.focus));
  // The search debounce is the one thing here that outlives a click: left pending, it would
  // fetch for a page nobody is on and write these filters into the NEXT page's URL.
  // The panels above poll on their own clocks, so leaving the page stops them too.
  return () => { bar.dispose(); revokeQueued(); panels.dispose(); };
}
