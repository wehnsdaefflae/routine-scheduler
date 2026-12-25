// The Library's settings patterns: named settings documents a routine FOLLOWS. A pattern is read
// here, never edited — another set of values is saved as a new one from a routine page — so a row
// unfolds to what the pattern carries, in words, and offers the one lever this page owns: delete.

import { describeFull } from "/static/components/settings/digest.js";
import { plural } from "/static/lib/format.js";
import { el, when } from "/static/lib/util.js";

/** What deleting `pattern` costs, for the confirm. */
export function patternDeletionCost(pattern) {
  const followers = pattern.followers || [];
  return `Delete the settings pattern "${pattern.title}"?\n\n` + (followers.length
    ? `The ${plural(followers.length, "routine")} that follow it `
      + `(${followers.join(", ")}) keep every value they hold and simply follow no pattern `
      + "afterwards."
    : "No routine follows it.") + " It is git-versioned in the library — recoverable from history.";
}

/** The section's panel. `patterns` is the `/api/patterns` answer, or `{ error, patterns: [],
 *  meta: [] }`; `filtered` says a tag filter is on, which leaves none standing, because patterns
 *  carry no tags. `open` is the slug to unfold, `onToggle(slug, isOpen)` hears each fold. */
export function patternPanel(patterns, { filtered, open, onToggle, onDelete }) {
  const rows = filtered ? [] : patterns.patterns;
  return el("div", { class: "panel", style: "padding:0", "data-patterns": "" },
    el("div", { class: "muted small lib-desc" },
      "the named settings a routine FOLLOWS — its page reads the routine's own values against "
      + "one, marks every value that departs from it, and proposes its values for one accept. "
      + "A pattern is saved from a routine page (Save as new pattern) and never edited: a "
      + "different set of values is saved as a new one."),
    patterns.error ? el("div", { class: "muted small lib-desc" },
      `could not read the patterns: ${patterns.error}`) : null,
    rows.length
      ? el("div", { class: "pat-list" }, rows.map((p) =>
          patternRow(p, { meta: patterns.meta, open: open === p.slug, onToggle, onDelete })))
      : el("div", { class: "muted small lib-desc" },
          filtered ? "none match this filter — patterns carry no tags"
            : "none yet — save one from a routine page"));
}

function patternRow(p, { meta, open, onToggle, onDelete }) {
  const followers = p.followers || [];
  const problems = p.problems || [];
  const row = el("details", { class: "pat", "data-pattern": p.slug, open },
    el("summary", { class: "pat-head" },
      el("span", { class: "pat-title" }, p.title),
      el("span", { class: "pat-summary prose" }, p.summary),
      el("span", { class: "pat-meta" }, el("code", {}, p.workflow || "—"),
        ` · ${plural(followers.length, "routine")}`),
      problems.length
        ? el("span", { class: "chip failed", title: problems.join("\n") }, `${problems.length} lint`)
        : null),
    el("div", { class: "pat-body" },
      p.when ? el("div", { class: "pat-when small" }, el("b", {}, "pick it when "), p.when) : null,
      p.asks?.length ? el("div", { class: "pat-when small" }, el("b", {}, "creation asks "),
        p.asks.map((a) => a.question).join(" · ")) : null,
      settingsTable(p.settings || {}, meta),
      el("div", { class: "pat-foot small" },
        followers.length ? ["followed by ", ...followers.flatMap((slug, i) =>
          [i ? ", " : "", el("a", { href: `#/routine/${slug}` }, slug)])] : "no routine follows it",
        p.from_routine ? ` · saved from ${p.from_routine}` : "",
        p.created ? " · " : "", p.created ? when(p.created) : null),
      el("div", { class: "row mt" }, el("button", { type: "button", class: "btn danger small",
        "data-delete-pattern": p.slug, onclick: () => onDelete(p) }, "delete"))));
  row.addEventListener("toggle", () => onToggle(p.slug, row.open));
  return row;
}

/** The values the pattern carries, in the order and the words of the settings' own meta. */
function settingsTable(settings, meta) {
  return el("div", { class: "tablewrap" }, el("table", { class: "list stack pat-settings" },
    el("tbody", {}, meta.filter((f) => f.key in settings).map((f) =>
      el("tr", { "data-setting": f.key },
        el("td", { class: "pat-key" }, f.label),
        el("td", { class: "muted" }, describeFull(f.key, settings[f.key], f.shape)))))));
}
