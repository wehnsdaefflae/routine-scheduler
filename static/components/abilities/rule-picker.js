// The general-rule picker: the rules a routine or a conversation practises, over a catalogue of the
// rest grouped by what they are for. Only the SET belongs to the subject; the prose is one library
// copy. It paints and reports; the caller owns the write.

import { act, el, toast } from "/static/lib/util.js";
import {
  availableEntry, availableSection, markStaged,
} from "/static/components/abilities/catalogue.js";
import { docExpander } from "/static/components/abilities/doc-expand.js";
import { effectLine } from "/static/components/abilities/effect-line.js";

//: Tag keywords → the group a rule is listed under: a reading aid over library metadata, never a
//: schema the library has to satisfy. The rest is "Other".
const GROUPS = [
  ["Working with you", ["conduct", "ask", "user", "communication", "teaching", "reporting"]],
  ["Getting it right", ["verification", "evidence", "review", "testing", "quality", "research"]],
  ["Changing things", ["git", "safety", "undo", "change", "authoring", "code", "error"]],
  ["Keeping a record", ["record-keeping", "memory", "decisions", "publishing", "web", "ui"]],
];

function groupFor(rule) {
  const tags = (rule.tags || []).map((tag) => String(tag).toLowerCase());
  const group = GROUPS.find(([, words]) => tags.some((tag) => words.some((w) => tag.includes(w))));
  return group ? group[0] : "Other";
}

/** `rules` as [[group, rules]], in the groups' order, empty ones left out. */
function grouped(rules) {
  return [...GROUPS.map(([name]) => name), "Other"]
    .map((name) => [name, rules.filter((rule) => groupFor(rule) === name)])
    .filter(([, members]) => members.length);
}

/** The offer to withdraw an unbound rule's TEXT from the running context as well: a dearer choice than
 *  the unbind, so it stands beside a staged one and nowhere else, and is unticked when it goes. */
function eraseOffer() {
  const box = el("input", { type: "checkbox", "data-nopersist": true });
  const node = el("label", { class: "rule-erase", hidden: true },
    box,
    el("span", {}, "also withdraw their text from the running context"),
    el("span", { class: "muted small" },
      " — telling the run they no longer bind is enough on its own; erasing rewrites the "
      + "conversation and loses the prompt cache from that point, which costs tokens and "
      + "latency on the next turn"));
  return {
    node,
    get chosen() { return box.checked; },
    show(offered) {
      node.hidden = !offered;
      if (!offered) box.checked = false;
    },
  };
}

/**
 * Pick from `available` ([{slug, summary, tags, effect}]) with `held` ([slug]) ticked. Returns
 * `{ node, selected }`, the full current selection. Options:
 *   onSave({add, remove, erase})  an apply button; `live` says a run is in flight, which this write
 *                                 reaches at its next turn
 *   onChange(selected)            no button, every tick reported to a caller that keeps a draft, with
 *                                 `saved` ([slug]) what the routine holds, to mark staged rows against
 * With neither it is a plain picker, read through `selected`.
 */
export function rulePicker(available, held, { onSave, onChange, saved, live = false } = {}) {
  const rules = available || [];
  const bound = new Set(saved || held || []);     // what the subject holds: the sections' basis
  const wanted = new Set(held || []);
  // a draft lands with the page's accept, which a live run refuses: only a save reaches one
  const reachesRun = Boolean(live && onSave);
  const when = reachesRun ? " — takes effect on the next turn, this run included" : "";
  let rows = [];                                  // [{slug, node, why}] as rendered now
  const host = el("div", { class: "rulepicker" });
  const status = el("div", { class: "muted small" });
  const erase = eraseOffer();
  const apply = el("button", { class: "btn", disabled: true, onclick: save }, "apply");

  const delta = () => ({ add: [...wanted].filter((slug) => !bound.has(slug)),
                         remove: [...bound].filter((slug) => !wanted.has(slug)) });

  async function save() {
    const change = { ...delta(), erase: erase.chosen };
    await act(apply, async () => {
      await onSave(change);
      change.add.forEach((slug) => bound.add(slug));
      change.remove.forEach((slug) => bound.delete(slug));
      toast(`rules updated (+${change.add.length}/−${change.remove.length})`);
    });
    render();
  }

  function repaint() {
    for (const { slug, node, why } of rows) {
      const staged = markStaged(node, { held: bound.has(slug), wanted: wanted.has(slug) });
      why.textContent = !staged ? "" : `will ${bound.has(slug) ? "unbind" : "bind"}${when}`;
    }
    const { add, remove } = delta();
    erase.show(reachesRun && remove.length > 0);
    apply.disabled = !add.length && !remove.length;
    status.textContent = apply.disabled ? `${wanted.size} bound`
      : [add.length ? `+${add.join(", +")}` : "", remove.length ? `−${remove.join(", −")}` : ""]
          .filter(Boolean).join("  ")
        + (reachesRun ? " — reaches the run in flight at its next turn" : "");
  }

  /** The two parts every row has: its checkbox and the line saying what a staged change does. */
  function rowParts(rule, title) {
    const box = el("input", { type: "checkbox", checked: wanted.has(rule.slug),
                              "data-nopersist": true, title });
    box.onchange = () => {
      wanted[box.checked ? "add" : "delete"](rule.slug);
      repaint();
      onChange?.([...wanted]);
    };
    return { box, why: el("span", { class: "rule-why small" }) };
  }
  function boundRow(rule) {
    const { box, why } = rowParts(rule, "untick to unbind");
    const text = docExpander("rules", rule.slug);
    const node = el("div", { class: "rule-bound", "data-rule": rule.slug },
      el("div", { class: "rule-line" }, box, el("span", { class: "rule-name" }, rule.slug),
        effectLine(rule, true), text.btn),
      why, text.body);
    rows.push({ slug: rule.slug, node, why });
    return node;
  }
  function availableRow(rule) {
    const { box, why } = rowParts(rule);
    const node = availableEntry(rule, box, { "data-rule": rule.slug }, why);
    rows.push({ slug: rule.slug, node, why });
    return node;
  }

  // Laid out from what is BOUND: a tick only stages, and re-laying the panel out on one would destroy
  // the control under the pointer.
  function render() {
    if (!rules.length) {
      host.replaceChildren(
        el("div", { class: "muted small" }, "the library carries no general rules"));
      return;
    }
    rows = [];
    const practised = rules.filter((rule) => bound.has(rule.slug));
    const rest = rules.filter((rule) => !bound.has(rule.slug));
    host.replaceChildren(
      el("div", { class: "lbl" }, `Practises · ${practised.length}`),
      el("div", { class: "muted small prose", style: "margin:-4px 0 9px" },
        "Every run's digest names each practised rule with the moment it applies; the run "
        + "reads the prose from the single copy in the library when that moment comes. The "
        + "prose is never pasted into the prompt, so binding one costs nothing until it is "
        + "needed. A run may read ANY rule at any time; binding is what makes one standing."),
      practised.length
        ? el("div", { class: "rule-bounds" }, practised.map(boundRow))
        : el("div", { class: "muted small" },
            "this routine follows no general rules — it works from its recipe alone"),
      ...(rest.length ? [availableSection(rest.length, ...grouped(rest).map(([name, members]) =>
        el("div", { class: "rule-group" },
          el("div", { class: "rule-group-name" }, name),
          el("div", { class: "avail" }, members.map(availableRow)))))] : []),
      el("div", { class: "row mt", style: "gap:9px;align-items:center" },
        onSave ? apply : null, status),
      erase.node);
    repaint();
  }

  render();
  return { node: host, get selected() { return [...wanted]; } };
}
