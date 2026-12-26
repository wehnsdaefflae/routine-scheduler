// What an OBSERVATION says, in words, and what it means, as the one word that colours its row.
//
// Payload in, string out; the page around it is turn-box.js's. A row never states what its payload
// does not say — no exit code for a call that never ran, no single question where a batch was filed —
// so an ending the engine can produce has a sentence of its own here.

import { accountingGaps } from "/static/components/transcript/obs-accounting.js";
import { backgroundState, backgroundText, killText } from "/static/components/transcript/obs-background.js";
import { createRoutineText, declinedBeyond, manageLaneText, readRuleText, removeUtilText, reportText,
         scheduleRunText, writeRuleText, writeUtilText } from "/static/components/transcript/obs-instance.js";
import { plural } from "/static/lib/format.js";
import { compressionInfo, fullOutput } from "/static/lib/output-notes.js";

const TIMEOUT_EXIT = 124, USAGE_EXIT = 2;
const HOLDS = ["reminder_hold", "assist_hold", "provenance_hold"];
const COMMANDS = ["util", "script", "shell"];

/** The row's state, or "" for one that is merely a result:
 *    held     the action did NOT run and waits for the run to decide again
 *    refused  the engine declined it, whether the run or a rule wanted it
 *    usage    the CALL was malformed; the repair is in its arguments
 *    timeout  the deadline killed it, so nothing is known about the outcome
 *    error / ok
 *  and a background call's `running`, `lost` and `cancelled` (obs-background.js). */
export function obsState(o) {
  if (!o) return "";
  const background = backgroundState(o);
  if (background) return background;
  if (HOLDS.includes(o.kind)) return "held";
  if (o.kind === "hook_action") return "refused";
  if (o.missing || o.declined || o.rejected || o.callers || o.jail_refused || declinedBeyond(o)) {
    return "refused";
  }
  // A change that carried a script landed, so the row means what the script said about it.
  if (o.then_script) return obsState(o.then_script);
  if (COMMANDS.includes(o.kind)) return exitState(o);
  if (o.selftest_ok === false || o.lint_ok === false || o.error || o.edit_failed) return "error";
  return "";
}

function exitState(o) {
  if (o.exit == null) return "";
  if (o.exit === TIMEOUT_EXIT) return "timeout";
  if (o.exit === USAGE_EXIT) return "usage";
  if (o.exit === 0) return "ok";
  // For a shell command a nonzero exit is often the answer (`grep -q`, `diff`), never a fault by
  // itself.
  return o.kind === "shell" ? "" : "error";
}

const stderrNote = (o) => o.stderr ? `\n[stderr] ${o.stderr}` : "";

function utilText(o) {
  if (o.missing) {
    return `util "${o.target || o.name}" does not exist (available: ${(o.available || []).join(", ")})`;
  }
  if (o.listing != null) return `util catalog\n${o.listing}`;
  if (o.source != null) return `source of "${o.target}"\n${o.source}`;
  return `${o.name} → exit ${o.exit}\n${o.stdout || ""}${stderrNote(o)}`
    + fullOutput(o.full_output) + compressionInfo(o.compression)
    + (o.usage ? `\n[usage] ${o.usage}` : "") + (o.hint ? `\n[hint] ${o.hint}` : "");
}

function shellText(o) {
  return `exit ${o.exit}${o.cwd ? ` (in ${o.cwd})` : ""}\n${o.stdout || ""}${stderrNote(o)}`
    + fullOutput(o.full_output) + compressionInfo(o.compression);
}

/** A call the secret gate stopped before it ran. A pending request names its secrets, as the run's
 *  own ask did; a declined one is counted, as the model is told. */
function secretGateText(o) {
  const declined = o.declined_secrets || [];
  return `${o.name} NOT run — secret exposure `
    + (declined.length ? `declined for ${plural(declined.length, "secret")}`
      : `pending for ${o.pending_secrets.join(", ")}`)
    + (o.dialog ? `\nthe user replied without deciding: ${o.user_message}` : "");
}

