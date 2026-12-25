// WHAT A FINISHED RUN DELIVERS: the recipe's `## Done when`, one line per outcome of ONE run,
// beside the verdict each of the last runs gave it — which is what tells a person whether the
// recipe does what it says. Read-only: the lines change where the recipe changes.

import { el } from "/static/lib/util.js";

const MARK = { met: "✓", unmet: "✗", "not due": "–" };
const NO_FINISHED_RUN = "Revise recipe works from a finished run — run the routine once first";

/** One run's verdict on one line, linking to that run. */
function verdictCell(slug, line, { run, accounting }) {
  const [verdict = "", note = ""] = accounting?.[line.id] || [];
  return el("a", { class: `dw-cell ${verdict ? verdict.replace(" ", "-") : "none"}`,
    href: `#/run/${slug}:${run}`,
    title: `run ${run} · ${verdict || "not accounted"}${note ? ` — ${note}` : ""}` },
    MARK[verdict] || "·");
}

function doneRow(slug, line, runs) {
  return el("div", { class: "dw-row", "data-done": line.id },
    el("span", { class: "dw-id" }, line.id),
    el("div", { class: "dw-main" },
      el("div", { class: "dw-text prose" }, line.text),
      el("div", { class: "dw-stage" }, line.stage ? `produced by stage ${line.stage}`
                                                  : "produced by no single stage")),
    runs.length
      ? el("div", { class: "dw-strip", title: "the last runs' verdicts, oldest → newest" },
          ...runs.map((run) => verdictCell(slug, line, run)))
      : el("span", { class: "faint small" }, "no run has reported yet"));
}

/**
 * doneWhenPanel({ slug, info, reviseHref, onJump }) → node
 * `info` is the GET …/finish-line read: its `done_when` lines and the `verdicts` of the last runs,
 * newest first (the strip reads oldest to newest). `reviseHref` is "" while no run has finished;
 * `onJump(anchorId)` lands the reader on another section of the page.
 */
export function doneWhenPanel({ slug, info, reviseHref, onJump }) {
  const lines = info.done_when || [];
  const runs = [...(info.verdicts || [])].reverse();
  const jump = (id, text) => el("a", { href: "#", "data-jump": id,
    onclick: (e) => { e.preventDefault(); onJump(id); } }, text);
  return el("div", { class: "dw", "data-done-when": "" },
    lines.length ? el("div", { class: "dw-rows" }, ...lines.map((line) => doneRow(slug, line, runs)))
      : el("div", { class: "muted small" },
          "This recipe has no ", el("code", {}, "## Done when"), " section, so a run accounts for "
          + "nothing at its end. One line per outcome of one run — ",
          el("code", {}, "- d1 · <stage> — <outcome>"), " — added through Revise recipe."),
    lines.length && runs.length ? el("div", { class: "dw-legend faint small" },
      "✓ met · ✗ unmet · – not due · each mark opens its run; an unmet mark shows what remained "
      + "when you hover it") : null,
    el("p", { class: "set-desc muted small" },
      "Every run reports each line once, at its end. A 'met' claim is checked against that run's "
      + "own transcript. An unmet line hands its remaining work to the next run. Nothing here "
      + "limits how much a run does."),
    el("div", { class: "row", style: "gap:10px" },
      reviseHref
        ? el("a", { class: "btn small", href: reviseHref, "data-revise-recipe": "" },
            "Change through Revise recipe")
        : el("button", { type: "button", class: "btn small", disabled: "", title: NO_FINISHED_RUN },
            "Change through Revise recipe"),
      el("span", { class: "faint small" }, "or edit ", jump("sec-recipe", "main.md"), " directly")),
    el("div", { class: "dw-pointer small" },
      "Things a run must never do live in ",
      jump("sec-permissions", "Permissions"), ", ",
      jump("sec-general-rules", "General rules"), " and ",
      jump("sec-shared-reminders", "Reminders"), "."));
}
