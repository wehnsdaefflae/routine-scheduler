// A subject's OWN secrets: the private scope of the store, keyed by a routine's or a conversation's
// slug. Ownership is the grant, so a name here needs no exposure decision, and it overrides the
// central store's value for this subject's runs. Values are write-only: the API answers with names.

import { api } from "/static/data/api.js";
import { act, el, skeleton, toast } from "/static/lib/util.js";

/** The card: every own name with its removal, and the form that sets one. `base` is the router that
 *  serves the subject and `subject` the word for it. */
export function ownSecretsCard(slug, { base = "/api/routines", subject = "routine" } = {}) {
  const root = `${base}/${slug}/secrets`;
  const box = el("div", {}, skeleton(["50%"]));

  function secretRow(name, overrides) {
    const remove = el("button", { class: "btn small" }, "remove");
    remove.onclick = () => act(remove, async () => {
      await api(`${root}/${encodeURIComponent(name)}`, { method: "DELETE" });
      load();
    }, `${name} removed`);
    return el("div", { class: "row", style: "margin:5px 0", "data-own-secret": name },
      el("code", { class: "small", style: "min-width:240px" }, name),
      overrides ? el("span", { class: "muted small" }, "overrides the central store's value") : null,
      remove);
  }

  function setForm() {
    const key = el("input", { type: "text", placeholder: "NAME",
                              "data-own-secret-key": "", style: "min-width:240px" });
    const value = el("input", { type: "password", placeholder: "value",
                                "data-own-secret-value": "", style: "min-width:240px" });
    const set = el("button", { class: "btn small", "data-own-secret-set": "" }, "set");
    set.onclick = () => act(set, async () => {
      const name = key.value.trim();
      if (!name) { toast("a name is required", 3000, { error: true }); return; }
      await api(root, { method: "PUT", body: { key: name, value: value.value } });
      toast(`${name} saved`);
      key.value = "";
      value.value = "";
      load();
    });
    return el("div", { class: "row", style: "margin-top:10px" }, key, value, set);
  }

  async function load() {
    let own;
    try { own = await api(root); }
    catch (err) { box.replaceChildren(el("div", { class: "muted" }, err.message)); return; }
    const names = own.keys || [];
    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:8px" },
        `Credentials that belong to THIS ${subject} alone. They need no exposure decision — `,
        "ownership is the grant — and a util still receives one only if it declares the name ",
        "on its ", el("code", {}, "secrets:"), " header. A name set here overrides the central ",
        `store's value for this ${subject}'s runs.`),
      ...names.map((name) => secretRow(name, (own.shadowing || []).includes(name))),
      ...(names.length ? [] : [el("div", { class: "muted small" }, "none yet")]),
      setForm());
  }

  load();
  return box;
}
