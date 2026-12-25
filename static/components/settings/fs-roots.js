// The editor of a list of filesystem roots: real paths of the server, added through its picker.

import { pickDirectory } from "/static/components/settings/dir-picker.js";
import { el, toast } from "/static/lib/util.js";

/** Returns `{ node, value() }`, the paths in the order added. `onChange(paths)` hears every add and
 *  remove; `emptyText` says what an empty list means where it is mounted. */
export function rootsEditor(initial, { pickTitle = "Select a directory", onChange,
                                       emptyText = "none — the run only sees its own directory" } = {}) {
  let paths = [...(initial || [])];
  const list = el("div", { class: "roots-list" });

  function render() {
    list.replaceChildren(...(paths.length ? paths.map(rootRow)
      : [el("div", { class: "muted small", style: "padding:2px 0" }, emptyText)]));
  }
  function change(next) {
    paths = next;
    render();
    onChange?.([...paths]);
  }
  function rootRow(path) {
    return el("div", { class: "root-row" },
      el("span", { class: "root-path", title: path }, path),
      el("button", { class: "btn ghost small", title: "remove this root",
        onclick: () => change(paths.filter((p) => p !== path)) }, "×"));
  }
  async function add() {
    const picked = await pickDirectory({ title: pickTitle, start: paths.at(-1) || "" });
    if (picked == null) return;
    if (paths.includes(picked)) toast("already a root");
    else change([...paths, picked]);
  }

  render();
  return {
    node: el("div", {}, list, el("div", { class: "row mt" },
      el("button", { class: "btn small", onclick: add }, "+ add directory…"))),
    value: () => [...paths],
  };
}
