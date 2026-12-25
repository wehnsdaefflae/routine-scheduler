// HOOK ACTIVITY — the hook stream's two readings, on the MESSAGES page above the ledger list:
// "Fires next" (the one-shots still armed, soonest first) and "Spoken into runs" (the last day's
// mid-run injections and run-tree hooks). It moved off the Routines page on the operator's order
// (2026-11-23), and the reason is the stream's own shape: 6,064 of its 8,043 rows ARE the report
// ledger this page reads, so the stream's readings and the ledger's rows belong on one page.
//
// Both come from ONE fetch of `/api/hook-activity`, because they are one fold of one file
// (`readmodels/hook_activity.py`): two endpoints would parse `.control/hooks.jsonl` twice per
// refresh to answer halves of the same question.
//
// WHY THIS PANEL EXISTS: every one of those rows has been written for months and read by nobody
// — a one-shot armed from a routine page, a report or an escalation rung speaking into a live
// run, a run-tree hand-back whose write failed. The two questions the stream exists to answer
// for the instance had no answer anywhere in the console.
//
// It refreshes on its OWN 60 s timer and on `run_finished` only — never on every bus tick. A
// finished run is when an injection's row stops changing and when a one-shot gets consumed; the
// other events move nothing here, and a config-shaped read refetched per tick is a storm this
// page has already paid for once.
//
// ZERO IS A READING: an instance with nothing armed and nobody speaking renders both sections
// saying so, because an absent panel and a quiet one are indistinguishable.

import { api } from "/static/data/api.js";
import { el } from "/static/lib/util.js";

const REFRESH_MS = 60_000;
const HORIZON_H = 24;
const SINCE_H = 24;

// A stamp as a reader wants it in a row: the day and the minute, nothing else.
const when = (ts) => (ts || "").replace("T", " ").slice(0, 16) || "—";

// ZERO IS A READING, and it is rendered as a line of this PANEL's — deliberately not util.js's
// `emptyState`. That builds a page-level `.empty` block, and the Routines page already has one
// for "nothing matches this filter": two more on the same page turned an existing browser test's
// `.empty` locator into a three-element strict-mode violation (test_dashboard_table.py). A
// panel's own quiet reading belongs to the panel.
const quiet = (text) => el("div", { class: "hookact-quiet" }, `◌ ${text}`);

function fireRow(r) {
  return el("div", { class: "hookact-row hookact-fire" },
    el("span", { class: "hookact-when" }, when(r.fires_at)),
    r.routine
      ? el("a", { href: `#/routine/${r.routine}` }, r.routine)
      : el("span", { class: "faint" }, "an unnamed routine"),
    // a pending one-shot whose instant has passed is NOT dropped by the fold: it is one the
    // daemon has not consumed yet, and saying so is the whole point of showing it
    r.overdue ? el("span", { class: "chip bare hookact-overdue",
      title: "its instant has passed and the daemon has not consumed it yet" }, "overdue") : null,
    el("span", { class: "small" }, r.reason || ""),
    r.requested_by
      ? el("span", { class: "faint small" }, ` armed by ${r.requested_by}`)
      : null);
}

function deliveryRow(r) {
  // WHO spoke, in the server's own words: the channel knows, and a raw `web-converse` says
  // nothing to a reader. `person` is `channels.user_authored` — never a second list here. The
  // second class is added rather than interpolated into the first, so both tokens are plain
  // literals the class contract can see (tests/class_survey.py).
  const who = el("span", { class: "hookact-who" }, r.who || r.via);
  if (r.person) who.classList.add("hookact-person");
  return el("div", { class: "hookact-row hookact-delivery" },
    el("span", { class: "hookact-when" }, when(r.ts)),
    r.run_id
      ? el("a", { href: `#/run/${r.run_id}`, title: r.run_id }, r.routine || r.run_id)
      : el("span", { class: "faint" }, "a run that is gone"),
    r.turn ? el("span", { class: "faint small" }, `turn ${r.turn}`) : null,
    who,
    el("span", { class: "small" }, r.text || ""),
    // `open` on a run-tree row means the write FAILED: the stream is the only record of that
    // anywhere, because a run-tree hook deliberately gets no R id
    r.undelivered
      ? el("span", { class: "chip bare hookact-undelivered" }, r.undelivered_note)
      : null);
}

