// The PATTERN leads a routine's settings: which library pattern it follows, how far it departs from
// it, and three acts — have one recommended, save these values as a new one, follow another.
//
// A pattern is a REFERENCE the routine's own values are read against, never a layer under them:
// following one only PROPOSES its values, which wait for the page's accept like every change. The
// one write made here adds a pattern to the LIBRARY from values the routine already holds.

import { api } from "/static/data/api.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { reveal } from "/static/components/settings/field.js";
import { describe } from "/static/components/settings/digest.js";
import { plural } from "/static/lib/format.js";
import { el, toast, toastError } from "/static/lib/util.js";

const REPLACES = "It replaces the changes you have not accepted yet.";

let catalogue = null;                // the library's patterns, read once per page load
function loadPatterns() {
  catalogue ??= api("/api/patterns").then((d) => d.patterns || [])
    .catch((err) => { catalogue = null; throw err; });      // a failed read is asked again
  return catalogue;
}

/** Bring the reader to the first field that departs from the pattern, and light up all of them. */
function showOverrides() {
  const nodes = [...document.querySelectorAll(".sf-field.sf-override")];
  nodes.slice(1).forEach((n) => reveal(n, { flash: true }));
  reveal(nodes[0]);
}

/** patternBar(form) → node, repainted from the form. The tray under the buttons holds one thing at
 *  a time: the save form, the picker, or a recommendation's progress and failure. */
export function patternBar(form) {
  const head = el("div", { class: "pb-head" });
  const status = el("div", { class: "pb-status" });
  const tray = el("div", { class: "pb-tray" });
  const closeTray = () => tray.replaceChildren();
  const openTray = (content) => {
    tray.replaceChildren(content);
    content.querySelector("input,select,button")?.focus();
  };
  const recommendBtn = el("button", { type: "button", class: "btn", "data-recommend": "",
    onclick: () => recommend(form, recommendBtn, tray) }, "Recommend for this routine");
  const saveBtn = el("button", { type: "button", class: "btn", "data-save-pattern": "",
    onclick: () => openTray(saveForm(form, { onSaved: readTitles, close: closeTray })) },
    "Save as new pattern");
  const followBtn = el("button", { type: "button", class: "btn", "data-follow-pattern": "",
    onclick: () => openTray(followPicker(form, closeTray)) }, "Follow another pattern");

  let titles = {};
  const titleOf = (slug) => titles[slug] || slug;
  function readTitles() {
    loadPatterns().then((patterns) => {
      titles = Object.fromEntries(patterns.map((p) => [p.slug, p.title]));
      paint();
    }).catch(() => { /* the bar reads without titles; the picker says why when opened */ });
  }

  function paint() {
    head.replaceChildren(...headLines(form));
    // a pattern is saved from what the routine HOLDS, and only where no pattern holds it yet
    const pending = form.count() > 0;
    saveBtn.disabled = pending || !form.payload.save_as_enabled;
    saveBtn.title = pending
      ? "accept or discard your changes first — a pattern is saved from the values the routine holds"
      : saveTitle(form, titleOf);
    status.replaceChildren(...(form.patternSwitch()
      ? [el("div", { class: "pb-switch", "data-pattern-switch": form.pendingPattern },
          form.pendingPattern ? `on accept, this routine follows ${titleOf(form.pendingPattern)}`
            : "on accept, this routine follows no pattern")] : []));
  }

  readTitles();
  paint();
  form.subscribe(paint);
  return el("div", { class: "pattern-bar", "data-pattern-bar": "" }, head,
    el("div", { class: "pb-acts" }, recommendBtn, saveBtn, followBtn), status, tray);
}

