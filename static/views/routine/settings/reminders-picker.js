// Which of the library's SHARED REMINDERS this routine takes on. A shared reminder holds an action
// matching its pattern before it runs, so the run decides again with the consequence in front of
// it. Each row shows that pattern and consequence: an id says nothing a person can decide on.

import { el } from "/static/lib/util.js";

/**
 * remindersPicker({ available, value, set }) → node
 * `available` is the library's shared reminders (GET /api/library → `reminders`: {id, regex,
 * description}); `value` the draft list of ids; `set(ids)` reports an edit.
 */
export function remindersPicker({ available = [], value = [], set }) {
  const chosen = new Set(value);
  const known = new Set(available.map((r) => r.id));
  const rowFor = (r, missing = false) => {
    const box = el("input", { type: "checkbox", checked: chosen.has(r.id) ? "" : null,
      "data-nopersist": true,
      onchange: () => { if (box.checked) chosen.add(r.id); else chosen.delete(r.id); set([...chosen]); } });
    return el("label", { class: `rem-row${missing ? " missing" : ""}`, "data-reminder": r.id },
      box,
      el("div", { class: "rem-main" },
        el("div", { class: "rem-head" }, el("code", { class: "rem-id" }, r.id)),
        missing
          ? el("div", { class: "small tr-warn" }, "no longer in the library — untick to clear it")
          : el("div", { class: "rem-body" },
              el("div", { class: "rem-when small" }, "holds an action matching ",
                el("code", {}, r.regex)),
              el("div", { class: "rem-why prose small" }, r.description || ""))));
  };
  const stale = [...chosen].filter((id) => !known.has(id)).map((id) => ({ id }));
  return el("div", { class: "rem-picker", "data-reminders-picker": "" },
    available.length || stale.length
      ? el("div", { class: "rem-list" },
          ...available.map((r) => rowFor(r)), ...stale.map((r) => rowFor(r, true)))
      : el("div", { class: "muted small" },
          "the library curates no shared reminders yet — a run proposes one with its approval; "
          + "they are removed on the Library page"));
}
