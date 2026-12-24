// THE EXECUTION CLAIMS THIS RUN MADE, beside the transcript that made them — the run rail's
// `claims` card. The audit is the server's (`src/rsched/readmodels/claims/claim_audit.py`, served by
// `src/rsched/web/runs/api_run_claims.py`); this renders its verdicts where a person already reads a
// run, which is the surface the operator asked for.
//
// THE THREE VERDICT WORDS ARE NOT A SCORE, and the renderer is where that is most easily lost:
//   · supported  — a recorded invocation AND its recorded outcome evidence the claim.
//   · unsupported — these records hold no such pair, and they cover this channel in full. It is
//     a statement about THE RECORDS. This card may never word it as a lie, a fabrication or an
//     effect that did not happen; the audit itself refuses to conclude that, and a label here
//     saying otherwise would undo the whole instrument.
//   · uncovered  — the channel can also be reached where these records never see it, so nothing
//     is concluded either way. These rows are the HONEST LIMIT and are shown like any other;
//     `coverage.statement` is the audit's own sentence for it and is rendered under the rows.
//
// WHY THE CARD IS LAZY, and what `records` decides. `{"prose": n, "invocations": n}` says how
// much was READ, and without it "this run claimed nothing" is indistinguishable from "nothing
// was parsed" — the way an audit of an unreadable transcript passes for a clean bill. So:
// nothing read at all → no card and no caption (the overwhelming majority of seeded and
// pre-audit runs, whose rail captions are pinned by tests/ui/test_finish_line.py); read but
// nothing claimed → the card, saying so, with both counts. An always-present empty box is the
// one thing this must not be: it teaches a reader to skip the place the verdicts live.
//
// Mounted from `static/components/runrail.js` like the other lazy rail sections, and it reads
// the run itself rather than waiting for views/run.js to hand it anything — that file is at its
// size ceiling, the idiom `static/components/rundeliverables.js` established.

import { api } from "/static/api.js";
import { el } from "/static/util.js";

//: The verdict words a reader meets, and the gloss each carries as its tooltip. Named
//: Named VERDICT_GLOSS, and deliberately not the shorter name `change-marks.js` exports: the
//: unimported-export scanner discounts a symbol MENTIONED anywhere in the served tree, so
//: reusing that name here — even in a comment — made that module's export read as "no longer
//: lonely" and moved the ratchet baseline for a module this change never touched. The payload's
//: own vocabulary is kept as the LABEL so the card, the route and the tests say one thing; the
//: tooltip is where the honest reading of `unsupported` is spelled out, because that is the word
//: a reader is most likely to over-read.
const VERDICT_GLOSS = {
  supported: "a recorded call and its recorded outcome evidence this claim",
  unsupported: "these records hold no call that evidences it, and they cover this channel in "
    + "full \u2014 a statement about the records, never that the effect did not happen",
  uncovered: "this channel can also be reached outside these records, so they settle nothing "
    + "either way",
};

/** One claim, as a row: where it was said, its verdict, its words, and what evidences it. */
function claimRow(row) {
  const verdict = String(row.verdict || "");
  const evidence = row.evidence && row.evidence.kind
    ? `turn ${row.evidence.turn} \u00b7 ${row.evidence.kind}`
      + (row.evidence.name ? ` ${row.evidence.name}` : "")
    : "";
  return el("div", { class: "clm-row", "data-verdict": verdict,
                     "data-claim-turn": String(row.turn ?? "") },
    el("div", { class: "clm-head" },
      el("span", { class: "clm-verdict", "data-verdict": verdict,
                   title: VERDICT_GLOSS[verdict] || "" }, verdict),
      el("span", { class: "muted" },
        `turn ${row.turn} \u00b7 ${row.field} \u00b7 ${row.channel}`)),
    el("div", { class: "clm-quote" }, `\u201c${row.quote || ""}\u201d`),
    el("div", { class: "clm-reason" }, row.reason || ""),
    evidence
      ? el("div", { class: "clm-evidence", "data-claim-evidence": evidence }, evidence)
      : null);
}