/** The script a write or an edit carried, under the change's own line — or why it never ran. */
function thenScriptText(o) {
  if (o.then_script_skipped) return `\n[then_script NOT run] ${o.then_script_skipped}`;
  const s = o.then_script;
  if (!s) return "";
  if (s.pending_secrets || s.declined_secrets) {
    return `\nthen_script ${s.name} NOT run — secret exposure `
      + (s.declined_secrets ? "declined" : `pending for ${s.pending_secrets.join(", ")}`);
  }
  if (s.missing) return `\nthen_script: script "${s.name}" does not exist`;
  if (s.jail_refused) return `\nthen_script ${s.name} NOT run — the jail refused it: ${s.jail_refused}`;
  if (s.exit == null) return `\nthen_script ${s.name} ${s.engine_error ? "FAILED" : "NOT run"}: ${s.error || ""}`;
  return `\nthen_script ${s.name} → exit ${s.exit}\n${s.stdout || ""}${stderrNote(s)}`
    + fullOutput(s.full_output);
}

/** The note comes first here: below a long file nobody would meet it. */
function readFileText(o) {
  const note = elsewhereNote(o).trimStart();
  return (note ? `${note}\n` : "") + readContentText(o);
}

function readContentText(o) {
  if (!o.files) return o.error || o.content || "";
  return o.files.map((f) => f.error ? `--- ${f.path} FAILED: ${f.error}`
    : `--- ${f.path} (${f.directory ? "directory listing, entries" : "lines"} `
      + `${f.start_line}-${f.end_line} of ${f.total_lines}) ---\n${f.content}`).join("\n\n");
}

/** The description a text-only model was given is kept: it is what the run reasoned about. */
function viewImageText(o) {
  return (o.files || []).map((f) => f.error ? `${f.path}: ${f.error}`
    : f.text ? `${f.path}:\n${f.text}` : f.path).join("\n\n") || "no image";
}

const sized = (bytes) => (bytes == null ? "" : ` (${plural(bytes, "byte")})`);

/** A search names its words and what it covered; when no text had all of them it matched any. */
function memorySearchText(o) {
  const any = o.broadened ? ", matching any of the words" : "";
  if (o.grep != null) {
    return `note "${o.name}" searched for "${o.grep}": ${o.total} of ${plural(o.lines, "line")}${any}\n`
      + (o.matches || []).map((m) => `${m.line}: ${m.text}`).join("\n");
  }
  return `past runs searched for "${o.search}": ${plural((o.hits || []).length, "hit")} in `
    + `${plural(o.runs ?? 0, "run")}${any}\n`
    + (o.hits || []).map((h) => `run ${h.run}, turn ${h.turn}: ${h.snippet}`).join("\n");
}

function memoryReadText(o) {
  if (o.search != null || o.grep != null) return memorySearchText(o).trimEnd();
  return o.missing ? `no note "${o.name}" (topics: ${(o.topics || []).join(", ") || "none yet"})`
    : o.content || "";
}

function memoryWriteText(o) {
  return o.deleted ? `note "${o.name}.md" ${o.existed ? "deleted, INDEX updated" : "did not exist"}`
    : `note "${o.name}.md" ${o.created ? "created" : "revised"} (${o.lines} lines), INDEX updated`;
}

function childText(o) {
  if (o.rejected) return `child REJECTED: ${o.reason}`;
  return `child run #${o.n} "${o.label}" started (${o.workflow}) — running `
    + (o.mode === "sequential" ? "sequentially" : "in parallel");
}

function childrenText(o) {
  return (o.rows || []).map((r) =>
    `#${r.n} "${r.label}" [${r.workflow}] ${r.state} · ${r.turns} turns · ${r.elapsed_s}s`)
    .join("\n") || "no child runs";
}

/** A wait ends on a child's finish or on a background call's landing; both are named. */
function waitText(o) {
  const ended = (o.finished || []).map((f) =>
    `#${f.n} "${f.label}" finished (${f.status}, ${f.turns} turns):\n${f.summary}`)
    .concat((o.background_landed || []).map((h) => `background call ${h} landed`));
  return o.error || ended.join("\n\n")
    || (o.timed_out ? "wait timed out"
      : o.interrupted_by_user ? "wait paused — a user message arrived" : "nothing new finished");
}

