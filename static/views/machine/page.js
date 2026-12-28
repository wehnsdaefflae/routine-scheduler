// The Machine page: the one virtual machine that routines share — what it is doing, who needs it, the
// screen of each of them, and its power. The corner dock is the read-only glance.

import { ownerLabel } from "/static/components/screens/machine-words.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { loadMachine, subscribeMachine } from "/static/data/machine-store.js";
import { relTime } from "/static/lib/format.js";
import { act, chip, el, emptyState, skeleton } from "/static/lib/util.js";
import { limitsPanel } from "/static/views/machine/limits.js";
import { userCard } from "/static/views/machine/user-card.js";

//: Each state in the run chip's colours, with what it means.
const STATES = {
  off: ["idle", "It starts when a run needs it, or when a screen is opened."],
  starting: ["starting", "It is starting."],
  running: ["running", "It is running."],
  suspending: ["idle", "Nobody needs it, so it is being suspended."],
  suspended: ["idle", "Nobody needs it, so it is suspended and takes no memory. It wakes where it left off."],
  failed: ["failed", "It could not be started or resumed. Power it off to clear it; the next run starts it again."],
  unknown: ["paused", "It could not be asked, so nothing below says what it is doing now."],
};

const KIND = { run: "a run", call: "a command", viewer: "its screen is being watched" };

const since = (epoch) => (epoch ? relTime(new Date(epoch * 1000)) : "");

function needWords(need) {
  const what = `${KIND[need.kind] || need.kind}${need.waiting ? ", waiting for the machine" : ""}`;
  return `${ownerLabel(need)} (${[what, since(need.since)].filter(Boolean).join(", ")})`;
}

/** The facts under the state, one per line; what the machine did not say has no line. */
function facts(m) {
  const line = (label, value) => (value ? el("li", {}, el("span", { class: "muted" }, `${label}: `), value) : null);
  const known = m.state !== "unknown";
  const suspend = m.last_suspend;
  return el("ul", { class: "mach-facts small" }, [
    known ? line("needed by", m.needed_by.length ? m.needed_by.map(needWords).join(" · ") : "nobody") : null,
    line("in this state since", known ? since(m.since) : ""),
    line("memory", known && m.memory_mb ? `${m.memory_mb} MB while it is awake` : ""),
    line("last suspended", suspend ? `${since(suspend.at)}, in ${suspend.seconds} s` : ""),
    line("last error", known ? m.last_error : ""),
    line("settings", m.settings_error),
  ].filter(Boolean));
}

/** Everybody a power-off ends something for, once each. */
function affected(m) {
  const inside = new Map(m.needed_by.map((need) => [need.user, need]));
  for (const row of m.users) if (row.logged_in && !inside.has(row.user)) inside.set(row.user, row);
  return [...inside.values()];
}

function statusPanel() {
  let machine = null;
  const mark = el("span", {});
  const means = el("span", { class: "small" });
  const error = el("div", { class: "small", role: "status" });
  const list = el("div", {});
  const off = el("button", { class: "btn small danger", type: "button" }, "power off");
  off.onclick = async () => {
    const hit = affected(machine);
    await act(off, async () => {
      const who = hit.length
        ? `This ends what these are doing in it now: ${hit.map(ownerLabel).join(", ")}.`
        : "Nobody is using it right now.";
      if (!(await confirmDialog(`Power off the machine? ${who} Programs and commands in it stop at once; `
        + "files are kept. The next run that needs it starts it again.", { confirmLabel: "power off" }))) return;
      try { await api("/api/machine/power-off", { method: "POST", body: { affected: hit.map((u) => u.user) } }); }
      finally { await loadMachine(); }
    });
    paint();
  };

  function paint() {
    const [tone, words] = STATES[machine.state] || STATES.unknown;
    mark.replaceChildren(chip(machine.state, tone));
    means.textContent = words;
    error.textContent = machine.error;
    list.replaceChildren(facts(machine));
    off.disabled = machine.state === "off" || machine.state === "unknown";
  }
  return {
    node: el("div", { class: "panel", "data-machine-status": "" },
      el("div", { class: "row mach-head" }, mark, means, el("span", { class: "row mach-acts" }, off)),
      error, list),
    update(next) { machine = next; paint(); },
  };
}

export async function render(view) {
  const status = statusPanel();
  const list = el("div", { class: "mach-list" });
  const limits = el("div", {}, skeleton(["60%"]));
  const body = el("div", { hidden: true }, status.node, el("h2", {}, "Who uses it"), list,
    el("h2", {}, "Limits"), limits);
  const waiting = el("div", { class: "mt" }, skeleton(["100%", "60%"]));
  view.append(el("div", { class: "page-head" },
    el("div", {}, el("h1", {}, "Machine"),
      el("div", { class: "sub" }, "One virtual machine that routines share, each as a user of its own. It "
        + "keeps them apart from this server, and only as well as a Linux user does from each other.")),
    el("a", { class: "btn small", href: "#/machine/network" }, "what it may reach")), waiting, body);

  const cards = new Map();          // user → its card
  const unsubscribe = subscribeMachine((machine) => {
    if (!list.isConnected) return;
    waiting.remove();
    body.hidden = false;
    status.update(machine);
    reconcile(list, cards, machine);
  });
  loadMachine();
  api("/api/settings/machine").then((s) => limits.replaceChildren(limitsPanel(s)),
    (err) => limits.replaceChildren(emptyState("✕", "Couldn't read the machine's limits", err.message)));
  return unsubscribe;
}

/** Bring `list` to the machine's users: drop who is gone, update the rest in place, append the new.
 *  Never re-ordered, since moving a frame reloads it. */
function reconcile(list, cards, machine) {
  const rows = machine.users;
  for (const [user, card] of cards) {
    if (!rows.some((row) => row.user === user)) { card.node.remove(); cards.delete(user); }
  }
  list.querySelector(":scope > .empty")?.remove();
  if (!rows.length) {
    list.append(machine.neverRead
      ? emptyState("◌", "Who uses it is unknown", machine.error)
      : emptyState("◌", "No routine uses the machine",
        "A routine's settings say where its commands run and whether it has a screen, under "
        + "“Where it runs”."));
    return;
  }
  for (const row of rows) {
    if (!cards.has(row.user)) {
      const card = userCard(row);
      cards.set(row.user, card);
      list.append(card.node);
    }
    cards.get(row.user).update(machine, row);
  }
}