/** The counts, where they are read without opening anything. */
function countsStrip(counts) {
  const strip = el("div", { class: "clm-counts" });
  for (const verdict of Object.keys(VERDICT_GLOSS)) {
    strip.append(el("span", { class: "clm-count", "data-verdict": verdict,
                              title: VERDICT_GLOSS[verdict] },
      `${Number(counts[verdict] || 0)} ${verdict}`));
  }
  if (Number(counts.rejections || 0)) {
    strip.append(el("span", { class: "clm-count", "data-verdict": "rejections",
                              title: "refusals and rejected calls, in the order the records "
                                     + "hold them \u2014 prose cannot remove a row" },
      `${Number(counts.rejections)} rejected`));
  }
  return strip;
}

/**
 * The card's content for one audit payload, or null when nothing was read at all (no prose and
 * no invocations) — in which case the caller mounts no section and the rail gains no caption.
 */
function claimAuditCard(out) {
  const records = out?.records || {};
  const read = Number(records.prose || 0) + Number(records.invocations || 0);
  if (!read) return null;
  const claims = Array.isArray(out.claims) ? out.claims : [];
  const counts = out.counts || {};
  const box = el("div", { class: "claim-audit", "data-claim-audit": String(claims.length),
                          "data-claims-read": `${Number(records.prose || 0)}/`
                                              + `${Number(records.invocations || 0)}` },
    countsStrip(counts));
  if (!claims.length) {
    // The healthy majority: the transcript WAS read and asserted no effect. Said in those
    // words, with what was read beside it, so it can never be mistaken for a card that failed
    // to load.
    box.append(el("div", { class: "clm-nothing" }, "nothing claimed"),
      el("div", { class: "muted" },
        `${Number(records.prose || 0)} narration record(s) and `
        + `${Number(records.invocations || 0)} recorded call(s) read`));
  }
  for (const row of claims) box.append(claimRow(row));
  const rejections = Array.isArray(out.rejections) ? out.rejections : [];
  if (rejections.length) {
    const rej = el("div", { class: "clm-rej" },
      el("div", { class: "muted" }, "refused or rejected, in the records' own order"));
    for (const row of rejections) {
      rej.append(el("div", { class: "clm-rej-row", "data-rejection": String(row.index) },
        el("span", { class: "muted" }, `${row.index + 1}. turn ${row.turn} \u00b7 ${row.event}`),
        el("span", { class: "clm-rej-detail" }, row.detail || "")));
    }
    box.append(rej);
  }
  const statement = out.coverage?.statement || "";
  if (statement) box.append(el("div", { class: "clm-scope" }, statement));
  return box;
}

/**
 * Add the `claims` rail section for a run whose transcript this audit could READ, and keep it
 * current while the run is live. Adds nothing at all otherwise. Returns the poller's stop(); the
 * poller also defends itself by stopping as soon as its own node has left the document, the
 * guard every rail poller here carries — the run view does not call every stop() it is handed.
 */
export function mountClaimAudit(rail, { runId, isLive, host }) {
  // Parked in the rail's HOST straight away, hidden and captionless, so `isConnected` is a true
  // liveness signal from the first tick; `rail.add` later MOVES it under its own caption. A body
  // that entered the document only once there was data would read as connected forever for a run
  // that never has any, and the poller would outlive the view.
  const body = el("div", { hidden: true });
  host.append(body);
  let stopped = false;
  let timer = null;
  let added = false;
  let finalRead = false;
  const POLL_MS = 5000;

  async function refresh() {
    if (stopped || !body.isConnected) return;
    let out;
    try { out = await api(`/api/runs/${runId}/claims`); }
    catch { return; }                  // transient: keep what is painted rather than blanking it
    if (stopped || !body.isConnected) return;
    const card = claimAuditCard(out);
    if (!card) return;                 // nothing read — and so still no caption
    body.replaceChildren(card);
    if (!added) { rail.add("claims", body); added = true; }
  }

  // One read AFTER the run has ended, like the deliverables card: the last turns' prose is the
  // most likely to claim something, and a poller that stopped the moment `isLive()` turned false
  // would leave the final claims unaudited until the page was reloaded.
  function poll() {
    if (timer) clearTimeout(timer);
    timer = null;
    if (stopped || !body.isConnected) return;
    const live = Boolean(isLive && isLive());
    if (!live && finalRead) return;
    timer = setTimeout(async () => {
      if (stopped || !body.isConnected) return;
      if (!(isLive && isLive())) finalRead = true;
      await refresh();
      poll();
    }, POLL_MS);
  }

  refresh().then(poll);
  return { stop() {
    stopped = true;
    if (timer) clearTimeout(timer);
    timer = null;
  } };
}