function headLines(form) {
  const p = form.pattern;
  const { overrides = [], pattern_missing: missing } = form.payload;
  const kicker = el("div", { class: "pb-kicker" }, "settings pattern");
  if (!p) {
    return [kicker,
      el("div", { class: "pb-title" }, missing ? "its pattern was deleted" : "follows no pattern"),
      el("div", { class: "pb-summary muted" }, missing
        ? "The pattern this routine named is no longer in the library. Nothing changed: every "
          + "value on this page was always the routine's own. Follow another pattern, or save "
          + "these values as a new one."
        : "Every value on this page is the routine's own, read against no pattern. Have one "
          + "recommended, follow one from the library, or save these values as a new pattern.")];
  }
  const n = overrides.length;
  return [kicker,
    el("div", { class: "pb-title" }, p.title),
    el("div", { class: "pb-summary prose" }, p.summary),
    el("div", { class: "pb-meta" },
      el("span", {}, "built around the workflow "), el("code", {}, p.workflow || "—"),
      p.when ? el("span", { class: "pb-when" }, ` · pick it when: ${p.when}`) : null),
    el("div", { class: "pb-diff" }, n
      ? el("button", { type: "button", class: "pb-overrides", "data-overrides": String(n),
          title: overrides.map((k) => form.meta(k)?.label || k).join(", "), onclick: showOverrides },
          `${plural(n, "value")} ${n === 1 ? "differs" : "differ"} from it`)
      : el("span", { class: "muted small", "data-overrides": "0" },
          "every value it carries is the routine's too"))];
}

function saveTitle(form, titleOf) {
  const { save_as_enabled: enabled, identical = [] } = form.payload;
  if (enabled) return "copy these values into the library as a new pattern this routine follows";
  return identical.includes(form.pattern?.slug)
    ? "these values are exactly its own pattern — nothing new to save"
    : `these values are exactly the pattern ${identical.map(titleOf).join(", ")} — follow it instead`;
}

/** Ask before an act that replaces the pending changes; true when there are none to lose. */
async function mayReplace(form, question, confirmLabel) {
  return !form.count() || confirmDialog(`${question} ${REPLACES}`, { confirmLabel, danger: false });
}

/** "Recommend for this routine": one slow request, its elapsed time shown in the tray. */
async function recommend(form, button, tray) {
  if (!(await mayReplace(form, "Recommend settings for this routine?", "recommend"))) return;
  button.disabled = true;
  const started = Date.now();
  const clock = el("span", { class: "faint" });
  const tick = setInterval(() => {
    clock.textContent = ` · ${Math.round((Date.now() - started) / 1000)}s`;
  }, 1000);
  tray.replaceChildren(el("div", { class: "pb-busy", "data-recommend-busy": "" },
    el("span", { class: "spinner", "aria-hidden": "true" }),
    el("span", {}, el("span", {}, "reading the recipe against the pattern catalogue — this takes a "
      + "minute or two; the page stays usable"), clock)));
  try {
    await form.recommend();
    tray.replaceChildren();
    toast(form.proposal ? "a proposal is waiting — each change is marked where it sits"
      : "nothing to change — the recommendation matches what this routine holds", 5000);
  } catch (err) {
    // no answer at all (a dropped connection, a proxy timeout) carries no status
    tray.replaceChildren(el("div", { class: "pb-error small", "data-recommend-error": "" },
      err?.status === undefined
        ? "The recommender did not answer — the connection closed before it finished reading "
          + "the whole recipe with the system model. Try again in a moment; everything else on "
          + "this page works without it."
        : `No recommendation: ${err.message}`));
  } finally {
    clearInterval(tick);
    button.disabled = false;
  }
}