/** A batch files one decision per question, so its row counts them. `blocking` is the CLASS of a
 *  filed question (work cannot proceed without the answer), not the ask's `mode`: a batch is always
 *  deferred and suspends nothing. */
function askUserText(o) {
  if (o.dialog) return `dialog reply (question stays open): ${o.user_message}`;
  if (o.answered) return `answered: ${o.answer}`;
  if (o.batch) return `${o.count} questions filed as one batch (${o.blocking || 0} blocking)`;
  return o.timed_out ? "timed out → deferred" : "filed as deferred";
}

// Neither hold promises that a re-emit RUNS: each layer releases only its own hold, so the action
// one of them let through can still be held by the other.
function reminderHoldText(o) {
  return `HELD — "${o.action}" did NOT run. It matches a consequence reminder:\n`
    + (o.reminders || []).map((r) => `· [${r.id} · ${r.scope}] ${r.description}`).join("\n")
    + "\nEmitting the same action again is not held by this caution again (it holds every "
    + "other or later action it matches — per reply, in a conversation); a general rule whose "
    + "moment is the same action is a separate hold and may still fire once.";
}

function assistHoldText(o) {
  return `HELD — "${o.action}" did NOT run. A general rule this routine practises `
    + "governs this moment:\n"
    + (o.lines || []).map((l) => `· ${l}`).join("\n")
    + "\nEmitting the same action again is not held by this RULE again (one hold per action "
    + "string per run — per reply, in a conversation); a consequence reminder matching the "
    + "same action is a separate hold and may still fire once.";
}

function provenanceHoldText(o) {
  const came = o.ingested || {};
  return `HELD — "${o.action}" did NOT run. It is the first action sent outward since `
    + `${(came.sources || []).join(", ") || "outside"} content entered the run `
    + `(${came.util || "?"}, turn ${came.turn ?? "?"}); emitting it again runs it.`;
}

/** Why a finish was handed back. Each cause is named for what it was: a finish deferred for its
 *  accounting is not a made-up completion. */
function finishText(o) {
  if (!o.rejected) return null;
  if (o.pending_user_input) {
    return "finish DEFERRED — a user message arrived mid-finish; it is delivered instead";
  }
  if (o.accounting) {
    return "finish DEFERRED — the accounting "
      + `${(o.accounting.absent || []).length ? "was absent" : "is incomplete"}: `
      + accountingGaps(o.accounting);
  }
  if (o.assist) {
    return "finish DEFERRED — a general rule this routine practises governs the ending itself";
  }
  if (o.unbacked_claims) {
    return `finish REJECTED — the summary claims ${o.unbacked_claims.join(", ")}, `
      + "which this run never did";
  }
  if (o.claims_unsupported) {
    return "finish DEFERRED — the run's own transcript does not support the \"met\" claim on "
      + o.claims_unsupported.join(", ");
  }
  return "finish REJECTED — no action had been executed yet (fabrication guard)";
}

function detachText(o) {
  if (o.rejected) return `detach REFUSED: ${o.reason}`;
  return `background task "${o.label}" started as ${o.taskid} (${o.workflow}) — its result arrives here`;
}

function listModelsText(o) {
  const bound = Object.entries(o.roles || {})
    .map(([role, m]) => `${role}: ${m ? m.catalog || m.error || "?" : "off"}`);
  return [`${plural((o.models || []).length, "model")} in the catalog`, ...bound,
    ...(o.models || []).map((m) => `${m.name}${m.error ? ` — ${m.error}` : ""}`)].join("\n");
}

/** Where a relative path really led, when that was not the working directory. */
export function elsewhereNote(o) {
  const where = [o.resolved_path, o.resolved_src, o.resolved_dst].filter(Boolean);
  return where.length ? `\nresolved outside the working directory: ${where.join(" → ")}` : "";
}

/** What the engine set aside before the action's own words apply: refused, raised, or not run. Null
 *  for a result. A command the jail refused carries the launcher's exit code, never its own; one whose
 *  handler raised may have run. A kind that words its own error in place (a read, a write) keeps doing
 *  so. */
