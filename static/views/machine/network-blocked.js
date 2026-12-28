// What the network rule kept the routines from reaching in the last day, on the page where the rule is
// made. An entry goes from here into the draft by a click; nothing here changes the rule.

import { ownerLabel } from "/static/components/screens/machine-words.js";
import { plural, relTime } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const SHOWN = 30;              // targets listed before the rest is only counted

/** The machine's rows by target, the last blocked first: `{ to, ports, who, at }`. */
function byTarget(rows) {
  const targets = new Map();
  for (const row of rows) {    // they come newest first, so a target's first row is its last attempt
    const known = targets.get(row.to) || { to: row.to, ports: new Set(), who: new Set(), at: row.at };
    if (row.port) known.ports.add(row.port);
    known.who.add(ownerLabel(row));
    targets.set(row.to, known);
  }
  return [...targets.values()];
}

/**
 * networkBlocked({ onAdd }) → { node, show(machine, { mode, listed }) }
 *
 * `onAdd(target)` hears the click that wants a target in the list, offered while the draft allows
 * only what is listed and does not list it yet.
 */
export function networkBlocked({ onAdd }) {
  const node = el("div", { class: "panel", "data-net-blocked": "" });
  let painted = "";

  function line(target, { mode, listed }) {
    const what = `${target.to}${target.ports.size ? ` (${[...target.ports].join(", ")})` : ""}`;
    return el("li", { class: "net-blocked", "data-target": target.to },
      el("span", { class: "mono" }, what),
      el("span", { class: "muted small" }, `${[...target.who].join(", ")}, ${relTime(target.at)}`),
      mode === "allow" && !listed.includes(target.to)
        ? el("button", { class: "btn small", type: "button", onclick: () => onAdd(target.to) }, "+ add to the list")
        : null);
  }

  function content(net, draft) {
    const say = (text, tone = "muted") => [el("div", { class: `${tone} small` }, text)];
    if (!net) return say("What was blocked is not known: the machine gives no answer.");
    if (net.blocked_error) return say(`What was blocked cannot be read: ${net.blocked_error}`, "net-nothing");
    const targets = byTarget(net.blocked || []);
    if (!targets.length) return say("Nothing was blocked in the last day.");
    const rest = targets.length - SHOWN;
    return [el("ul", { class: "net-blocked-list" }, targets.slice(0, SHOWN).map((t) => line(t, draft))),
      ...(rest > 0 ? say(`and ${plural(rest, "other target")}`) : [])];
  }

  return {
    node,
    show(machine, draft) {
      const net = machine.state === "unknown" ? null : machine.network;
      // the page is read every few seconds: what did not change keeps its focus
      const key = JSON.stringify([net && [net.blocked, net.blocked_error,
        (net.blocked || []).map((row) => relTime(row.at))], draft]);
      if (key === painted) return;
      painted = key;
      node.replaceChildren(...content(net, draft));
    },
  };
}