/** The form that names a new pattern and picks which of the routine's settings it carries. */
function saveForm(form, { onSaved, close }) {
  const input = (placeholder, attrs = {}) =>
    el("input", { type: "text", placeholder, "data-nopersist": true, ...attrs });
  const title = input("a name, e.g. Mailbox watcher", { "data-pattern-title": "" });
  const summary = input("one line — what a routine on this pattern does", { "data-pattern-summary": "" });
  const whenToPick = input("optional — when to pick it");
  const fields = (form.payload.save_as_fields || []).map((key) =>
    ({ key, box: el("input", { type: "checkbox", checked: "", "data-nopersist": true }) }));
  const save = el("button", { type: "button", class: "btn primary", "data-pattern-save": "",
    onclick: submit }, "save pattern");

  async function submit() {
    const name = title.value.trim();
    if (!name || !summary.value.trim()) {
      toast("a pattern needs a name and a one-line summary", 3500, { error: true });
      return;
    }
    save.disabled = true;
    try {
      const saved = await form.saveAsPattern({ title: name, summary: summary.value.trim(),
        when: whenToPick.value.trim(), fields: fields.filter((f) => f.box.checked).map((f) => f.key) });
      catalogue = null;
      onSaved();
      close();
      toast(`saved as the pattern ${saved.pattern?.title || name} — this routine follows it now`, 5000);
    } catch (err) { toastError(err, 6000); save.disabled = false; }
  }

  const labelled = (label, node) => el("label", { class: "field" }, el("span", {}, label), node);
  return el("div", { class: "pb-form", "data-pattern-form": "" },
    el("div", { class: "muted small" },
      "The values this routine holds now become a new pattern in the library, which the "
      + "routine follows from then on. A pattern is never edited afterwards — a different set of values is saved as "
      + "another new one."),
    labelled("name", title), labelled("summary", summary), labelled("pick it when", whenToPick),
    el("details", { class: "pb-fields" },
      el("summary", { class: "small" }, `the ${fields.length} settings it carries`),
      el("div", { class: "pb-field-list" }, ...fields.map(({ key, box }) =>
        el("label", { class: "row small", style: "gap:6px" }, box,
          el("span", {}, form.meta(key)?.label || key),
          el("span", { class: "faint" }, describe(key, form.saved(key))))))),
    el("div", { class: "row", style: "gap:8px" }, save,
      el("button", { type: "button", class: "btn ghost", onclick: close }, "cancel")));
}

/** The library's patterns, each with a button that proposes following it. */
function followPicker(form, close) {
  const box = el("div", { class: "pb-picker", "data-pattern-picker": "" },
    el("div", { class: "muted small" }, "loading the library's patterns…"));
  loadPatterns().then((patterns) => box.replaceChildren(
    el("div", { class: "muted small" },
      "Following a pattern PROPOSES the values it carries that differ from this routine's. "
      + "Nothing changes until you accept them at the foot of the page."),
    ...patterns.map((p) => patternChoice(p, p.slug === form.pattern?.slug, () => follow(form, p, close))),
    el("div", { class: "row" },
      el("button", { type: "button", class: "btn ghost small", onclick: close }, "close")),
  )).catch((err) => box.replaceChildren(el("div", { class: "pb-error small" },
    `could not read the library's patterns: ${err.message}`)));
  return box;
}

function patternChoice(p, followed, propose) {
  return el("div", { class: `pb-choice${followed ? " current" : ""}`, "data-pattern": p.slug },
    el("div", { class: "pb-choice-main" },
      el("div", { class: "pb-choice-title" }, p.title,
        followed ? el("span", { class: "faint small" }, " · followed now") : null),
      el("div", { class: "prose small" }, p.summary),
      el("div", { class: "faint small" },
        `${p.workflow} · ${plural((p.followers || []).length, "routine")} follow it`)),
    followed ? null : el("button", { type: "button", class: "btn small", "data-propose": p.slug,
      onclick: propose }, "propose"));
}

async function follow(form, pattern, close) {
  if (!(await mayReplace(form, `Propose following ${pattern.title}?`, "propose"))) return;
  try {
    await form.follow(pattern.slug);
    close();
    toast(form.proposal ? `following ${pattern.title} is proposed — check the changes, then accept`
      : `${pattern.title} carries exactly this routine's values`, 5000);
  } catch (err) { toastError(err); }
}