function unexecutedText(o) {
  const what = [o.kind, o.src ? `${o.src} → ${o.dst}` : o.path || o.name || o.slug].filter(Boolean).join(" ");
  if (o.rejected && o.reason && !OWN_REFUSAL.includes(o.kind)) return `${what} REFUSED: ${o.reason}`;
  if (o.jail_refused) return `${what} NOT run — the jail refused it: ${o.jail_refused}`;
  if (!o.error || o.exit != null || OWN_ERROR.includes(o.kind)) return null;
  const notRun = o.root_check || (COMMANDS.includes(o.kind) && !o.engine_error);
  return `${what} ${notRun ? "NOT run" : "FAILED"}: ${o.error}`;
}

const OWN_REFUSAL = ["child", "detach", "finish"];
const OWN_ERROR = ["read_file", "write_file", "edit_file", "kill", "wait", "llm", "hook_action"];

// The words per observation kind. A function answering null has none for that payload.
const KIND_TEXT = {
  util: utilText,
  script: (o) => o.missing
    ? `script "${o.name}" does not exist (available: ${(o.available || []).join(", ") || "none"})` : utilText(o),
  shell: shellText,
  write_util: writeUtilText,
  read_file: readFileText,
  view_image: viewImageText,
  write_file: (o) => (o.error || `wrote ${o.bytes} bytes → ${o.path}`) + elsewhereNote(o)
    + thenScriptText(o),
  edit_file: (o) => (o.error || `replaced ${o.replacements} occurrence(s) in ${o.path}`)
    + elsewhereNote(o) + thenScriptText(o),
  delete: (o) => `deleted ${o.type === "dir" ? "directory " : ""}${o.path}${sized(o.bytes_freed)}`
    + elsewhereNote(o),
  move: (o) => `moved ${o.src} → ${o.dst}${sized(o.bytes_moved)}` + elsewhereNote(o),
  mkdir: (o) => `directory ${o.path} ${o.created ? "created" : "was already there"}`
    + elsewhereNote(o),
  memory_read: memoryReadText,
  memory_write: memoryWriteText,
  read_rule: readRuleText,
  write_rule: writeRuleText,
  remove_util: removeUtilText,
  child: childText,
  detach: detachText,
  children: childrenText,
  kill: killText,
  wait: waitText,
  schedule_run: scheduleRunText,
  create_routine: createRoutineText,
  manage_lane: manageLaneText,
  report: reportText,
  // the engine's own sentence: what the job or the goal list is now
  job: (o) => o.message || "",
  goal: (o) => o.message || "",
  list_models: listModelsText,
  do_nothing: (o) => `nothing was done, on purpose: ${o.reasoning || "no reason given"}`,
  outcome_unknown: (o) => `outcome UNKNOWN — the process ended while this ${o.action_kind || "action"} `
    + "was running, so it may or may not have taken effect",
  ask_user: askUserText,
  reminder_hold: reminderHoldText,
  assist_hold: assistHoldText,
  provenance_hold: provenanceHoldText,
  // a rule's action the engine did not perform: the strip beside it names the action
  hook_action: (o) => `not performed — ${o.error || "no reason recorded"}`,
  finish: finishText,
  llm: (o) => o.error || o.reply || "",   // a retired kind archived transcripts still hold
};

/** A result in the words of its kind. A kind without any shows its payload as JSON — a fallback, never
 *  a place to leave a new kind. */
function resultText(o) {
  // Before the per-kind words: a call the gate stopped has no exit code.
  if ((o.kind === "util" || o.kind === "script") && (o.pending_secrets || o.declined_secrets)) {
    return secretGateText(o);
  }
  const unexecuted = unexecutedText(o);
  if (unexecuted) return unexecuted;
  const words = Object.hasOwn(KIND_TEXT, o.kind) ? KIND_TEXT[o.kind](o) : null;
  return words ?? JSON.stringify(o, null, 1);
}

/** Everything an observation's row says: how a background call ended, or the result itself. */
export function observationText(o) {
  return backgroundText(o, resultText) ?? resultText(o);
}