// ONE ROW PER RECIPIENT of the whole stream: how many rows are that routine's, of which
// sources, and when the newest landed. This is the reading that makes this the stream's page
// rather than a window onto two of its six sources — the two sections above cover 1,897 of the
// instance's 11,256 rows, and the ledger list below covers the report and item ones, so until
// this section existed no surface answered "what is in there, and whose is it".
//
// The rows are grouped into BANDS (below) rather than listed flat: 75 recipients ordered by
// weight alone put the two queues a person drains among the dead ones.
//
// `queue` is the server's word, not a spelling of the recipient here: triage and the operator
// are the two groups that name work for a PERSON, and a reader scanning for what to drain needs
// them marked rather than inferred from a name they would have to know.
function streamRow(r) {
  const sources = Object.entries(r.sources || {})
    .map(([source, n]) => `${source} ${n}`).join("  ·  ");
  return el("div", { class: "hookact-row hookact-stream" },
    el("span", { class: "hookact-when" }, when(r.newest)),
    r.queue
      ? el("span", { class: "chip bare hookact-queue",
          title: "not a routine — a queue someone has to drain" }, r.recipient)
      // a recipient the fleet no longer has gets NO link: the routine page it would point at
      // is a 404, and a dead link reads as a live one until it is clicked
      : r.band === "gone"
        ? el("span", { class: "hookact-goneto" }, r.recipient)
        : el("a", { href: `#/routine/${r.recipient}` }, r.recipient),
    el("span", { class: "hookact-count" }, `${r.rows}`),
    el("span", { class: "faint small" }, sources));
}

// WHY THE STREAM LIST IS BANDED. Ordered by weight alone it was one flat list — 75 rows on the
// live instance when this was built, with the two queues a PERSON has to drain sitting between
// recipients the fleet no longer holds. "Super confusing as a simple list" (the operator,
// 2026-12-23), and the cause is that one list was answering three questions: what is waiting for
// me, where the live traffic is, and what is merely history. Each band says which question it
// answers and what it holds, so the page can be read downwards and stopped at any point.
const BANDS = [
  ["queue", "Waiting for you",
    (b) => `${b.rows} rows in ${b.recipients} queue${b.recipients === 1 ? "" : "s"} — `
      + "nobody but a person drains these"],
  ["live", "The routines you run",
    (b) => `${b.rows} rows across ${b.recipients} routine${b.recipients === 1 ? "" : "s"} `
      + "this instance still holds"],
  ["gone", "Recipients that are gone",
    (b) => `${b.rows} rows for ${b.recipients} recipient${b.recipients === 1 ? "" : "s"} the `
      + "fleet no longer has"],
];

//: The one band whose name does not say enough on its own: WHY those recipients are gone, and
//: why their rows are still here. It is a title rather than a line, because measured in the
//: rendering it wrapped to a full-width paragraph and made the band a wall of prose — the
//: opposite of what banding the list is for.
const GONE_WHY = "a retired routine or a finished conversation — nothing will ever read these "
  + "rows, and they are kept because the stream is append-only";

//: The dead band is FOLDED by default and the two live ones are not. It is the largest by
//: recipient count and the least actionable, so open it is most of the list's height for the
//: least of its meaning — but it is never dropped: rows nobody will read are exactly what a
//: reader cannot discover any other way, and an absent band and an empty one read alike.
const FOLDED_BANDS = new Set(["gone"]);

function bandSection(name, heading, describe, rows, counts) {
  const body = el("div", { class: "hookact-bandrows" }, ...rows.map(streamRow));
  const summary = el("summary", { ...(name === "gone" ? { title: GONE_WHY } : {}) },
    el("span", { class: "hookact-bandname" }, heading),
    el("span", { class: "faint small" }, describe(counts)));
  // `data-band` rather than a `hookact-band-<name>` class: the band carries no appearance of
  // its own (the three sections are one shape of disclosure), and an interpolated class name is
  // invisible to the class contract's survey — so it could never be styled or reached by a rule.
  // The browser suite selects a band by this attribute.
  return el("details", { class: "hookact-band", "data-band": name,
    ...(FOLDED_BANDS.has(name) ? {} : { open: true }) }, summary, body);
}

