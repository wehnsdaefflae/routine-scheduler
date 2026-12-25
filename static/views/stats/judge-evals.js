// The claim judge measured on its own past calls (D259): every objection it raised against a
// finish, the person's label on who was right, and what each judge model scored against those
// labels (`rsched judge-evals`, `rsched/measures/judgeevals.py`).
//
// A person labels from the claim, the objection and what the run did next; the run itself is one
// click away at the deferral's turn when that is not enough. A label is a later row, never an
// edit, so pressing another button replaces it.

import { api } from "/static/data/api.js";
import { fmtInt } from "/static/lib/format.js";
import { act, el, emptyState } from "/static/lib/util.js";
import { foldRows, statSection } from "/static/views/stats/parts.js";

const LABELS = [
  ["judge", "judge was right", "the claim was not met — the objection stands"],
  ["run", "run was right", "the claim was met — the objection was wrong"],
  ["unclear", "unclear", "the record cannot say; this case counts nowhere"],
];

// What the run did after the objection: conceded the line, or re-asserted it (a dispute).
function afterCell(after) {
  if (!after || !after.verdict) return el("td", { class: "faint small" }, "no standing finish");
  return el("td", { class: "small" }, after.disputed ? "re-asserted met" : `answered ${after.verdict}`);
}

function labelCell(c) {
  const buttons = LABELS.map(([value, text, title]) => {
    const b = el("button", { class: `btn small${c.label === value ? " active" : ""}`, title,
      "data-label": value }, text);
    b.onclick = async () => {
      const row = await act(buttons, () => api("/api/judge-evals/label",
        { method: "POST", body: { case: c.id, label: value } }));
      if (!row) return;
      c.label = value;
      for (const other of buttons) other.classList.toggle("active", other.dataset.label === value);
    };
    return b;
  });
  return el("td", { class: "small" }, ...buttons);
}

function scoreLine(d) {
  if (!d.scores.length) {
    return `no judge model scored yet — \`rsched judge-evals score\` needs ${d.pass.min_labelled}`
      + " decisive labels";
  }
  return d.scores.map((s) => `${s.model}: ${Math.round(s.agreement * 100)}% of ${s.labelled}`
    + ` (${s.passed ? "pass" : "not a pass"}, ${String(s.ts).slice(0, 10)})`).join(" · ");
}

export async function judgeEvalsSection() {
  let d;
  try {
    d = await api("/api/judge-evals");
  } catch {
    return null;
  }
  const sub = "every objection the claim judge raised against a finish's met lines. Label who "
    + "was right; a judge model is trusted once it agrees with these labels on "
    + `${Math.round(d.pass.agreement * 100)}% of at least ${d.pass.min_labelled}.`;
  if (!d.cases.length) {
    return el("div", { class: "stat-section", id: "judge-evals" }, el("h2", {}, "Judge evals"),
      el("div", { class: "sub" }, sub),
      emptyState("◌", "no cases collected", "run `rsched judge-evals collect` to gather them"));
  }
  const n = d.counts;
  const head = el("tr", {}, el("th", {}, "claim"), el("th", {}, "objection"),
    el("th", {}, "then"), el("th", {}, "label"));
  const body = d.cases.map((c) => el("tr", { "data-case": c.id },
    el("td", { class: "small" }, el("div", {}, `[${c.claim.id}] ${c.claim.text}`),
      el("a", { class: "faint small", href: `#/run/${c.run_id}` }, `${c.run_id} · turn ${c.turn}`)),
    el("td", { class: "small" }, c.objection),
    afterCell(c.after),
    labelCell(c)));
  const tally = `${fmtInt(n.cases)} cases · ${fmtInt(n.judge)} judge right · ${fmtInt(n.run)} run `
    + `right · ${fmtInt(n.unclear)} unclear · ${fmtInt(n.cases - n.judge - n.run - n.unclear)} unlabelled`;
  const section = statSection("Judge evals", [sub, el("div", {}, tally), el("div", { class: "faint small" },
    scoreLine(d))], head, foldRows(body, 8, "cases"));
  section.id = "judge-evals";
  return section;
}
