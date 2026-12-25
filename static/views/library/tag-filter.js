// The Library's tag filter: the tags in force as removable chips, and one autosuggest input that
// offers the rest.

import { el, tagChip } from "/static/lib/util.js";

/** Draw the filter into `bar`. `known` is every tag the library uses, `active` the caller's live
 *  Set, which this mutates and then calls `onChange()`. */
export function renderTagFilter(bar, { known, active, onChange }) {
  bar.replaceChildren();
  if (!known.length) return;
  const changed = () => { onChange(); renderTagFilter(bar, { known, active, onChange }); };

  const input = el("input", { type: "search", list: "lib-tag-suggest",
    placeholder: active.size ? "add tag…" : "filter by tag…",
    style: "width:170px", "data-tag-filter": "", "data-nopersist": true });
  const commit = () => {
    const typed = input.value.trim().toLowerCase();
    const tag = known.find((t) => t.toLowerCase() === typed);
    if (!tag) return;                       // only real tags filter — free text is a typo
    active.add(tag);
    input.value = "";                       // the redraw removes this input: leave no late change
    changed();
  };
  input.onchange = commit;                  // a datalist pick fires change
  input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); commit(); } };

  bar.append(el("span", { class: "lbl" }, "filter"),
    ...[...active].map((t) => tagChip(t, {
      active: true, onClick: () => { active.delete(t); changed(); } })),
    input,
    el("datalist", { id: "lib-tag-suggest" },
      known.filter((t) => !active.has(t)).map((t) => el("option", { value: t }))));
  if (active.size) bar.append(el("button", { class: "btn ghost small",
    onclick: () => { active.clear(); changed(); } }, "clear"));
}
