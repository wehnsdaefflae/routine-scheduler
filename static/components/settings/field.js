// A FIELD of the routine settings page: a control bound to the draft, with a note for each way its
// three values (saved, draft, pattern) depart from one another.
//   CHANGED  — the draft differs from what the routine holds: it waits on the person who accepts.
//   OVERRIDE — the saved value departs from the routine's pattern: structure, nothing waits on it.

import { el } from "/static/lib/util.js";
import { describe } from "/static/components/settings/digest.js";

/** What the draft changed, with the proposal's reasons and the way back. */
function changeNote(form, keys, changed, { labelled, noWas }) {
  const was = changed.length === 1 && !noWas ? describe(changed[0], form.saved(changed[0])) : null;
  return el("div", { class: "sf-note sf-note-change" },
    el("span", { class: "sf-mark" }, labelled ? `changed · ${changed.map(labelled).join(", ")}`
                                              : "changed"),
    was === null ? null : el("span", { class: "sf-was", title: was }, "was ", was),
    changed.map((key) => form.reason(key)).filter(Boolean)
      .map((reason) => el("span", { class: "sf-why prose" }, reason)),
    el("button", { type: "button", class: "sf-act", "data-revert": keys.join(" "),
      title: "put the saved value back", onclick: () => form.revert(changed) }, "revert"));
}

/** Where the saved value departs from the pattern, with the pattern's value one click away. */
function overrideNote(form, keys, over, { labelled }) {
  return el("div", { class: "sf-note sf-note-override" },
    el("span", { class: "sf-mark" }, "override"),
    el("span", { class: "sf-pat" }, `differs from ${form.pattern?.title || "its pattern"}`,
      over.map((key) => {
        const value = describe(key, form.patternValue(key));
        return el("span", { class: "sf-patval", title: value },
          `— ${labelled ? `its ${labelled(key)}` : "its value"}: `, value);
      })),
    over.every((key) => !form.draftOverride(key))
      ? el("span", { class: "sf-back" }, "matches the pattern once accepted")
      : el("button", { type: "button", class: "sf-act", "data-to-pattern": keys.join(" "),
          title: "set the draft to the pattern's value — accept to keep it",
          onclick: () => form.toPattern(over) }, "use the pattern's value"));
}

/** What accepting the draft would newly depart from. */
function departNote(form, departing) {
  return el("div", { class: "sf-note sf-note-depart" },
    `departs from ${form.pattern?.title || "its pattern"} once accepted — its value: `
    + departing.map((key) => describe(key, form.patternValue(key))).join("; "));
}

/**
 * fieldBlock(form, keys, build, { labels, noWas }) → { node, redraw }
 *
 * `build(value, set)` returns the control. For one key `value` is its draft value; for a list of
 * keys, edited as one decision, it is `{key: value}` and `set` takes the same shape. The control is
 * rebuilt only when a value moves from OUTSIDE it (a revert, a discard, an accept): rebuilding on an
 * edit destroys the control under the pointer. `redraw()` rebuilds it for a caller whose other
 * inputs moved. `labels` words the keys of a list; `noWas` leaves out the "was …" line.
 */
export function fieldBlock(form, keys, build, { labels = {}, noWas = false } = {}) {
  const multi = Array.isArray(keys);
  const list = multi ? keys : [keys];
  const labelled = multi && ((key) => labels[key] || form.meta(key)?.label?.toLowerCase() || key);
  const body = el("div", { class: "sf-body" });
  const notes = el("div", { class: "sf-notes" });
  const node = el("div", { class: "sf-field", "data-field": list.join(" ") }, notes, body);

  const drafted = () => Object.fromEntries(list.map((key) => [key, form.get(key)]));
  // The saved value is part of what a control was built from (a picker marks its staged rows against
  // it), so an accept rebuilds the control even where the draft did not move.
  const fingerprint = (values) => JSON.stringify(
    list.map((key) => [form.canon(key, values[key]), form.canon(key, form.saved(key))]));
  let built = null;

  // The edit is fingerprinted BEFORE it reaches the form, which repaints every reader at once: this
  // one must not take its own edit for a change from outside.
  function report(value) {
    const edit = multi ? Object.fromEntries(list.filter((key) => key in value)
      .map((key) => [key, value[key]])) : { [keys]: value };
    built = fingerprint({ ...drafted(), ...edit });
    form.setMany(edit);
  }
  function draw() {
    const values = drafted();
    built = fingerprint(values);
    body.replaceChildren(build(structuredClone(multi ? values : values[keys]), report));
  }
  function paint() {
    if (fingerprint(drafted()) !== built) draw();
    const changed = list.filter((key) => form.changed(key));
    const over = list.filter((key) => form.override(key));
    const departing = list.filter((key) => !form.override(key) && form.draftOverride(key));
    node.classList.toggle("sf-changed", changed.length > 0);
    node.classList.toggle("sf-override", over.length > 0);
    notes.replaceChildren(...[
      changed.length ? changeNote(form, list, changed, { labelled, noWas }) : null,
      over.length ? overrideNote(form, list, over, { labelled }) : null,
      changed.length && departing.length ? departNote(form, departing) : null,
    ].filter(Boolean));
  }

  draw();
  paint();
  form.subscribe(paint);
  return { node, redraw: () => { draw(); paint(); } };
}
