// The Library's catalogue: one section per kind of document, each row a door to its editor.

import { el, tagChip, toastError } from "/static/lib/util.js";
import { patternPanel } from "/static/views/library/patterns.js";
import { requiresSummary } from "/static/views/library/requires.js";

/** The kinds a `#/library/<kind>/<slug>` address can name, and the section each one lives in. */
export const SECTION = {
  workflow: "Workflows", rule: "Rules", permission: "Permissions", pattern: "Settings patterns",
  playbook: "Playbooks", util: "Global utils",
};
export const REMINDERS = "Consequence reminders";

/**
 * Draw the catalogue into `host`.
 *
 * `data` is the `/api/library` answer and `patterns` the `/api/patterns` one; `active` is the Set of
 * tags a row must share one of (empty: every row). `only` names the one section to show — with a
 * document open the rest is one button away — or is null for all of them. `openPattern` is the
 * pattern to unfold. `on` holds what a row can do: `open(kind, slug)`, `create(kind)`,
 * `showAll()`, `removeReminder(reminder)`, `togglePattern(slug, isOpen)`, `deletePattern(pattern)`.
 */
export function renderCatalogue(host, { data, patterns, active, only, openPattern, on }) {
  host.replaceChildren();
  if (only) {
    host.append(el("div", { class: "row", style: "margin-bottom:6px" },
      el("span", { class: "muted small" }, `showing ${only.toLowerCase()} only`),
      el("button", { class: "btn ghost small", "data-lib-expand": "",
        onclick: on.showAll }, "show the whole library")));
    // On a phone not even that section: the editor is drawn BELOW the list, which would put the
    // document a dozen screens down from the tap that opened it. A pattern has no editor — it
    // unfolds in its own row.
    const phone = !window.matchMedia("(min-width: 861px)").matches;
    if (phone && only !== SECTION.pattern) return;
  }
  const filtered = active.size > 0;
  const matching = (rows) =>
    (filtered ? rows.filter((r) => (r.tags || []).some((t) => active.has(t))) : rows);
  const docs = (kind, rows, describe) =>
    matching(rows).map((r) => docRow(kind, r, describe(r), on.open));
  const create = (kind) =>
    el("button", { class: "btn ghost small", onclick: () => on.create(kind) }, `+ new ${kind}`);

  const sections = [
    [SECTION.workflow, () => tablePanel("the control-flow patterns routines follow",
      docs("workflow", data.workflows, (w) => w.description), { filtered })],
    [SECTION.rule, () => tablePanel(
      "general rules — shared practices a routine holds by reference and reads with read_rule; a revision here reaches every holder",
      docs("rule", data.rules, ruleSummary), { filtered, action: create("rule") })],
    [SECTION.permission, () => tablePanel(
      "conduct docs — held per routine via its Permissions panel; the requires: frontmatter names the capabilities each doc's instructions presume (activating the doc switches them on; open a doc to edit the mapping)",
      docs("permission", data.permissions, permissionSummary),
      { filtered, action: create("permission") })],
    [SECTION.pattern, () => patternPanel(patterns, { filtered, open: openPattern,
      onToggle: on.togglePattern, onDelete: on.deletePattern })],
    [SECTION.playbook, () => tablePanel(
      "one-shot recipes — saved from a conversation (Save as playbook) and reused to seed a new one; MAIN.md is the always-loaded brief",
      docs("playbook", data.playbooks, (p) => p.summary), { filtered })],
    [REMINDERS, () => tablePanel(
      "curated (regex → consequence) cautions — a matching action is HELD before it runs, in every routine whose reminders capability is at `global`. Written by a run under approval; born local, global is earned",
      data.reminders.map((r) => reminderRow(r, on.removeReminder)), { filtered })],
    // no "+ new", and the description says why: the silence would read as a missing button
    [SECTION.util, () => tablePanel(
      "the tools routines run — each one written by a RUN through write_util (selftest-gated, "
      + "at that routine's approval level), which is why there is no + new here; open one to "
      + "revise or delete it",
      docs("util", data.utils, (u) => u.summary), { filtered })],
  ];
  for (const [title, panel] of sections) {
    if (!only || only === title) host.append(el("h2", {}, title), panel());
  }
}

function tablePanel(about, rows, { filtered, action = "" }) {
  return el("div", { class: "panel", style: "padding:0" },
    el("div", { class: "muted small",
      style: "padding:11px 16px;border-bottom:1px solid var(--rule);display:flex;justify-content:space-between;align-items:center;gap:12px" },
      el("span", {}, about), action),
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack" }, el("tbody", {}, rows.length ? rows
        : el("tr", {}, el("td", { class: "muted" }, filtered ? "none match this filter" : "none"))))));
}

/** One document's row. Its link is a real address, so it opens in a new tab like any other; a plain
 *  click opens the editor in place. */
function docRow(kind, doc, summary, open) {
  const slug = doc.slug || doc.name;      // a util has no slug beside its name
  const label = kind === "workflow" ? doc.name || slug
    : kind === "playbook" ? doc.title || slug : slug;
  const tags = doc.tags || [], problems = doc.problems || [];
  return el("tr", {},
    el("td", {}, el("a", { href: `#/library/${kind}/${slug}`, onclick: (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
      e.preventDefault();
      open(kind, slug).catch((err) => toastError(err));
    } }, label)),
    // null, not "": the stacked row folds a cell away by `td:empty`, which an empty text node defeats
    el("td", {}, tags.length ? el("div", { class: "tags" }, tags.map((t) => tagChip(t))) : null),
    el("td", { class: "muted prose", style: "max-width:460px" }, summary || null),
    el("td", {}, problems.length
      ? el("span", { class: "chip failed", title: problems.join("\n") }, `${problems.length} lint`)
      : null));
}

/** The action a rule has the engine perform, as a transcript names it: `util:web-read get <url>`,
 *  `read_file path=notes.md`. */
function performed({ kind, name, path, args = [] }) {
  if (kind === "util" || kind === "script") return [`${kind}:${name}`, ...args].join(" ");
  return `${kind} ${path ? `path=${path}` : `name=${name}`}`;
}

/** A rule's summary, with what its assists do at run time: one can hold an action, defer a finish or
 *  have the engine act, which the prose alone does not say. */
function ruleSummary(rule) {
  const assists = rule.assists || [];
  if (!assists.length) return rule.summary;
  return el("span", {}, rule.summary || "", assists.map((a) =>
    el("span", { class: "chip", style: "margin-left:6px", title: a.line },
      `${a.moment} · ${a.perform ? `performs ${performed(a.perform)}` : a.payload}`)));
}

function permissionSummary(doc) {
  const needs = requiresSummary(doc.requires);
  if (!needs) return doc.summary;
  return el("span", {}, doc.summary || "",
    el("span", { style: "color:var(--warn)" }, ` ▸ ${needs}`));
}

/** A curated reminder's row. Removal is the one lever here: an approval decides what gets in. */
function reminderRow(r, remove) {
  return el("tr", {},
    el("td", {}, el("code", {}, r.id)),
    el("td", {}, el("code", {}, r.regex)),
    el("td", { class: "muted prose", style: "max-width:420px" }, r.description || ""),
    el("td", {}, el("button", { class: "btn ghost small", onclick: () => remove(r) }, "remove")));
}
