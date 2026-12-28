// The network page of the virtual machine: what the commands of every routine in it may reach. The page
// edits a draft; the server judges it as it is typed and says what it would mean; the save is the one
// thing that changes the rule.

import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { loadMachine, subscribeMachine } from "/static/data/machine-store.js";
import { newestRead } from "/static/lib/latest.js";
import { act, el, emptyState, skeleton } from "/static/lib/util.js";
import { networkBlocked } from "/static/views/machine/network-blocked.js";
import { networkRows } from "/static/views/machine/network-rows.js";
import { gatewayWords, inForce, MODES, reachSentence, switchQuestion }
  from "/static/views/machine/network-words.js";

const RULE = "/api/settings/machine/network";
const TYPING_MS = 250;       // the pause in typing after which the draft is judged

export async function render(view) {
  const box = el("div", { class: "mt" }, skeleton(["100%", "60%", "80%"]));
  view.append(el("div", { class: "page-head" },
    el("div", {}, el("h1", {}, "What the machine may reach"),
      el("div", { class: "sub" }, "One rule for the commands of every routine that runs in the virtual "
        + "machine. It is enforced outside the machine, where nothing running in it can change it."))), box);
  let saved;
  try { saved = await api(RULE); }
  catch (err) {
    box.replaceChildren(emptyState("✕", "Couldn't read the network rule", err.message));
    return undefined;
  }
  if (!box.isConnected) return undefined;
  return networkEditor(box, saved);
}

/** The editor over the rule as `saved`; returns the page's teardown. */
function networkEditor(box, saved) {
  let mode = saved.mode;
  let judged = saved;            // the server's reading of the draft, null while it is not known
  let machine = null;
  let typing = null;
  const checks = newestRead();
  const rows = networkRows({ onEdit: () => edited({ pause: true }) });

  const blocked = networkBlocked({ onAdd: (target) => rows.add(target) });
  const problem = el("div", {});
  const force = el("div", { class: "net-force small", role: "status" });
  const preview = el("div", { class: "panel", "data-net-preview": "", role: "status" });
  const choice = modeChoice(choose);
  const shortcuts = el("div", { class: "row net-add" });
  const bar = saveBar({ onSave: save, onDiscard: () => adopt(saved) });

  const draftKey = (of) => JSON.stringify([of.mode, of.entries.map((r) => [r.entry, r.note])]);
  const savedKey = () => draftKey({ mode: saved.mode,
    entries: saved.entries.map((r) => ({ entry: r.entry || r.text, note: r.note })) });
  // a rule that cannot be read has to be replaced, also by one that reads the same
  const isChanged = () => Boolean(saved.problem) || draftKey({ mode, entries: rows.entries() }) !== savedKey();

  function paint() {
    problem.replaceChildren(...(saved.problem ? [el("div", { class: "panel err", "data-net-problem": "" },
      el("strong", {}, "The saved rule cannot be read, so nothing runs in the machine."),
      el("div", { class: "small mt" }, saved.problem),
      el("div", { class: "small mt" }, "Correct what is marked below and save: that replaces it."))] : []));
    choice.set(mode);
    preview.replaceChildren(...previewNodes(judged, { mode, changed: isChanged() }));
    bar.set({ changed: isChanged(), ready: Boolean(judged?.ok) });
    if (machine) {
      const { tone, text } = saved.problem ? { tone: "", text: "" } : inForce(machine, saved);
      force.textContent = text;
      force.dataset.tone = tone;
      blocked.show(machine, { mode, listed: rows.texts() });
    }
  }

  /** Take over a rule from the server, and drop the draft. */
  function adopt(rule) {
    clearTimeout(typing);
    checks.begin();
    saved = judged = rule;
    mode = rule.mode;
    rows.set(rule.entries);
    paint();
  }

  function edited({ pause = false } = {}) {
    judged = null;
    clearTimeout(typing);
    checks.begin();              // an answer on its way is about an older draft
    typing = setTimeout(check, pause ? TYPING_MS : 0);
    paint();
  }

  async function check() {
    const isNewest = checks.begin();
    let answer;
    try { answer = await api(`${RULE}/check`, { method: "POST", body: { mode, entries: rows.texts() } }); }
    catch (err) { answer = { ok: false, entries: [], reach: null, failed: err.message }; }
    if (!isNewest()) return;
    judged = answer;
    if (!answer.failed) rows.show(answer.entries);
    paint();
  }

  /** The other mode, once the person has read what it opens and closes. */
  async function choose(next) {
    if (next === mode) return;
    // a rule without a readable mode has none to switch from
    if (mode && !(await confirmDialog(switchQuestion(next, rows.texts()),
      { confirmLabel: "switch", danger: next === "block" }))) {
      choice.set(mode);
      return;
    }
    mode = next;
    edited();
  }

  async function save(btn) {
    const sent = { mode, entries: rows.entries() };
    const stored = await act(btn, () => api(RULE, { method: "PUT", body: sent }), "network rule saved");
    if (!stored || !box.isConnected) return;
    if (draftKey({ mode, entries: rows.entries() }) === draftKey(sent)) adopt(stored);
    else {                       // what was typed while the save was out is a draft over the new rule
      saved = stored;
      edited();
    }
    loadMachine();
  }

  shortcuts.append(
    el("button", { class: "btn small", type: "button", onclick: () => rows.add() }, "+ add an entry"),
    ...saved.gateways.map((g) => el("button", { class: "btn small", type: "button",
      "data-gateway": g.entry, disabled: Boolean(g.warning), title: g.warning || g.entry,
      onclick: () => {
        if (!rows.texts().includes(g.entry)) rows.add(g.entry, `model gateway: ${g.name}`);
      } }, `+ model gateway: ${g.name}`)));
  box.replaceChildren(problem, force, choice.node,
    el("h2", {}, "The list"),
    el("div", { class: "panel" },
      el("p", { class: "set-desc muted small" }, "An entry is one address, a range of addresses, or a host "
        + "name. A host name is looked up again and again while the rule holds, and stands for every "
        + "service at its address."),
      rows.node, shortcuts),
    el("h2", {}, "What this means"), preview,
    el("h2", {}, "Blocked in the last day"), blocked.node,
    el("p", { class: "muted small" }, "A routine's screen in the machine has a link of its own, which "
      + "reaches the internet and never the home network. This rule does not change it."),
    bar.node);
  adopt(saved);
  const unsubscribe = subscribeMachine((snapshot) => { machine = snapshot; paint(); });
  loadMachine();
  return () => { clearTimeout(typing); checks.dispose(); unsubscribe(); };
}

