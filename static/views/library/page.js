// The Library page: every kind of document routines are built from, in one catalogue, with an inline
// editor below it. The tag filter and the open document live in the address
// (`#/library/<kind>/<slug>?tags=…`), so a view can be shared and survives a reload.

import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { remount, replaceHash } from "/static/lib/router.js";
import { el, emptyState, skeleton, tagChip, toast, toastError } from "/static/lib/util.js";
import { REMINDERS, renderCatalogue, SECTION } from "/static/views/library/catalogue.js";
import { confirmDelete } from "/static/views/library/confirm-delete.js";
import { isEditable, newDocument, readDocument } from "/static/views/library/documents.js";
import { showEditor } from "/static/views/library/editor.js";
import { patternDeletionCost } from "/static/views/library/patterns.js";
import { renderTagFilter } from "/static/views/library/tag-filter.js";

export async function render(view, sub, query = {}) {
  view.classList.add("dev-view");   // the rail's Develop group: an iris kicker and section ticks
  const countLine = el("div", { class: "tags", style: "margin:2px 0 10px" });
  const filterBar = el("div", { class: "filterbar" });
  const sections = el("div", {}, skeleton());
  const editor = el("div", {});
  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("div", { class: "kicker dev" }, "development"),
      el("h1", {}, "Library"))), countLine, filterBar, sections, editor);

  let data, patterns;
  try {
    [data, patterns] = await Promise.all([api("/api/library"),
      api("/api/patterns").catch((err) => ({ error: err.message, patterns: [], meta: [] }))]);
  } catch (err) {
    sections.replaceChildren(emptyState("✕", "Couldn't load the library", err.message));
    return undefined;
  }
  countLine.replaceChildren(...countChips(data, patterns, sections));

  const active = new Set((query.tags || "").split(",").filter(Boolean));
  let openSub = sub || null;        // `<kind>/<slug>` of the open document
  let showAll = false;              // the whole catalogue, although a document is open
  // A delete or a save can answer after the reader has left. Rewriting the address or remounting
  // then would act on the page they went to.
  let disposed = false;
  const opens = newestRead();       // two rows clicked in turn: only the later one's document opens

  const updateURL = () => {
    if (!disposed) replaceHash(openSub ? `#/library/${openSub}` : "#/library",
      { tags: [...active].join(",") });
  };
  const refresh = () => { if (!disposed) remount(); };
  /** The open document's file is gone, and its address with it. */
  const closed = () => { openSub = null; updateURL(); refresh(); };

  function draw() {
    const [kind, slug] = (openSub || "").split("/");
    renderCatalogue(sections, { data, patterns, active,
      only: showAll ? null : SECTION[kind] || null,
      openPattern: kind === "pattern" ? slug : null,
      on: { open, create, togglePattern, deletePattern, removeReminder,
            showAll: () => { showAll = true; draw(); } } });
  }

  async function open(kind, slug) {
    openSub = `${kind}/${slug}`;
    showAll = false;
    updateURL();
    draw();
    const isNewest = opens.begin();
    let doc;
    try { doc = await readDocument(kind, slug, data); }
    catch (err) { if (isNewest()) throw err; return; }
    if (isNewest()) showEditor(editor, { ...doc, onSaved: refresh, onDeleted: closed });
  }

  function create(kind) {
    opens.begin();                  // a document still being read must not replace this one
    showEditor(editor, { ...newDocument(kind, data, (slug) => open(kind, slug)),
      onSaved: refresh });
  }

  function togglePattern(slug, isOpen) {
    const address = `pattern/${slug}`;
    if (isOpen) openSub = address;
    else if (openSub === address) openSub = null;
    else return;
    updateURL();
  }

  async function deletePattern(pattern) {
    try {
      const gone = await confirmDelete(`/api/patterns/${pattern.slug}`,
        patternDeletionCost(pattern));
      if (gone === null) return;
      const n = (gone.released || []).length;
      toast(`deleted ${pattern.title}`
        + (n ? ` — ${plural(n, "routine")} follow no pattern now` : ""));
      closed();
    } catch (err) { toastError(err); }
  }

  async function removeReminder(r) {
    try {
      const gone = await confirmDelete(`/api/library/reminders/${r.id}`,
        `Remove the curated reminder ${r.id}?\n\n/${r.regex}/ — ${r.description}\n\n`
        + "Routines whose reminders capability is at `global` stop being held by it from their "
        + "next run. Their own tallies (how often it fired, and how those fires turned out) are "
        + "each routine's own state and are left alone. Recoverable from the library's git "
        + "history.");
      if (gone !== null) { toast(`removed ${r.id}`); refresh(); }
    } catch (err) { toastError(err, 5000); }
  }

  renderTagFilter(filterBar, { known: knownTags(data), active,
    onChange: () => { updateURL(); draw(); } });
  draw();
  if (sub) {
    const [kind, slug] = sub.split("/");
    if (kind === "pattern" && slug) {
      sections.querySelector(`[data-pattern="${CSS.escape(slug)}"]`)
        ?.scrollIntoView({ block: "start" });
    } else if (isEditable(kind) && slug) {
      open(kind, slug).catch((err) => toastError(err));
    }
  }
  return () => { disposed = true; opens.dispose(); };
}

/** The page's index: what the library holds of each kind, each count a jump to its section. */
function countChips(data, patterns, sections) {
  const COUNTS = [
    ["workflows", data.workflows, SECTION.workflow],
    ["rules", data.rules, SECTION.rule],
    ["permissions", data.permissions, SECTION.permission],
    ["patterns", patterns.patterns, SECTION.pattern],
    ["playbooks", data.playbooks, SECTION.playbook],
    ["reminders", data.reminders, REMINDERS],
    ["utils", data.utils, SECTION.util],
  ];
  const jumpTo = (title) => [...sections.querySelectorAll("h2")]
    .find((h) => h.textContent.trim() === title)
    ?.scrollIntoView({ behavior: "smooth", block: "start" });
  return COUNTS.map(([label, rows, title]) => {
    const chip = tagChip(`${label} ${rows.length}`, { onClick: () => jumpTo(title) });
    chip.dataset.count = label;
    chip.title = `jump to ${title}`;
    return chip;
  });
}

/** Every tag a document of a tagged kind carries, sorted. */
function knownTags(data) {
  const tagged = [data.workflows, data.rules, data.permissions, data.playbooks, data.utils];
  return [...new Set(tagged.flat().flatMap((doc) => doc.tags || []))]
    .sort((a, b) => a.localeCompare(b));
}
