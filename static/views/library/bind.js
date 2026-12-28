// BINDING a rule to routines, from the rule's own page. A new rule binds nobody — which routines
// hold it is each one's config — so without this the only route is one settings card per routine,
// 33 of them on this instance, and the rule reaches no run at all.
//
// Additive only, like the route behind it: this picker binds and never unbinds. Unbinding stays on
// the routine's own page, where one routine is in front of you.

import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { el, toast, toastError } from "/static/lib/util.js";

/** The bind panel for rule `slug`: `{ node }`, mounted as the editor's `extra`. */
export function bindPanel(slug) {
  const node = el("div", { class: "panel bind-panel", "data-bind": slug },
    el("span", { class: "faint small" }, "reading the fleet…"));

  const checks = new Map();   // routine slug → its checkbox

  function row(name, held) {
    const box = el("input", { type: "checkbox", disabled: held ? "disabled" : null });
    if (!held) checks.set(name, box);
    return el("label", { class: "bind-row", "data-routine": name },
      held ? el("span", { class: "chip ok" }, "holds it") : box, " ", name);
  }

  async function bind(names) {
    const preview = await api(`/api/library/rules/${slug}/bind/preview`,
                              { method: "POST", body: { slugs: names } });
    if (!preview.gaining.length) { toast("every routine picked already holds it"); return false; }
    const ok = await confirmDialog(
      el("div", {},
        el("div", {}, `Bind "${slug}" to `
          + `${plural(preview.gaining.length, "routine", "routines")}?`),
        el("div", { class: "mt" }, preview.gaining.join(", ")),
        el("div", { class: "faint small mt" },
          "each picks it up at its next run; a run in flight is told while it runs. "
          + "This only adds — nothing a routine already holds is touched.")),
      { confirmLabel: "bind" });
    if (!ok) return false;
    const out = await api(`/api/library/rules/${slug}/bind`,
                          { method: "POST", body: { slugs: preview.gaining,
                                                    impact_digest: preview.digest } });
    toast(`bound to ${plural(out.bound.length, "routine", "routines")}`);
    return true;
  }

  async function paint() {
    // `/api/routines` answers a LIST of cards, not an object around one.
    const routines = await api("/api/routines");
    const names = (Array.isArray(routines) ? routines : []).map((r) => r.slug).filter(Boolean)
      .sort();
    const preview = await api(`/api/library/rules/${slug}/bind/preview`,
                              { method: "POST", body: { slugs: names } });
    const holds = new Set(preview.already);
    checks.clear();
    const button = el("button", { class: "btn small" }, "bind to the picked routines");
    button.onclick = async () => {
      const picked = [...checks].filter(([, box]) => box.checked).map(([name]) => name);
      if (!picked.length) { toast("pick a routine first"); return; }
      button.disabled = true;
      try { if (await bind(picked)) await paint(); }
      catch (err) { toastError(err, 5000); }
      finally { button.disabled = false; }
    };
    if (!names.length) {
      // An empty picker reads exactly like "no routines yet", which is why a wrong read of
      // /api/routines went unnoticed until a browser test looked for a row.
      node.replaceChildren(el("span", { class: "faint small", "data-bind-empty": "1" },
        "no routine to bind this to — the fleet read came back empty"));
      return;
    }
    node.replaceChildren(
      el("div", { class: "small" }, el("b", {}, "binds this rule to routines"),
        el("div", { class: "faint small" },
          `${plural(holds.size, "routine holds", "routines hold")} it now · `
          + "picking several binds them in one act")),
      el("div", { class: "bind-rows mt" }, names.map((name) => row(name, holds.has(name)))),
      el("div", { class: "row mt" }, button));
  }

  paint().catch(() => node.replaceChildren(
    el("span", { class: "faint small" }, "the fleet could not be read — bind from each routine")));
  return { node };
}
