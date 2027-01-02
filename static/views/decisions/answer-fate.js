// What became of a decision that is no longer a question: the chips of its receipt, and the acts
// it may still need — an answer no run will read, a config change nobody ruled on.

import { act, chip, el } from "/static/lib/util.js";
import { proofState, unapplied, undelivered } from "/static/components/decisions/taxonomy.js";
import { postAct } from "/static/views/decisions/question-act.js";

//: The decision value a refusal carries (rsched/messages/decline.py).
const DECLINED = "declined";

/** The chips and controls of a disposed card, its verdict first. A withdrawn card has that one
 *  chip only: nobody answered it, and every other one describes an answer. */
export function fateChips(q) {
  if (q.withdrawn) return [withdrawnChip(q)];
  return [answerChip(q), proofChip(q), pickupChip(q), ...deliverControls(q), ...patchControls(q)]
    .filter(Boolean);
}

/** What the answer was. A refusal says so in red: read as an ordinary answer it would mislead. */
function answerChip(q) {
  if (q.decision === DECLINED) return chip(`declined${q.reason ? `: ${q.reason}` : ""}`, "failed");
  const via = q.answer_source && q.answer_source !== "web" ? ` via ${q.answer_source}` : "";
  const fate = q.settled_by === "operator" ? "settled unread" : q.settled ? "acted on"
    : q.ran_now ? "run started" : "queued";
  return chip(`answered${via}, ${fate}`, "ok");
}

/** Who took the card back and why; a replaced one names the card that is live now. */
function withdrawnChip(q) {
  const fold = q.superseded_by || {};
  const why = (fold.reason || q.retracted?.reason || "").trim();
  const label = fold.by
    ? `superseded by ${fold.by} — the routine that asked replaced this card`
    : "retracted by the routine that asked";
  return chip(`${label}${why ? `: ${why}` : ""}`, "partial");
}

/** Whether the authorized work has shown up. Only its absence is loud; a proof that arrived needs
 *  no chip, because the card has then left for the settled ones. */
function proofChip(q) {
  const state = proofState(q);
  if (state === "negative") {
    return chip("proof absent — the work was authorized and has not shown up", "failed");
  }
  if (state === "self_attested") {
    // Not proof and not a promise still owed: nothing here can run this check, so the routine's
    // own word is all there will ever be. Said plainly rather than left as a silent gap.
    return chip("self-attested — no check here can read this, the routine vouched for it",
                "deferred");
  }
  return state === "in_progress" ? chip("proof pending", "waiting") : null;
}

/** The sentence naming what is being checked for that proof, or "". A self-attested option names
 *  the check nobody here can run, because that is the whole reason its row stopped waiting. */
export function proofLine(q) {
  const entry = Object.values(q.proof || {}).find(
    (e) => e?.state === "in_progress" || e?.state === "negative" || e?.state === "self_attested");
  if (!entry) return "";
  if (entry.state === "self_attested") {
    return `proof: \`${entry.predicate}\` over ${entry.reads} is not a check this instance can `
      + "run, so nothing here will ever read it";
  }
  return `proof: \`${entry.predicate}\` over ${entry.reads} is what shows this landed`;
}

/** Who reads the answer and when, or that nobody will. */
function pickupChip(q) {
  const p = !q.settled && q.pickup;
  if (!p) return null;
  if (p.state === "never") return chip(`no run will read this — ${p.why}`, "failed");
  if (p.state === "live") return chip("the live run reads it at its next turn", "waiting");
  if (p.state === "trigger") return chip("read when one of its triggers fires", "waiting");
  return chip(`read by its next run · ${new Date(p.at).toLocaleString([], { weekday: "short",
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`, "waiting");
}

/** An undelivered answer's two exits: one run reads it now, or it is archived unread. */
function deliverControls(q) {
  if (!undelivered(q)) return [];
  const button = (verb, label, title, done, cls = "btn small") => {
    const btn = el("button", { class: cls, title }, label);
    btn.onclick = () => act(btn, () => postAct(q, verb), done);
    return btn;
  };
  return [
    button("deliver", "deliver now", "start one run that reads your answer "
      + "(a finished conversation resumes)", "delivered — a run reads it now"),
    button("settle", "settle without a run", "archive it as answered without any run acting "
      + "on it", "settled — no run read it", "btn small ghost"),
  ];
}

/** The recorded NO to an unruled config change; approving it is the proposal band's own button.
 *  It touches neither the config nor the answer's text. */
function patchControls(q) {
  if (!unapplied(q)) return [];
  const btn = el("button", { class: "btn small ghost", "data-dismiss-patch": "",
    title: "say NO to the proposed config change: the live value stays as it is, the row "
      + "leaves the Unapplied band, and the routine that asked reads the refusal — "
      + "answer text is not touched" }, "dismiss the patch");
  const row = el("span", { class: "row", style: "gap:6px" }, btn);
  btn.onclick = () => act(btn, async () => {
    await postAct(q, "patch-dismissed");
    q.config_patch_dismissed = true;
    row.replaceChildren(chip("patch dismissed — the config change will not be applied",
                             "partial"));
  }, "dismissed — the proposed config change will not be applied");
  return [row];
}
