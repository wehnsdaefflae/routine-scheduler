// The remote-machine binding card: the instance's SSH-host catalog as checkboxes. A binding is a
// resource: the machines it names are the only ones a run can act on.

import { act, chip, el } from "/static/lib/util.js";

/** Edit the list of machine names `bound`, over the detail payload's `machine_catalog`. With
 *  `onSave(names)` the card carries its own save button; with `onChange(names)` it carries none and
 *  reports the whole list at every tick, to a caller that keeps a draft. */
export function machinesCard(catalog, bound, { onSave, onChange }) {
  const machines = catalog || [];
  const held = new Set(bound || []);
  const boxes = new Map();                       // machine name → its checkbox
  const current = () => [...boxes].filter(([, box]) => box.checked).map(([name]) => name);

  function row(name, ...about) {
    const box = el("input", { type: "checkbox", checked: held.has(name) });
    if (onChange) box.addEventListener("change", () => onChange(current()));
    boxes.set(name, box);
    return el("label", { class: "row", style: "margin:5px 0;gap:8px;cursor:pointer" },
      box, el("span", { style: "font-weight:600;min-width:110px" }, name), about);
  }

  const card = el("div", {},
    el("div", { class: "muted small", style: "margin-bottom:8px" },
      "Which boxes from the instance's catalog this may reach over SSH, through the ",
      el("code", {}, "remote"), " util. A binding is a RESOURCE: the machines it names are the "
      + "only ones a run can act on. Takes effect at the next run — for a conversation, its "
      + "next reply. Add machines in ",
      el("a", { href: "#/settings?section=machines" }, "Settings → Machines"), "."));
  if (!machines.length && !held.size) {
    card.append(el("div", { class: "muted small" }, "no machines in the catalog yet"));
    return card;
  }
  for (const m of machines) {
    const tags = (m.tags || []).length ? ` [${m.tags.join(", ")}]` : "";
    card.append(row(m.name,
      // a root login puts the run holding it under the root command check (root-check.js)
      m.root ? el("span", { "data-mach-root": "" }, chip("root", "failed")) : null,
      el("span", { class: "muted small" }, (m.description || `${m.user}@${m.host}`) + tags)));
  }
  // a binding whose machine left the catalog resolves to nothing, and stays visible to be cleared
  for (const name of held) {
    if (!boxes.has(name)) {
      card.append(row(name, el("span", { class: "small", style: "color:var(--warn)" },
        "not in the catalog — uncheck to clear")));
    }
  }
  if (onSave) {
    const save = el("button", { class: "btn primary" }, "save machines");
    save.onclick = () => act(save, () => onSave(current()), "machines saved");
    card.append(el("div", { class: "row mt" }, save));
  }
  return card;
}
