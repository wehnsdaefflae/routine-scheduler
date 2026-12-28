// The WHERE IT RUNS group: whether the routine's commands run in the Landlock jail or in the virtual
// machine, and, apart from that, whether it has a screen in the machine.
//
// The screen is a permission, with the capabilities that permission requires. The Abilities group shows
// the same draft, so a change here is a change there.

import { createDraft, requirements } from "/static/components/abilities/model.js";
import { fieldBlock } from "/static/components/settings/field.js";
import { settingsGroup } from "/static/components/settings/group.js";
import { isolationControl, SHARED_MACHINE } from "/static/components/settings/isolation.js";
import { settingsSection } from "/static/components/settings/section.js";
import { el } from "/static/lib/util.js";

const SCREEN = "desktop-sessions";

export function whereGroup(ctx) {
  const { form } = ctx;
  const place = fieldBlock(form, "isolation", (value, set) => isolationControl(value, { onChange: set }));
  return settingsGroup({
    form, title: "Where it runs", keys: ["isolation"],
    hint: "the jail or the virtual machine, and a screen",
    sections: [
      ...settingsSection({ title: "Commands", id: "where" },
        [SHARED_MACHINE, " ", el("a", { href: "#/machine/network" }, "What the machine may reach"),
         " is one rule for every routine in it."], place.node),
      ...settingsSection({ title: "Screen", id: "machine-screen" },
        "A desktop in the virtual machine, for programs that need a screen. It is the routine's own, "
        + "you can watch it and take the keyboard, and it does not depend on where its commands run.",
        screenSwitch(ctx)),
    ],
  });
}

/** The switch, over the draft of the permissions and the capabilities. */
function screenSwitch({ d, form, onDetail }) {
  const box = el("input", { type: "checkbox", "data-machine-screen": "", "data-nopersist": "" });
  const mark = el("span", { class: "sf-mark" }, "changed");
  const missing = el("div", { class: "muted small mt" },
    `The library has no permission “${SCREEN}”, so no routine can be given a screen.`);
  const holds = (slugs) => (slugs || []).includes(SCREEN);
  const known = () => (d.permissions || []).some((doc) => doc.slug === SCREEN);

  box.onchange = () => {
    const held = new Set(form.get("permissions") || []);
    const docs = (d.permissions || []).map((doc) => ({ ...doc, active: held.has(doc.slug) }));
    const draft = createDraft(docs, form.get("capabilities") || {});
    const doc = docs.find((one) => one.slug === SCREEN);
    draft.toggle(doc, box.checked);
    // off takes its capabilities along, except those another permission rests on
    if (!box.checked) {
      for (const need of requirements(doc)) if (!draft.isRequired(need)) draft.turn(need, false);
    }
    const next = draft.value();
    // a permission the library no longer has is not this switch's to drop
    const unlisted = [...held].filter((slug) => !docs.some((one) => one.slug === slug));
    form.setMany({ permissions: [...next.active, ...unlisted], capabilities: next.capabilities });
  };

  function paint() {
    box.checked = holds(form.get("permissions"));
    box.disabled = !known();
    missing.hidden = known();
    mark.hidden = box.checked === holds(form.saved("permissions"));
  }
  paint();
  form.subscribe(paint);
  onDetail(paint);
  return el("div", {},
    el("label", { class: "row", style: "gap:8px" }, box, el("span", {}, "a screen in the machine"), mark), missing);
}
