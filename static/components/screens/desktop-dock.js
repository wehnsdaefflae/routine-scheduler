// The desktop preview dock: the corner window onto an agent desktop. There may be none, one or
// several, and they come and go. So the dock is hidden while nothing runs, picks the most recently
// active desktop when it first finds one, and keeps THAT one while it lives: following the busiest at
// every poll would reconnect the frame each time.

import { el } from "/static/lib/util.js";
import { admittedSlot, mountScreenDock } from "/static/components/screens/dock.js";
import { DESKTOP } from "/static/components/screens/relay.js";
import { labelOf, loadDesktops, subscribeDesktops } from "/static/data/desktops-store.js";

/** What stands beside the title: the one desktop's name, or a select over several. `onPick()` hears
 *  the operator's choice, read off `picked`. */
function createSwitcher(onPick) {
  const only = el("span", { class: "sd-which" });
  const pick = el("select", { class: "sd-switch", "aria-label": "desktop to preview",
    title: "which desktop to preview" });
  pick.addEventListener("change", onPick);
  let offered = "";
  return {
    get picked() { return pick.value; },
    /** The node for these `desktops` with `current` chosen. */
    nodeFor(desktops, current) {
      if (desktops.length === 1) {
        only.textContent = labelOf(current);
        return only;
      }
      // By name, so the order holds while idle times move; and rebuilt only when the set changes,
      // because new options under an open <select> snap it shut.
      const byName = [...desktops].sort((a, b) => a.name.localeCompare(b.name));
      const names = byName.map((d) => d.name).join("\n");
      if (offered !== names) {
        pick.replaceChildren(...byName.map((d) => el("option", { value: d.name }, labelOf(d))));
        offered = names;
      }
      pick.value = current.name;
      return pick;
    },
  };
}

/** Mount the dock and show the Desktops nav link, where this instance has a desktop service. */
export async function initDesktopDock() {
  const slot = await admittedSlot("desktop-dock", { navId: "nav-desktops", prefix: DESKTOP,
    published: (status) => status.desktops });
  if (!slot) return;
  const dock = mountScreenDock(slot, { prefix: DESKTOP, label: "Desktop", page: "#/desktops",
    storageKey: "desktop-dock-open", frameTitle: "agent desktop (read-only)" });
  dock.setPresent(false);

  let shown = "";                 // the desktop's name, kept while it runs
  let latest = null;
  const switcher = createSwitcher(() => { shown = switcher.picked; paint(latest); });

  function paint(fleet) {
    if (fleet.error) return;      // a failed read says nothing about the desktops: keep the screen
    latest = fleet;
    // one still booting has no screen yet, and one without a usable token never will
    const live = (fleet.desktops || []).filter((d) => d.ready && d.vnc);
    const current = live.find((d) => d.name === shown) || live[0];   // most recently active first
    shown = current?.name || "";
    dock.setPresent(live.length > 0);
    dock.setSwitcher(current ? switcher.nodeFor(live, current) : null);
    dock.show(current ? { key: `${current.name}:${current.vnc}`, token: current.vnc } : null);
  }

  subscribeDesktops(paint);       // for the console's whole life
  loadDesktops();
}
