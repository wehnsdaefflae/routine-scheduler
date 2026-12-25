// One routine as a card of the grid: the fuller of its two renderings (the other is a table row).

import { attentionCompact } from "/static/components/decisions/attention-compact.js";
import { producedCompact } from "/static/components/files/deliverables.js";
import { fmtCost, fmtDur, fmtNum, waitPhrase } from "/static/lib/format.js";
import { outcomeLine } from "/static/lib/md.js";
import { WORKING } from "/static/lib/states.js";
import { chip, el, tagChip, when } from "/static/lib/util.js";
import { nameOf } from "/static/views/routines/fleet.js";
import { heartbeat } from "/static/views/routines/heartbeat.js";
import { enableToggle, laneChip, laneSchedule, runNowButton, swatch }
  from "/static/views/routines/row-parts.js";

const GROWTH = 1.2;   // this month's volume over last month's from which it is called growing

/** The month's spend against last month's, and the tokens with where their rate lands by month end —
 *  a projection the server sends once the month is far enough along; no ceiling is implied. */
function spendLine(spend, pace) {
  if (!spend?.current) return null;
  const month = (m) => new Date(`${m}-01T00:00:00`).toLocaleString("en", { month: "short" });
  const amount = (s) => (s
    ? [`${fmtNum(s.volume)} vol`, fmtCost({ cost: s.notional })].filter(Boolean).join(" · ") : "—");
  const before = spend.prev ? `  (${month(spend.prev_month)}: ${amount(spend.prev)})` : "";
  const growing = spend.prev && spend.current.volume > spend.prev.volume * GROWTH;
  const projected = pace?.projected_tokens
    ? ` → ~${fmtNum(pace.projected_tokens)} by month end` : "";
  return el("div", { class: "muted small",
    title: "this month's spend from the durable usage stream (survives run retention)" },
    `${month(spend.month)}: ${amount(spend.current)}${before}`,
    pace?.tokens ? el("span", { style: "margin-left:6px",
      title: "tokens this month, and this month's rate carried to month end — a projection, "
           + "not a ceiling: no per-routine token budget is set" },
      `· ${fmtNum(pace.tokens)} tok${projected}`) : null,
    growing ? el("span", { class: "chip partial", style: "margin-left:6px" }, "↑ growing") : null);
}

function runStats(run) {
  const tokens = (run.usage?.in || 0) + (run.usage?.out || 0);
  return [run.turns ? `${run.turns} turns` : "",
          run.elapsed_s != null ? fmtDur(run.elapsed_s) : "",
          tokens ? `${fmtNum(tokens)} tok` : "",
          fmtCost(run.usage)].filter(Boolean).join(" · ");
}

function lastRun(run) {
  if (!run) return el("div", { class: "lastrun" }, el("div", { class: "lr-sum faint" }, "never ran"));
  const stats = runStats(run);
  return el("div", { class: "lastrun" },
    el("div", { class: "lr-line" }, when(run.ts), chip(run.state, run.state),
      stats ? el("span", { class: "muted small",
        title: "last run: turns · duration · tokens · cost" }, stats) : null),
    attentionCompact(run.attention), producedCompact(run),
    el("div", { class: "lr-sum", title: run.summary || "" }, outcomeLine(run.summary, "(no summary)")));
}

function stateChip(routine) {
  const state = routine.active_state
    || (routine.retired ? "finished" : routine.enabled ? "idle" : "disabled");
  return chip(state, state);
}

/** The card of `routine`; `page` as row-parts.js describes it. */
export function routineCard(routine, page) {
  const r = routine;
  const blocked = r.active_state === "waiting_user";
  const byLane = laneSchedule(r, page.fleet);
  const cls = ["card", WORKING.has(r.active_state) ? "live" : "", blocked ? "attention" : ""]
    .filter(Boolean).join(" ");
  return el("div", { class: cls },
    el("div", { class: "title" }, swatch(r.slug),
      el("a", { href: `#/routine/${r.slug}` }, nameOf(r)), stateChip(r)),
    r.tags?.length ? el("div", { class: "tags" }, r.tags.map((t) => tagChip(t))) : null,
    laneChip(r, page),
    r.description ? el("div", { class: "desc" }, r.description) : null,
    blocked ? el("div", { class: "qflag" },
      el("span", {}, "waiting on your answer"),
      el("a", { class: "btn small primary", href: "#/questions", style: "margin-left:auto" },
        "decide")) : null,
    el("div", { class: "meta" },
      el("span", byLane ? { title: "lane-driven — the lane's schedule fires this routine; "
        + "its own cron is suppressed" } : {}, `⏱ ${byLane || r.schedule_desc || "Manual"}`),
      r.next_fire ? el("span", { title: "next scheduled fire" }, "next ",
        when(r.next_fire, { mode: "rel" })) : null,
      r.open_questions ? el("a", { href: "#/questions", class: "chip blocking",
        title: "open questions waiting for you" }, waitPhrase(r.open_questions)) : null,
      r.decision_backlog ? el("a", { href: "#/questions", class: "chip failed",
        title: "this routine is starving on deferred decisions — answer some" },
        "decision backlog") : null),
    spendLine(r.spend, r.token_pace),
    r.recent_runs?.length ? el("div", { class: "hb-row" }, heartbeat(r.recent_runs)) : null,
    lastRun(r.last_run),
    r.problems?.length ? el("div", { class: "problem" }, `⚠ ${r.problems[0]}`) : null,
    el("div", { class: "actions" },
      r.active_run ? el("a", { class: "btn small", href: `#/run/${r.active_run}` }, "◉ watch live")
        : runNowButton(r, page),
      enableToggle(r, page),
      r.last_run ? el("a", { class: "btn small", href: `#/run/${r.last_run.run_id}` }, "last run")
        : null));
}
