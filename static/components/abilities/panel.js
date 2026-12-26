// The abilities panel: one card per conduct doc held, with everything that ability needs inside it,
// over a catalogue of the docs that are not. A doc is the switch for the capabilities it requires.
//
// The addresses this folder stamps are landing sites other modules aim at (the FIX map in
// views/routine/remedies.js), so renaming one is an edit there too:
//   [data-ability="<slug>"]       a card or catalogue row (card.js); "(uncovered)" is the card of
//                                 loose ones (orphans.js)
//   [data-orphan="<class:name>"]  one loose capability's row (orphans.js)
//   [data-drop="<class:name>"]    the BUTTON that drops it or takes the drop back (orphans.js),
//                                 present only where pressing it does something

import { act, el } from "/static/lib/util.js";
import { abilityCard, availableRow } from "/static/components/abilities/card.js";
import { availableSection, markStaged } from "/static/components/abilities/catalogue.js";
import { createDraft, readSurface } from "/static/components/abilities/model.js";
import { uncoveredCard } from "/static/components/abilities/orphans.js";
import { settingsCard } from "/static/components/abilities/settings.js";

/**
 * Edit `permissions` (the conduct docs, `active` where held) and `capabilities.active` (the mapping).
 * Returns `{ node, value() }`; `value()` is `{active: [slug], capabilities}`.
 *   onSave(value)    the panel carries its own save button
 *   onChange(value)  it carries none, and reports every change to a caller that keeps a draft
 *   saved            with a draft: `{permissions, capabilities}` as the routine HOLDS them, which is
 *                    what the sections are built from and a staged row is marked against
 *   surface          the setup surface; without one a card shows the doc's own requirements alone
 */
export function abilitiesPanel(permissions, capabilities, { onSave, onChange, saved, surface } = {}) {
  const docs = permissions || [];
  const draft = createDraft(docs, capabilities?.active, saved);
  const panel = { draft, surface: readSurface(surface?.nodes), changed: () => report(), rebuild };
  let rows = [];                                 // [{doc, node, box}] as rendered now
  const host = el("div", { class: "ability-panel" });
  // Built once and re-appended: the uncovered card is rebuilt inside its slot at every change, and
  // the settings' own dials must survive one.
  const uncovered = el("div", { class: "mt" });
  const settings = [el("div", { class: "lbl" }, "Settings"), settingsCard({
    settings: draft.settings, changed: panel.changed })];

  /** Mark the staged rows. The uncovered card is rebuilt with them: what it offers is decided by the
   *  docs ticked above it, and a stale row would offer a drop the save then reverses. */
  function repaint() {
    for (const { doc, node, box } of rows) {
      const wanted = draft.holds(doc);
      markStaged(node, { held: draft.held(doc), wanted });
      box.checked = wanted;
    }
    uncovered.replaceChildren(...[uncoveredCard(panel)].filter(Boolean));
  }

  function render() {
    if (!docs.length) {
      host.replaceChildren(el("div", { class: "muted" }, "no permissions in the library"), ...settings);
      return;
    }
    const build = (doc, make) => {
      const row = { doc, ...make(doc, panel) };
      rows.push(row);
      return row.node;
    };
    rows = [];
    const held = docs.filter(draft.held);
    const rest = docs.filter((doc) => !draft.held(doc));
    host.replaceChildren(
      el("div", { class: "lbl" }, `Holds · ${held.length}`),
      held.length
        ? el("div", { class: "abilities" }, held.map((doc) => build(doc, abilityCard)))
        : el("div", { class: "set-desc muted small" },
            "this routine holds no conduct permissions — it can read, write in its own dir and "
            + "call ungated utils, nothing more"),
      uncovered, ...settings);
    if (rest.length) {
      host.append(availableSection(rest.length,
        el("div", { class: "set-desc muted small", style: "margin:-4px 0 8px" },
          "switching one on switches on the capabilities it needs; it moves up once saved"),
        el("div", { class: "avail" }, rest.map((doc) => build(doc, availableRow)))));
    }
    repaint();
  }

  // Building the panel is not an edit: only these two report.
  function report() { repaint(); onChange?.(draft.value()); }
  function rebuild() { render(); onChange?.(draft.value()); }

  render();
  let footer = null;
  if (onSave) {
    const save = el("button", { class: "btn primary" }, "save permissions");
    save.onclick = () => act(save, () => onSave(draft.value()));
    footer = el("div", { class: "row mt" }, save);
  }
  return { node: el("div", {}, host, footer), value: draft.value };
}
