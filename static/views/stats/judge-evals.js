// The claim judge measured on its own past calls: every objection it raised against a finish, the
// person's label on who was right, and what each judge model scored against those labels.
//
// A person labels from the claim, the objection and what the run did next; the run itself is one
// click away. A label is a later row on the server, never an edit, so another press replaces it.

import { api } from "/static/data/api.js";
import { th } from "/static/components/ui/table.js";
import { fmtInt, fmtPct } from "/static/lib/format.js";
import { act, el, emptyState } from "/static/lib/util.js";
import { emptySection, foldRows, readOrNull, statSection } from "/static/views/stats/parts.js";

const TITLE = "Judge evals";

const LABELS = [
  ["judge", "judge was right", "the claim was not met — the objection stands"],
  ["run", "run was right", "the claim was met — the objection was wrong"],
  ["unclear", "unclear", "the record cannot say; this case counts nowhere"],
];

/** What the run did after the objection: conceded the line, or re-asserted it. */
function afterCell(after) {
  if (!after?.verdict) return el("td", { class: "faint small" }, "no standing finish");
  return el("td", { class: "small" }, after.disputed ? "re-asserted met" : `answered ${after.verdict}`);
}

/** The three labels as buttons, the standing one lit; a press records it on the case and calls
 *  `onLabelled`. */
function labelCell(c, onLabelled) {
  const buttons = LABELS.map(([value, text, title]) =>
    el("button", { class: "btn small", title, "data-label": value, onclick: () => press(value) }, text));
  const light = () => {
    for (const b of buttons) b.classList.toggle("active", b.dataset.label === c.label);
  };
  async function press(label) {
    const row = await act(buttons, () => api("/api/judge-evals/label",
      { method: "POST", body: { case: c.id, label } }));
    if (!row) return;
    c.label = label;
    light();
    onLabelled();
  }
  light();
  return el("td", { class: "small" }, ...buttons);
}

function caseRow(c, onLabelled) {
  return el("tr", { "data-case": c.id },
    el("td", { class: "small" }, el("div", {}, `[${c.claim.id}] ${c.claim.text}`),
      el("a", { class: "faint small", href: `#/run/${c.run_id}` }, `${c.run_id} · turn ${c.turn}`)),
    el("td", { class: "small" }, c.objection),
    afterCell(c.after),
    labelCell(c, onLabelled));
}

function tallyText(cases) {
  const count = (label) => fmtInt(cases.filter((c) => c.label === label).length);
  return `${fmtInt(cases.length)} cases · ${count("judge")} judge right · ${count("run")} run right`
    + ` · ${count("unclear")} unclear · ${count("")} unlabelled`;
}

function scoreText({ scores, pass }) {
  if (!scores.length) {
    return `no judge model scored yet — \`rsched judge-evals score\` needs ${pass.min_labelled}`
      + " decisive labels";
  }
  return scores.map((s) => `${s.model}: ${fmtPct(s.agreement)} of ${s.labelled}`
    + ` (${s.passed ? "pass" : "not a pass"}, ${String(s.ts).slice(0, 10)})`).join(" · ");
}

/** The judge-evals section, or null when it cannot be read. */
export async function judgeEvalsSection() {
  const d = await readOrNull("/api/judge-evals");
  if (!d) return null;
  const sub = "every objection the claim judge raised against a finish's met lines. Label who "
    + "was right; a judge model is trusted once it agrees with these labels on "
    + `${fmtPct(d.pass.agreement)} of at least ${d.pass.min_labelled}.`;
  if (!d.cases.length) {
    return emptySection(TITLE, sub,
      emptyState("◌", "no cases collected", "run `rsched judge-evals collect` to gather them"));
  }
  const tally = el("div", { "data-judge-tally": "" }, tallyText(d.cases));
  const recount = () => { tally.textContent = tallyText(d.cases); };
  return statSection(TITLE, [sub, tally, el("div", { class: "faint small" }, scoreText(d))],
    el("tr", {}, th("claim"), th("objection"), th("then"), th("label")),
    foldRows(d.cases.map((c) => caseRow(c, recount)), 8, "cases"));
}
