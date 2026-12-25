// The setup a picked playbook PROPOSES, shown for one explicit confirmation. Nothing takes effect before
// it: `value()` is empty until then, so picking a playbook cannot change a setting. While a proposal is
// neither confirmed nor skipped, `pending` holds the start: dropping it unread would be silent. Every
// item is a ticked box, and an unticked one is left out. A confirmed value rides the ordinary create
// fields and their validators; this panel has no endpoint.

import { el } from "/static/lib/util.js";

//: the proposed list fields, in reading order: what it may DO, then what it practises, then where
const FIELDS = [
  ["permissions", "permissions", "what this conversation is allowed to do"],
  ["rules", "general rules", "the conduct it practises"],
  ["fs_write_roots", "write folders", "read + write access"],
  ["fs_read_roots", "read folders", "read-only access"],
];

const field = (label, why, ...items) => el("div", { class: "pb-setup-field" },
  el("div", { class: "pb-setup-label" }, label, el("span", { class: "pb-setup-why" }, ` — ${why}`)),
  el("div", { class: "pb-setup-items" }, ...items));

/** What the proposal cannot fill in itself. A connection is only NAMED: the account is the identity a
 *  reply would act as, so the person binds it on the form's own connections card. */
function remarks(setup) {
  const note = (text) => el("div", { class: "pb-setup-note" }, text);
  return [
    setup.connections?.length ? field("connections",
      "bind the account yourself under Connections below; a playbook names the "
      + "provider it needs and never carries an account",
      el("span", { class: "pb-setup-item" }, setup.connections.join(", "))) : null,
    setup.unresolved?.length ? note(
      `fill in yourself: ${setup.unresolved.join(", ")} — this playbook leaves them as `
      + "parameters, so nothing was pre-filled for them") : null,
    setup.unknown?.length ? note(
      `not offered (the library does not hold it): ${setup.unknown.join(", ")}`) : null,
    setup.note ? note(setup.note) : null,
  ];
}

/** The panel, as `{ node, value, pending, demand, render }`. */
export function playbookSetup() {
  // stamped from the start: "nothing proposed" and "not loaded yet" are different facts
  const host = el("div", { "data-pb-setup-state": "none" });
  let answer = "none";      // none | proposed | confirmed | skipped
  let boxes = [];           // { name, item, box }, one per proposed value
  let stateLine = null;
  let confirmBtn = null;

  const say = (state, text) => {
    host.setAttribute("data-pb-setup-state", state);
    stateLine.textContent = text;
  };

  const tick = (name, item) => {
    const box = el("input", { type: "checkbox", checked: true, "data-nopersist": "",
      "data-pb-setup": `${name}:${item}` });
    boxes.push({ name, item, box });
    return el("label", { class: "pb-setup-item" }, box, el("span", {}, item));
  };

  function answerButtons() {
    const confirm = el("button", { type: "button", class: "btn small pb-setup-confirm" },
      "confirm this setup");
    const skip = el("button", { type: "button", class: "btn small ghost pb-setup-skip" },
      "skip this setup");
    const settle = (state, text) => {
      answer = state;
      confirm.disabled = skip.disabled = true;
      say(state, text);
    };
    confirm.onclick = () => {
      confirm.textContent = "✓ setup confirmed";
      settle("confirmed", "confirmed — the ticked settings start this conversation; "
        + "untick one and it is left out");
    };
    skip.onclick = () => settle("skipped",
      "skipped — this conversation starts with none of these settings");
    confirmBtn = confirm;
    return [confirm, skip];
  }

  return {
    node: host,

    /** What the person CONFIRMED, as the create form's own fields: a list per name, `workdir` a string. */
    value() {
      if (answer !== "confirmed") return {};
      const out = {};
      for (const { name, item } of boxes.filter((b) => b.box.checked)) {
        if (name === "workdir") out.workdir = item;
        else (out[name] ??= []).push(item);
      }
      return out;
    },

    /** A proposal is shown and unanswered: the form must not start yet. */
    get pending() { return answer === "proposed"; },

    /** The start was held: say why, beside the two answers. */
    demand() {
      say("unanswered", "not started — confirm this setup, or skip it to start with "
        + "none of these settings");
      host.scrollIntoView({ block: "center" });
      confirmBtn.focus();
    },

    /** Show the `setup` of the playbook just picked, unconfirmed; nothing when the pick was cleared or
     *  proposes none. An earlier answer goes with the playbook it was about. */
    render(setup) {
      boxes = [];
      answer = setup?.declares ? "proposed" : "none";
      host.setAttribute("data-pb-setup-state", answer);
      if (answer === "none") { host.replaceChildren(); return; }
      stateLine = el("div", { class: "pb-setup-state" },
        "nothing is applied yet — these take effect when you confirm");
      host.replaceChildren(el("div", { class: "pb-setup" },
        el("div", { class: "pb-setup-head" }, "This playbook needs"),
        FIELDS.filter(([name]) => setup[name]?.length).map(([name, label, why]) =>
          field(label, why, ...setup[name].map((item) => tick(name, item)))),
        setup.workdir ? field("project directory", "write root #1", tick("workdir", setup.workdir)) : null,
        remarks(setup),
        el("div", { class: "pb-setup-foot" }, answerButtons(), stateLine)));
    },
  };
}
