// The rows of the network rule: an address, a range or a host name, with a note of the operator's own.
// A row's fields are built once and never again, so a verdict that arrives while somebody types moves
// neither the caret nor the focus.

import { chip, el } from "/static/lib/util.js";

const KIND = { address: "address", range: "range", host: "host name" };

/**
 * networkRows({ onEdit }) → { node, set(rows), add(entry, note), entries(), texts(), show(verdicts) }
 *
 * `onEdit()` hears every change. `entries()` are the rows to save, `texts()` the entries as typed, in
 * the order `show` takes the server's verdicts. A row with nothing in it is no entry and is left out.
 */
export function networkRows({ onEdit }) {
  let rows = [];
  const list = el("div", { class: "net-rows" });
  const empty = el("div", { class: "net-none muted small" }, "the list is empty");
  const node = el("div", {}, list, empty);
  const filled = () => rows.filter((row) => row.text.value.trim());
  const paintEmpty = () => { empty.hidden = rows.length > 0; };

  function build(entry, note) {
    const text = el("input", { type: "text", class: "net-entry mono", value: entry, "data-nopersist": "",
      "aria-label": "address, range or host name", placeholder: "192.0.2.10, 192.0.2.0/24 or example.org",
      autocapitalize: "off", autocomplete: "off", spellcheck: "false" });
    const noted = el("input", { type: "text", class: "net-note", value: note, maxlength: "300",
      "aria-label": "note", "data-nopersist": "", placeholder: "note: what this is for" });
    const kind = el("span", { class: "net-kind" });
    const verdict = el("div", { class: "net-verdict small", role: "status" });
    const remove = el("button", { class: "btn small ghost", type: "button",
      "aria-label": "remove this entry", onclick: () => drop(row) }, "remove");
    const row = { text, noted, kind, verdict,
      node: el("div", { class: "net-row" }, text, kind, noted, remove, verdict) };
    text.addEventListener("input", () => {
      // the verdict on what stood here before says nothing about what stands here now
      paint(row, null);
      onEdit();
    });
    noted.addEventListener("input", () => onEdit());
    return row;
  }

  function drop(row) {
    const at = rows.indexOf(row);
    rows = rows.filter((r) => r !== row);
    row.node.remove();
    paintEmpty();
    (rows[at] || rows[at - 1])?.text.focus();
    onEdit();
  }

  function paint(row, verdict) {
    const why = verdict?.why || "";
    row.node.classList.toggle("net-bad", Boolean(why));
    row.text.setAttribute("aria-invalid", String(Boolean(why)));
    row.kind.replaceChildren(...(verdict?.kind ? [chip(KIND[verdict.kind], "bare")] : []));
    row.verdict.textContent = why || verdict?.warning || "";
  }

  return {
    node,
    set(next) {
      rows = next.map((r) => build(r.text, r.note));
      list.replaceChildren(...rows.map((row) => row.node));
      rows.forEach((row, i) => paint(row, next[i]));
      paintEmpty();
    },
    add(entry = "", note = "") {
      const row = build(entry, note);
      rows.push(row);
      list.append(row.node);
      paintEmpty();
      row.text.focus();
      onEdit();
    },
    entries: () => filled().map((row) => ({ entry: row.text.value.trim(), note: row.noted.value.trim() })),
    texts: () => filled().map((row) => row.text.value.trim()),
    show(verdicts) { filled().forEach((row, i) => paint(row, verdicts[i])); },
  };
}