/** The mode as two cards, one chosen: `{ node, set(mode) }`. */
function modeChoice(onChoose) {
  const inputs = {};
  const card = ([key, { title, means }]) => {
    inputs[key] = el("input", { type: "radio", name: "machine-network-mode", value: key,
      "data-nopersist": "", onchange: () => onChoose(key) });
    return el("label", { class: "net-mode", "data-mode": key }, inputs[key],
      el("span", {}, el("strong", {}, title), el("span", { class: "muted small" }, means)));
  };
  const node = el("div", { class: "net-modes", role: "radiogroup", "aria-label": "network mode" },
    Object.entries(MODES).map(card));
  return { node, set(mode) { for (const [key, input] of Object.entries(inputs)) input.checked = key === mode; } };
}

/** The preview's content for what the server made of the draft. */
function previewNodes(judged, { mode, changed }) {
  const say = (text) => [el("div", { class: "muted" }, text)];
  if (!judged) return say("checking…");
  if (judged.failed) return say(`The rule could not be checked: ${judged.failed}`);
  if (!mode) return say("Choose above whether the list is what is allowed or what is blocked.");
  if (!judged.reach) return say("Correct the marked entries to see what the rule means.");
  const { reach } = judged;
  return [
    el("div", { class: reach.nothing ? "net-nothing" : "", "data-net-reach": "" }, reachSentence(reach)),
    reach.nothing ? el("div", { class: "small mt" }, reach.mode === "allow"
      ? `${changed ? "Saved like this, every" : "Every"} command that needs the network fails there. Add what `
        + "the routines need to the list, the model gateway first."
      : "The list blocks every address there is.") : null,
    reach.gateways.length ? el("ul", { class: "net-gateways small" }, reach.gateways.map((g) =>
      el("li", { "data-verdict": g.verdict }, `Model gateway ${gatewayWords(g)}`))) : null,
  ].filter(Boolean);
}

/** The one place the rule is saved from: `{ node, set({ changed, ready }) }`. */
function saveBar({ onSave, onDiscard }) {
  const save = el("button", { class: "btn primary", type: "button" }, "save the rule");
  const discard = el("button", { class: "btn", type: "button", onclick: onDiscard }, "discard");
  save.onclick = () => onSave(save);
  const words = el("span", { class: "small" });
  return {
    node: el("div", { class: "row mt net-save" }, save, discard, words),
    set({ changed, ready }) {
      save.disabled = !changed || !ready;
      discard.disabled = !changed;
      words.textContent = changed ? "Not saved yet. The machine keeps the rule it has." : "";
    },
  };
}
