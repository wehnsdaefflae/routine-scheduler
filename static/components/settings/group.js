// A GROUP of the routine settings page: a fold of sections whose summary counts the changes and the
// overrides inside, so a closed one hides neither. Which groups are open is this browser's to keep.

import { el, storage } from "/static/lib/util.js";
import { plural } from "/static/lib/format.js";

//: Which groups this browser keeps open: a list of titles. An absent key is "no choice yet", which
//: an empty list is not.
const OPEN_KEY = "routine-settings-open";

function rememberedOpen() {
  try {
    const titles = JSON.parse(storage.get(OPEN_KEY));
    return Array.isArray(titles) ? new Set(titles) : null;
  } catch { return null; }
}

/** The changes and overrides among `keys`, counted — what a closed fold must not hide. */
function standingCounts(form, keys) {
  const changed = keys.filter((key) => form.changed(key)).length;
  const over = keys.filter((key) => form.override(key)).length;
  return [
    changed ? el("span", { class: "sf-count change", "data-group-changes": changed },
                 plural(changed, "change")) : null,
    over ? el("span", { class: "sf-count override" }, plural(over, "override")) : null,
  ].filter(Boolean);
}

/** A group's rarely needed sections, behind a summary that says what they hold NOW. */
function moreMenu(form, { title, sections, keys, digest }) {
  const line = el("span", { class: "rmore-digest" });
  const counts = el("span", { class: "sf-counts" });
  const paint = () => {
    line.textContent = digest();
    counts.replaceChildren(...standingCounts(form, keys));
  };
  paint();
  form.subscribe(paint);
  return el("details", { class: "rmore", "data-more": title },
    el("summary", { class: "rmore-head" }, el("span", { class: "rmore-word" }, "more"), line, counts),
    el("div", { class: "rmore-body" }, ...sections));
}

/**
 * settingsGroup({ form, title, hint, keys, open, sections, more, moreKeys, digest }) → <details>
 *
 * `sections` and `more` are flat lists of nodes (`settingsSection`'s, spread). `keys` are every field
 * the group edits, `moreKeys` those in its "more" menu, whose summary reads `digest()`. `open` is how
 * it arrives in a browser that has made no choice yet.
 */
export function settingsGroup({ form, title, hint, keys = [], open = false, sections = [],
                                more = [], moreKeys = [], digest = () => "" }) {
  const counts = el("span", { class: "sf-counts" });
  const group = el("details", { class: "rgroup", "data-group": title,
    open: rememberedOpen()?.has(title) ?? open },
    el("summary", { class: "rgroup-head" },
      el("span", { class: "rgroup-title" }, title),
      hint ? el("span", { class: "rgroup-hint" }, hint) : null,
      counts),
    el("div", { class: "rgroup-body" }, ...sections,
      more.length ? moreMenu(form, { title, sections: more, keys: moreKeys, digest }) : null));

  const paint = () => counts.replaceChildren(...standingCounts(form, keys));
  paint();
  form.subscribe(paint);
  // The stored list is read back off the page, so it is exactly what the page shows. A jump into a
  // group counts as opening it.
  group.addEventListener("toggle", () => {
    const host = group.parentElement;
    if (!host) return;
    storage.set(OPEN_KEY, JSON.stringify(
      [...host.querySelectorAll(":scope > details.rgroup[open]")].map((d) => d.dataset.group)));
  });
  return group;
}
