// Editor for a routine's filesystem roots: a removable list of real server paths plus an
// "add directory…" button that opens the server-side picker (dir-picker.js). Replaces the old
// free-text "one path per line" textarea — you browse to a directory instead of typing it.
//   const rd = rootsEditor(d.fs_read_roots, { pickTitle: "read root" });
//   … rd.node …            // mount it
//   rd.value()             // -> ["/abs/path", …] at save time
// Pass `onChange(paths)` to hear every add and remove as it happens (the routine page's
// settings draft). Pass `emptyText` for what an empty list means where it is mounted.

import { pickDirectory } from "/static/components/settings/dir-picker.js";
import { el, toast } from "/static/lib/util.js";

export function rootsEditor(initial, { pickTitle = "Select a directory", onChange,
                                       emptyText = "none — the run only sees its own directory" } = {}) {
  let paths = [...(initial || [])];
  const list = el("div", { class: "roots-list" });
  const changed = () => { render(); onChange?.([...paths]); };

  function render() {
    list.replaceChildren();
    if (!paths.length) {
      list.append(el("div", { class: "muted small", style: "padding:2px 0" }, emptyText));
      return;
    }
    for (const p of paths) {
      list.append(el("div", { class: "root-row" },
        el("span", { class: "root-path", title: p }, p),
        el("button", { class: "btn ghost small", title: "remove this root",
          onclick: () => { paths = paths.filter((x) => x !== p); changed(); } }, "×")));
    }
  }
  render();

  const addBtn = el("button", { class: "btn small", onclick: async () => {
    const picked = await pickDirectory({ title: pickTitle, start: paths[paths.length - 1] || "" });
    if (picked == null) return;
    if (paths.includes(picked)) { toast("already a root"); return; }
    paths.push(picked);
    changed();
  } }, "+ add directory…");

  return {
    node: el("div", {}, list, el("div", { class: "row mt" }, addBtn)),
    value: () => [...paths],
  };
}