/**
 * The hook-activity panel: `{ node, start, dispose }`. `start()` is idempotent — the first call
 * loads and arms the 60 s timer and the `run_finished` listener; later calls just refresh.
 */
export function hookActivityPanel() {
  const fires = el("div", { class: "hookact-fires" });
  const spoken = el("div", { class: "hookact-spoken" });
  const stream = el("div", { class: "hookact-streamrows" });
  const node = el("details", { class: "panel mt hookact-panel", open: true },
    el("summary", {}, "hook activity — the whole stream, what fires next, and who spoke"),
    // `hookact-sub`, not the page-level `sub`: on the Messages page that class already belongs
    // to the page head, and two of them made an existing test's `.sub` locator a strict-mode
    // violation — the same collision this panel's `quiet()` avoids for `.empty`.
    el("div", { class: "hookact-sub" },
      "one read of the hook stream: every row by whom it concerns, the one-shots still armed, "
      + "and the last day's mid-run injections and run-tree hand-backs"),
    el("h3", { class: "hookact-head" }, "The whole stream, by recipient"), stream,
    el("h3", { class: "hookact-head" }, "Fires next"), fires,
    el("h3", { class: "hookact-head" }, "Spoken into runs"), spoken);

  let started = false, timer = null, inflight = false, disposed = false;

  function paint(d) {
    const armed = d.next_fires || [];
    const said = d.deliveries || [];
    const whole = d.whole_stream || {};
    const rows = whole.rows || [];
    // The coverage line is rendered rather than checked away: `covered` short of `total` means
    // the fold did not account for some row, which is exactly the silence a later step that
    // adds a source would otherwise ship. Equal numbers are the ordinary case and say so.
    const covered = Number(whole.covered || 0), total = Number(whole.total || 0);
    const bands = whole.bands || {};
    stream.replaceChildren(rows.length
      ? el("div", {},
          el("div", { class: "hookact-coverage faint small" },
            covered === total
              ? `${total} rows, all attributed`
              : `${covered} of ${total} rows attributed — ${total - covered} the fold did not place`),
          // one section per band, in the reader's order, and a band with no recipients is left
          // out entirely — an empty "waiting for you" is said by its absence from a list whose
          // every section carries its own count
          ...BANDS.map(([name, heading, describe]) => {
            const mine = rows.filter((r) => r.band === name);
            return mine.length
              ? bandSection(name, heading, describe, mine,
                  bands[name] || { rows: 0, recipients: mine.length })
              : null;
          }).filter(Boolean))
      : quiet("the stream is empty — no hook has been written on this instance yet"));
    fires.replaceChildren(armed.length
      ? el("div", {}, ...armed.map(fireRow))
      : quiet(`nothing armed — no one-shot fires in the next ${d.horizon_h || HORIZON_H} hours`));
    spoken.replaceChildren(said.length
      ? el("div", {}, ...said.map(deliveryRow))
      : quiet("nobody spoke — no injection or run-tree hook in the last "
        + `${d.since_h || SINCE_H} hours`));
  }

  async function load() {
    if (inflight || disposed) return;
    inflight = true;
    try {
      paint(await api(`/api/hook-activity?horizon_h=${HORIZON_H}&since_h=${SINCE_H}`));
    } catch {
      // a reading of the stream is never a reason for this page to fail
      if (!fires.firstChild) fires.replaceChildren(el("div", { class: "faint small" },
        "the hook stream could not be read"));
    } finally {
      inflight = false;
    }
  }

  const onBus = (e) => {
    if (e?.detail?.event === "run_finished") load().catch(() => {});
  };

  return {
    node,
    start() {
      if (started) return load();
      started = true;
      window.addEventListener("rsched-bus", onBus);
      timer = setInterval(() => load().catch(() => {}), REFRESH_MS);
      return load();
    },
    dispose() {
      disposed = true;
      window.removeEventListener("rsched-bus", onBus);
      clearInterval(timer);
    },
  };
}
