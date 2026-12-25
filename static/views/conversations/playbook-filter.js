// The playbook list's FINDER: a search box and the tag chips above the rows
// (views/conversations/playbook-picker.js). It owns no rows; it answers `matches(p)` and calls back
// whenever its answer changed, so the picker repaints from one predicate.
//
// A query matches when EVERY word it holds is found in the playbook's title, slug, `when`,
// axis or tags, so "latex grant" narrows rather than widens. A tag chip is a single toggle:
// picking a second tag replaces the first, because two tags ANDed over a dozen playbooks
// usually leaves nothing. Only tags two or more playbooks share become chips: a tag carried
// by one playbook is a label, not a way to sort the library, and it stays findable by typing.

import { el } from "/static/lib/util.js";

const words = (s) => String(s || "").toLowerCase().split(/\s+/).filter(Boolean);

const haystack = (p) => [p.title, p.slug, p.when, p.axis, ...(p.tags || [])]
  .filter(Boolean).join(" ").toLowerCase();

//: the fewest playbooks a tag must label to be offered as a chip
const CHIP_FLOOR = 2;

export function playbookFilter(playbooks, onChange, onEnter) {
  let query = [];
  let tag = "";

  const counts = new Map();
  for (const p of playbooks) {
    for (const t of new Set((p.tags || []).filter(Boolean))) {
      counts.set(t, (counts.get(t) || 0) + 1);
    }
  }
  const shared = [...counts].filter(([, n]) => n >= CHIP_FLOOR)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

  const find = el("input", { type: "search", class: "pb-find",
    placeholder: "find a playbook — what you want done, or a tag",
    "aria-label": "find a playbook" });
  find.oninput = () => { query = words(find.value); onChange(); };
  find.onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); onEnter(); }
    if (e.key === "Escape" && find.value) {
      e.stopPropagation();
      find.value = ""; query = []; onChange();
    }
  };

  const chips = shared.map(([t, n]) => {
    const chip = el("button", { type: "button", class: "pb-chip", "data-pb-tag": t,
      "aria-pressed": "false", title: `${n} playbooks tagged “${t}”` },
    t, el("span", { class: "pb-chip-n" }, String(n)));
    chip.onclick = () => {
      tag = tag === t ? "" : t;
      for (const c of chips) c.setAttribute("aria-pressed", String(c.dataset.pbTag === tag));
      onChange();
    };
    return chip;
  });

  return {
    node: el("div", { class: "pb-finder" }, find,
      chips.length ? el("div", { class: "pb-chips" }, ...chips) : null),
    focus() { find.focus(); },
    matches(p) {
      if (tag && !(p.tags || []).includes(tag)) return false;
      const hay = haystack(p);
      return query.every((w) => hay.includes(w));
    },
    get active() { return Boolean(tag || query.length); },
  };
}
