// The rail's CLAIMS section: each effect this run's prose claims, with the verdict of the server's
// audit against the run's own records (`src/rsched/readmodels/claims/audit.py`).
//
// The verdicts are statements about THE RECORDS, not a score: `unsupported` says no recorded call
// evidences the claim, never that the effect did not happen, and `uncovered` that the records cannot
// settle it. Nothing here may word either as a lie.
//
// A transcript the audit could read nothing from gets no section; one that was read and claims nothing
// says so, with what was read — or the two would look alike.

import { api } from "/static/data/api.js";
import { pollWhileLive } from "/static/lib/poll.js";
import { el } from "/static/lib/util.js";

const POLL_MS = 5000;

//: the audit's own words, each with the reading a person is to take from it
const VERDICT_GLOSS = {
  supported: "a recorded call and its recorded outcome evidence this claim",
  unsupported: "these records hold no call that evidences it, and they cover this channel in "
    + "full — a statement about the records, never that the effect did not happen",
  uncovered: "this channel can also be reached outside these records, so they settle nothing "
    + "either way",
};

function evidenceText(evidence) {
  if (!evidence?.kind) return "";
  return `turn ${evidence.turn} · ${evidence.kind}${evidence.name ? ` ${evidence.name}` : ""}`;
}

/** One claim: its verdict, where it was said, its words, and what evidences it. */
function claimRow(claim) {
  const verdict = String(claim.verdict || "");
  const evidence = evidenceText(claim.evidence);
  return el("div", { class: "clm-row", "data-verdict": verdict,
                     "data-claim-turn": String(claim.turn ?? "") },
    el("div", { class: "clm-head" },
      el("span", { class: "clm-verdict", "data-verdict": verdict,
                   title: VERDICT_GLOSS[verdict] || "" }, verdict),
      el("span", { class: "muted" }, `turn ${claim.turn} · ${claim.field} · ${claim.channel}`)),
    el("div", { class: "clm-quote" }, `“${claim.quote || ""}”`),
    el("div", { class: "clm-reason" }, claim.reason || ""),
    evidence
      ? el("div", { class: "clm-evidence", "data-claim-evidence": evidence }, evidence)
      : null);
}

function countsStrip(counts) {
  const count = (verdict, n, word, title) =>
    el("span", { class: "clm-count", "data-verdict": verdict, title }, `${n} ${word}`);
  const rejected = Number(counts.rejections || 0);
  return el("div", { class: "clm-counts" },
    Object.entries(VERDICT_GLOSS).map(([verdict, gloss]) =>
      count(verdict, Number(counts[verdict] || 0), verdict, gloss)),
    rejected ? count("rejections", rejected, "rejected",
      "refusals and rejected calls, in the order the records hold them — prose cannot remove a row")
      : null);
}

function rejectionList(rejections) {
  return el("div", { class: "clm-rej" },
    el("div", { class: "muted" }, "refused or rejected, in the records' own order"),
    rejections.map((r) => el("div", { class: "clm-rej-row", "data-rejection": String(r.index) },
      el("span", { class: "muted" }, `${r.index + 1}. turn ${r.turn} · ${r.event}`),
      el("span", { class: "clm-rej-detail" }, r.detail || ""))));
}

/** The section's content for one audit, or null when the audit had nothing to read. */
function claimAuditCard({ records, claims, counts, rejections, coverage }) {
  const prose = Number(records?.prose || 0), calls = Number(records?.invocations || 0);
  if (!prose && !calls) return null;
  const said = claims || [], refused = rejections || [];
  return el("div", { class: "claim-audit", "data-claim-audit": String(said.length),
                     "data-claims-read": `${prose}/${calls}` },
    countsStrip(counts || {}),
    said.length ? said.map(claimRow) : [
      el("div", { class: "clm-nothing" }, "nothing claimed"),
      el("div", { class: "muted" }, `${prose} narration record(s) and ${calls} recorded call(s) read`)],
    refused.length ? rejectionList(refused) : null,
    coverage?.statement ? el("div", { class: "clm-scope" }, coverage.statement) : null);
}

/** Add the section once the audit has read something, and keep it current: while the run is live, and
 *  once more after it ended, whose last turns are the likeliest to claim something. */
export function mountClaimAudit(rail, { runId, isLive, host }) {
  // Parked in the rail's host, hidden, until there is data (`rail.add` moves it under its caption):
  // a body outside the document would leave the poller nothing to tell it the page is gone.
  const body = el("div", { hidden: true });
  host.append(body);
  let added = false;
  return pollWhileLive(body, async (mayPaint) => {
    const audit = await api(`/api/runs/${runId}/claims`);
    const card = mayPaint() && claimAuditCard(audit);
    if (!card) return;
    body.replaceChildren(card);
    if (!added) rail.add("claims", body);
    added = true;
  }, { isLive, everyMs: POLL_MS, wantsLast: () => true });
}
