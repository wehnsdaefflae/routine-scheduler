// The machine dock: the corner window onto the screens in the virtual machine. It stands whenever a
// routine or conversation has a screen there, whatever the machine is doing: a suspended machine, or one
// that cannot be asked, reads as that, never as nothing.
//
// It only looks: the preview holds nothing open, so it neither wakes the machine nor keeps it awake.

import { mountScreenDock } from "/static/components/screens/dock.js";
import { ownerLabel, whyNoScreen } from "/static/components/screens/machine-words.js";
import { MACHINE } from "/static/components/screens/relay.js";
import { loadMachine, subscribeMachine } from "/static/data/machine-store.js";
import { el, storage } from "/static/lib/util.js";

const PICK_KEY = "machine-dock-user";

/** The select over everybody with a screen: `{ node, set(rows, current) }`; `onPick(user)` hears a choice. */
function createSwitcher(onPick) {
  const pick = el("select", { class: "sd-switch", "aria-label": "screen to preview",
    title: "whose screen to preview", onchange: () => onPick(pick.value) });
  let offered = "";
  return {
    node: pick,
    set(rows, current) {
      const options = rows.map((row) =>
        [row.user, `${ownerLabel(row)}${row.working ? " · working" : ""}`]);
      const next = JSON.stringify(options);
      // new options under an open <select> snap it shut
      if (offered !== next && !(offered && document.activeElement === pick)) {
        pick.replaceChildren(...options.map(([value, label]) => el("option", { value }, label)));
        offered = next;
      }
      pick.value = current.user;
    },
  };
}

/** Mount the dock and the nav link; both appear with the first routine that uses the machine. */
export function initMachineDock() {
  const slot = document.getElementById("machine-dock");
  if (!slot) return;
  const dock = mountScreenDock(slot, { prefix: MACHINE, label: "Machine", page: "#/machine",
    storageKey: "machine-dock-open", frameTitle: "screen in the machine (read-only)",
    releaseOnPage: true, renewPass: true });
  dock.setPresent(false);
  const navLink = document.getElementById("nav-machine");

  let picked = storage.get(PICK_KEY) || "";     // the operator's own choice, which nothing moves
  let shown = "";                               // whose screen it shows without one
  let target = null;
  let latest = null;
  const switcher = createSwitcher((user) => {
    picked = user;
    storage.set(PICK_KEY, user);
    paint(latest);
  });

  /** The chosen one; without a choice the one shown while its screen lives, then the first that has
   *  one. The rows come with the working ones first. */
  function current(rows) {
    const named = (user) => rows.find((row) => row.user === user);
    const before = named(shown);
    return named(picked) || (before?.screen ? before : null) || rows.find((row) => row.screen)
      || before || rows[0];
  }

  function screenOf(machine, row) {
    // while the state is unknown a connection that stands is the best knowledge there is
    if (machine.state === "unknown" && target?.token && target.user === row.user) return target;
    const text = whyNoScreen(machine, row);
    return text ? { user: row.user, key: `${row.user}:${text}`, text }
                : { user: row.user, key: `${row.user}:${row.screen.token}`, token: row.screen.token };
  }

  function paint(machine) {
    latest = machine;
    const rows = machine.users.filter((row) => row.has_screen || row.screen);
    if (navLink) navLink.hidden = !machine.users.length;
    dock.setState(machine.state);
    dock.setPresent(rows.length > 0 || Boolean(machine.neverRead && !machine.refused));
    if (!rows.length) {
      dock.setSwitcher(null);
      target = machine.neverRead ? { key: "unread", text: whyNoScreen(machine, {}) } : null;
    } else {
      const row = current(rows);
      shown = row.user;
      switcher.set(rows, row);
      dock.setSwitcher(switcher.node);
      target = screenOf(machine, row);
    }
    dock.show(target);
  }

  subscribeMachine(paint);        // for the console's whole life
  loadMachine();
}
