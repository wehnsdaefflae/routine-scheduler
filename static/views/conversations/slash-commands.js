// Slash commands: the person runs the same actions and utils the assistant can. The catalog is read
// once, on first need, and again after a read that failed; the dropdown completes the message box, the
// panel lists everything.

import { api } from "/static/data/api.js";
import { el } from "/static/lib/util.js";

const MAX_UTIL_SUGGESTIONS = 10;

const mayComplete = (text) => text.startsWith("/") && !text.includes("\n");

/** What completes `text`, from the command catalog: `[{ label, hint, insert }]`. */
function suggestionsFor(text, catalog) {
  if (!mayComplete(text)) return [];
  const utilArg = text.match(/^\/util\s+(\S*)$/);
  if (utilArg) {
    return catalog.utils.filter((u) => u.name.startsWith(utilArg[1])).slice(0, MAX_UTIL_SUGGESTIONS)
      .map((u) => ({ label: `/util ${u.name}`, hint: u.summary, insert: `/util ${u.name} ` }));
  }
  if (text.includes(" ")) return [];
  return catalog.kinds.filter((k) => k.kind.startsWith(text.slice(1)))
    .map((k) => ({ label: k.usage, hint: k.summary, insert: `/${k.kind} ` }));
}

function helpRows(catalog) {
  const row = (usage, summary) => el("div", { class: "cmd-row" },
    el("code", {}, usage), el("span", { class: "muted small" }, summary));
  return [
    el("div", { class: "cmd-cap" },
      "actions — type / in the message box to autocomplete; the result shows here and the assistant sees it too"),
    ...catalog.kinds.map((k) => row(k.usage, k.summary)),
    el("div", { class: "cmd-cap" }, "global utils — /util <name> [args]"),
    ...catalog.utils.map((u) => row(u.usage || `/util ${u.name}`, u.summary))];
}

/** The command surface of the message box `input`: the dropdown and the reference panel to place, the
 *  button that opens the panel, `isCommand(text)`, and `onKey(e)` — true when the open dropdown took
 *  the key. */
export function slashCommands(slug, input) {
  let reading = null;
  const loadCatalog = () => {
    reading ??= api(`/api/conversations/${slug}/commands`).catch((err) => { reading = null; throw err; });
    return reading;
  };

  const suggests = el("div", { class: "cmd-suggest", hidden: true });
  let items = [];
  let selected = 0;

  function paint() {
    suggests.replaceChildren(...items.map((it, i) => el("div",
      { class: `cs-item${i === selected ? " on" : ""}`, onclick: () => accept(i) },
      el("code", {}, it.label), el("span", { class: "cs-hint" }, it.hint || ""))));
    suggests.hidden = !items.length;
  }
  function offer(next) { items = next; selected = 0; paint(); }
  function accept(i) {
    input.value = items[i].insert;
    offer([]);
    input.focus();
    update();
  }
  async function update() {
    if (!mayComplete(input.value)) { offer([]); return; }
    let catalog;
    try { catalog = await loadCatalog(); }
    catch { offer([]); return; }   // completing is a help; the next keystroke asks again
    offer(suggestionsFor(input.value, catalog));   // the box as it reads NOW, not before the read
  }
  input.addEventListener("input", update);

  const helpPanel = el("div", { class: "cmd-help", hidden: true });
  const helpBtn = el("button", { class: "btn small ghost",
    title: "slash commands — run the same actions and utils the assistant uses" }, "/ commands");
  helpBtn.onclick = async () => {
    if (helpPanel.hidden) {
      helpPanel.replaceChildren(...await loadCatalog().then(helpRows, (err) =>
        [el("div", { class: "cmd-cap" }, `commands unavailable — ${err.message}; open this again to retry`)]));
    }
    helpPanel.hidden = !helpPanel.hidden;
  };

  const keys = {
    ArrowDown: () => { selected = Math.min(items.length - 1, selected + 1); paint(); },
    ArrowUp: () => { selected = Math.max(0, selected - 1); paint(); },
    Tab: () => accept(selected),
    Enter: () => accept(selected),
    Escape: () => offer([]),
  };

  return {
    suggests, helpPanel, helpBtn,
    /** True when `text` leads with a known `/<kind>`: the engine executes it as a command. Throws when
     *  the catalog cannot be read: a command sent as prose would be answered, never run. */
    async isCommand(text) {
      const lead = text.trimStart().match(/^\/([a-z_]+)/);
      if (!lead) return false;
      const catalog = await loadCatalog().catch((err) => {
        throw new Error(`not sent — whether /${lead[1]} is a command could not be read (${err.message}); `
          + "send it again");
      });
      return catalog.kinds.some((k) => k.kind === lead[1]);
    },
    onKey(e) {
      if (suggests.hidden || !Object.hasOwn(keys, e.key)) return false;
      if (e.key !== "Escape") e.preventDefault();
      keys[e.key]();
      return true;
    },
  };
}
