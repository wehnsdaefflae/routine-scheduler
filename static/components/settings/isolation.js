// Where the commands of a routine or conversation run: the same choice on the routine page, in a
// conversation's header and before a conversation starts.

import { el, toast, toastError } from "/static/lib/util.js";

const PLACES = {
  landlock: ["Landlock jail", "Commands run on this server, as its own user, and reach only the folders this "
    + "was given."],
  vm: ["Virtual machine", "Commands run in a machine of their own on this server, with only those folders "
    + "in it, and reach only the network the machine may reach."],
};

/** What sharing one machine means, in one sentence. */
export const SHARED_MACHINE = "There is one machine for all: each routine is a user of its own in it, so "
  + "they are kept apart as well as users of one Linux computer are, and share its memory, its network "
  + "rule and its restarts.";

/** The place as a word, for a summary line. */
export const placeWord = (value) => PLACES[value]?.[0] || String(value || "unknown");

/** The choice as two cards. `onChange(place)` reports to a caller that keeps a draft; `onSave(place)`
 *  writes at once, and a refused write puts the choice back on the place still held. */
export function isolationControl(value, { onChange, onSave } = {}) {
  let held = value;
  const name = `isolation-${crypto.randomUUID?.() || Math.random()}`;
  const inputs = Object.keys(PLACES).map((place) => el("input", { type: "radio", name, value: place,
    checked: place === held, "data-nopersist": "", onchange: () => pick(place) }));

  async function pick(place) {
    onChange?.(place);
    if (!onSave) return;
    try {
      await onSave(place);
      held = place;
      toast(`commands run in the ${placeWord(place)}`);
    } catch (err) {
      for (const input of inputs) input.checked = input.value === held;
      toastError(err);
    }
  }
  return el("div", { class: "net-modes", role: "radiogroup", "aria-label": "where commands run",
    "data-isolation": "" }, inputs.map((input) => {
    const [title, means] = PLACES[input.value];
    return el("label", { class: "net-mode" }, input,
      el("span", {}, el("strong", {}, title), el("span", { class: "muted small" }, means)));
  }));
}
