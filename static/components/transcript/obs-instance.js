// What the results of the actions that reach BEYOND the run's own directory say: the shared library's
// rules and utils, other routines and lanes, reports and one-shots.
//
// Payload in, string out; obs-text.js words every other kind and the refusals all kinds share. A
// proposal that was queued and a draft are said as such: neither changed anything yet.

import { fmtAbs, plural } from "/static/lib/format.js";

const list = (values, none = "none") => (values || []).join(", ") || none;

/** A library change waiting for the operator, or null when it waits for nobody. */
function approvalText(o) {
  if (!o.pending_approval) return null;
  return o.dialog ? `${o.kind} "${o.name}": the user replied without deciding: ${o.user_message}`
    : `${o.kind} "${o.name}": awaiting user approval`;
}

function declinedText(o) {
  const why = o.reason || (o.answer ? `the user answered "${o.answer}"` : "");
  return `${o.kind} "${o.name}": declined${why ? ` — ${why}` : ""}`;
}

export function writeUtilText(o) {
  const waiting = approvalText(o);
  if (waiting) return waiting;
  if (o.declined) return declinedText(o);
  if (o.edit_failed || o.read_failed) return `write_util "${o.name}": NOT applied — ${o.reason || ""}`;
  if (o.header_ok === false) {
    return `write_util "${o.name}": NOT saved — its header breaks the rules\n${(o.problems || []).join("\n")}`;
  }
  return o.selftest_ok ? `write_util "${o.name}": selftest passed, committed`
    : `write_util "${o.name}": selftest FAILED\n${o.output || ""}`;
}

export function removeUtilText(o) {
  const waiting = approvalText(o);
  if (waiting) return waiting;
  if (o.declined) return declinedText(o);
  if (o.missing) return `remove_util "${o.name}": no such util`;
  if (o.callers) return `remove_util "${o.name}" REFUSED: still called by ${list(o.callers)}`;
  return `util "${o.name}" removed from the library`;
}

export function readRuleText(o) {
  if (o.rules) {
    return `rule catalog — ${plural(o.rules.length, "rule")}\n`
      + o.rules.map((r) => `${r.slug}${r.held ? " (bound here)" : ""}: ${r.summary}`).join("\n");
  }
  if (o.missing) return `rule "${o.name}" does not exist (available: ${list(o.available)})`;
  return `rule "${o.name}" (${plural(o.lines ?? 0, "line")}), `
    + `${o.held ? "bound here" : "read for this run only"}\n\n${o.content || ""}`;
}

export function writeRuleText(o) {
  const waiting = approvalText(o);
  if (waiting) return waiting;
  if (o.written) {
    return `rule "${o.name}" ${o.created ? "authored" : "revised"}, committed — binds `
      + list(o.holders, "no routine yet");
  }
  if (o.lint_ok === false) {
    return `rule "${o.name}" unchanged — the linter refused the text\n${(o.problems || []).join("\n")}`;
  }
  if (o.declined) return declinedText(o);
  return `rule "${o.name}" unchanged — ${o.reason || "the edit could not be resolved"}`;
}

/** A target slug naming no routine, with the close matches; null for a target that was found. */
function unknownTargetText(o) {
  if (!o.unknown_target) return null;
  return `${o.kind} REFUSED: no routine "${o.target}"`
    + ((o.suggestions || []).length ? ` (close matches: ${list(o.suggestions)})` : "");
}

export function scheduleRunText(o) {
  const unknown = unknownTargetText(o);
  if (unknown) return unknown;
  if (o.bad_fire_at) return `one-shot for ${o.target} REFUSED: ${o.bad_fire_at}`;
  if (o.cancelled != null) {
    return `${plural(o.cancelled, "one-shot")} of ${o.target} cancelled${o.id ? ` (${o.id})` : ""}`;
  }
  return `one-shot ${o.armed} armed: ${o.target} runs once at ${fmtAbs(o.fire_at)}`;
}

/** Why a report was not filed, or null for one that was not refused. */
function reportRefusal(o) {
  if (o.self_target) return "a routine cannot address a report to itself";
  if (o.target_unreachable) return `${o.target} is ${o.state} (${o.because}), so nothing would read it`;
  if (o.thread_cap) {
    return `${plural(o.open_to_target?.length ?? 0, "report")} to ${o.target} already open `
      + `(${list(o.open_to_target)}), the limit is ${o.thread_cap}`;
  }
  if (o.unusable) {
    return `it cannot take over ${o.unusable.map((u) => [u].flat().join(" ")).join("; ")}`;
  }
  if (o.undeliverable_disposal) {
    const rows = [...(o.elsewhere || []).map(([id, owner]) => `${id} (${owner || "owner unknown"})`),
                  ...(o.unrouted || []).map((id) => `${id} (still in triage)`)];
    return `it disposes of rows that were not delivered to this routine: ${list(rows)}`;
  }
  return null;
}

