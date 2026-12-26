// One TURN of a transcript: the box of an `assistant_action` (narration, side fields, the action and
// what served it, its JSON) and the rows its `observation` adds to it.

import { actionTime } from "/static/components/transcript/action-time.js";
import { ruleLink, utilLink } from "/static/components/transcript/concept-links.js";
import { ruleFireStrip, sideFieldRows } from "/static/components/transcript/concept-rows.js";
import { imageAnswer, imageLinks } from "/static/components/transcript/obs-image.js";
import { obsState, observationText } from "/static/components/transcript/obs-text.js";
import { rowTools } from "/static/components/transcript/row-tools.js";
import { highlightJson } from "/static/components/ui/code.js";
import { md, mdInline } from "/static/components/ui/prose.js";
import { fmtTime, fmtTokens } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

// The field that identifies an action of each kind: the console's copy of core/actionkinds.py
// BRIEF_FIELD, held to it by tests/console/test_brief_field_mirror.py, plus the retired kinds archived
// transcripts hold. A kind missing here shows an EMPTY brief.
const BRIEF_FIELD = { util: "name", websearch: "args", code_search: "args", write_util: "name",
  remove_util: "name", read_file: "path", view_image: "path", script: "name", shell: "command",
  write_file: "path", delete: "path", move: "src", mkdir: "path", edit_file: "path",
  memory_read: "name", memory_write: "name", read_rule: "name", write_rule: "name", llm: "prompt",
  decide: "question", child: "label", detach: "label", schedule_run: "target",
  create_routine: "target", manage_lane: "verb", job: "id", goal: "id", kill: "n", wait: "n",
  ask_user: "question", report: "title", finish: "status" };

const BRIEF_CHARS = 200, SUMMARY_CHARS = 120;

const argsText = (a) => Array.isArray(a.args) && a.args.length ? ` ${a.args.join(" ")}` : "";
// A util call without arguments says so: a forgotten `args` must show at a glance.
const NO_ARGS = "  (no args)";

/** What an action did, in one line of plain text. */
function briefOf(a) {
  let brief;
  if (a.kind === "util") brief = `${a.name ?? ""}${argsText(a) || NO_ARGS}`;
  else if (a.kind === "read_file" && Array.isArray(a.paths)) brief = a.paths.join(", ");
  else if (a.kind === "kill" && a.handle) return `handle=${a.handle}`;   // a background call has no `n`
  else brief = String(a[BRIEF_FIELD[a.kind]] ?? "");
  return brief.slice(0, BRIEF_CHARS);
}

/** The brief as the action row shows it: the util or rule it names linked, the images it opened shown. */
function briefNode(a, brief, { fileUrl, blobs }) {
  if (a.kind === "view_image") return imageLinks(a, fileUrl, blobs, brief);
  if (a.kind === "util" && a.name) {
    return el("span", { class: "muted" }, utilLink(a.name),
      argsText(a).slice(0, BRIEF_CHARS + 1) || NO_ARGS);
  }
  // `list` is the rule catalog, not a rule.
  if ((a.kind === "read_rule" || a.kind === "write_rule") && a.name && a.name !== "list") {
    return el("span", { class: "muted" }, ruleLink(a.name));
  }
  return el("span", { class: "muted" }, brief);
}

/** What served the turn, then what it cost; null for a turn with no usage. The model is the one the
 *  engine stamped on the turn, never one derived from today's config; an older turn has no stamp and
 *  shows its cost alone. */
function turnUsage(usage) {
  if (!usage) return null;
  const served = usage.model && (usage.role ? `${usage.role} → ${usage.model}` : String(usage.model));
  return el("span", { class: "muted turn-usage", style: "margin-left:auto",
                      title: usage.provider ? `served by ${usage.provider}` : "" },
    served ? el("span", { class: "turn-model" }, served) : null,
    served ? " · " : null,
    fmtTokens(usage));
}

/** The box of one `assistant_action`, as `{ node, clock }`; the clock runs until the caller stops it.
 *  `opts` are the transcript's, with its `blobs`; `referBtn(label, snippet)` builds the "refer to"
 *  button, or null. */
export function turnBox(ev, opts, referBtn) {
  const a = ev.payload;
  const turn = ev.turn ?? "?";
  const brief = briefOf(a);
  const node = el("div", { class: "turn", "data-turn": ev.turn ?? null },
    el("div", { class: "say" },
      el("div", { class: "turnmeta" },
        // `· n` numbers an action chained in the same reply
        el("span", { class: "n" }, `turn ${turn}${ev.chained ? ` · ${ev.chained}` : ""}`),
        ev.ts ? el("span", { class: "ts", title: ev.ts }, fmtTime(ev.ts)) : null),
      el("span", { class: "saytext" }, mdInline(a.say || ""))),
    sideFieldRows(a, opts.slug),
    el("div", { class: "act" },
      el("span", {}, a.kind), briefNode(a, brief, opts), turnUsage(ev.usage)),
    el("details", { class: "raw" }, el("summary", {}, "action json"),
      el("pre", { class: "hl-json" }, highlightJson(JSON.stringify(a, null, 1)))),
    referBtn(`turn ${turn} (${a.kind}${a.kind === "util" && a.name ? ` ${a.name}` : ""})`,
      a.say || brief));
  const clock = actionTime(ev, opts.isLive, opts.cancelAction);
  node.append(...rowTools(ev, a, node, opts, brief), clock.node);
  return { node, clock };
}

// A result is folded, its first line in the summary, so a one-line result reads without opening it.
// Prose a model wrote is rendered; program output stays literal.
function resultFold(o) {
  const text = observationText(o);
  const state = obsState(o);
  const prose = (o.kind === "llm" && !o.error)
    || (["memory_read", "read_rule"].includes(o.kind) && Boolean(o.content));
  const firstLine = (text.split("\n")[0] || "").slice(0, SUMMARY_CHARS);
  return el("details", { class: `obs-collapse${state ? ` obs-${state}` : ""}` },
    el("summary", {}, `result — ${firstLine}${text.length > firstLine.length ? " …" : ""}`),
    prose ? md(text, "obs md") : el("div", { class: "obs" }, text));
}

/** The rows an `observation` adds to its turn. A rule that fired and the pointer to an image's reading
 *  stand OUTSIDE the fold, where they are seen without opening it. */
export function observationRows(ev) {
  const o = ev.payload;
  return [ruleFireStrip(o), resultFold(o), o.kind === "view_image" ? imageAnswer(o, ev) : null]
    .filter(Boolean);
}