/** A report's fate. One sent within the run tree is a message to that run: it has no number and no row
 *  in the ledger, and is never said to be filed. */
export function reportText(o) {
  if (o.runtree) {
    if (o.delivered) return `message sent to ${o.addressee || o.target} — read at its next turn`;
    return `message to ${o.target} NOT sent: ${o.refused || "it could not be written"}`;
  }
  const refused = reportRefusal(o);
  if (refused) return `report REFUSED: ${refused}`;
  const unknown = unknownTargetText(o);
  if (unknown) return unknown;
  if (!o.filed) return "report NOT filed: the reports log could not be written";
  // `starts_no_run`: the target reads its inbox, but nothing starts a run of it, so naming a
  // next scheduled run here would be the same false claim the observation stopped making.
  const read = o.starts_no_run
    ? `for ${o.target} — but nothing starts a run of it (${o.why}), so it is read only when someone runs it by hand`
    : `for ${o.target} — read at its next scheduled run`;
  return [`report ${o.id} "${o.title}" filed `
      + (o.target ? read : "for triage"),
    o.supersedes ? `takes over ${list(o.supersedes)}` : "",
    o.settles ? `settles ${list(o.settles)}` : "",
    o.decision_qid ? `its options wait on you as decision ${o.decision_qid}` : "",
    o.closes_dropped ? "its `closes` was dropped: it names no row to close" : "",
    o.claimed_not_disposed
      ? `its text says it closes ${list(o.claimed_not_disposed)}, but no field does: still open` : "",
    o.detail_truncated ? `${o.detail_truncated} characters did not reach the reader; the ledger keeps them` : "",
  ].filter(Boolean).join("\n");
}

const queuedText = (o, what) => `${what} queued as a proposal (${o.id}) — nothing changes until you accept it`;

export function createRoutineText(o) {
  if (o.queued) {
    return o.revises ? `${queuedText(o, `recipe revision of ${o.slug}`)}\n${(o.lines || []).join("\n")}`
      : queuedText(o, o.proposal || `routine ${o.slug || ""}`.trim());
  }
  if (o.already_exists) return `routine "${o.slug}" already exists — nothing created`;
  if (o.draft) {
    return `draft of routine "${o.slug}" ${o.updated ? "updated" : "stored"} — nothing created yet`
      + (o.held ? `\nheld: ${o.held}` : "") + (o.instruction_preview ? `\n${o.instruction_preview}` : "");
  }
  return `routine "${o.slug}" created from workflow ${o.workflow}`
    + ((o.proposed || []).length ? `\nsettings proposed on its page: ${list(o.proposed)}` : "");
}

function laneLine(lane) {
  const members = (lane.members || []).map((m) => m.slug ?? m).join(" → ") || "no members";
  return `"${lane.name}" (${lane.id}${lane.cron ? `, ${lane.cron}` : ""}${lane.paused ? ", paused" : ""}): ${members}`;
}

export function manageLaneText(o) {
  if (o.queued) return queuedText(o, o.proposal || "lane change");
  if (o.verb === "list") {
    return `${plural((o.lanes || []).length, "lane")}\n${(o.lanes || []).map(laneLine).join("\n")}`.trimEnd();
  }
  if (o.verb === "set-default") return `a lane goes on after a failure by default: ${o.default_on_failure}`;
  if (o.verb === "delete") return `lane ${o.deleted} deleted`;
  if (o.verb === "run") return `lane ${o.lane_id} fires now: ${plural((o.members || []).length, "member")}, in order`;
  return `lane ${o.verb === "create" ? "created" : "updated"}: ${laneLine(o.lane || {})}`;
}

/** True for a result that says the engine declined the action: nothing was filed, armed or created. */
export const declinedBeyond = (o) => Boolean(o.unknown_target || o.bad_fire_at || o.already_exists
  || o.self_target || o.target_unreachable || o.thread_cap || o.unusable || o.undeliverable_disposal
  || (o.runtree && o.refused));
