// The recipe as a navigable tree of its files: main.md, then the stage modules in run-flow order,
// each over its heading outline.

import { el } from "/static/lib/util.js";

/** recipeNav(tree, onOpen, activePath) → node. `onOpen(path, heading?)` opens a file, at a heading when
 *  one was picked; `activePath` is the file the editor holds. */
export function recipeNav(tree, onOpen, activePath = "") {
  const root = el("div", { class: "recipe-nav" });

  const fileNode = (entry) => {
    const headings = entry.outline || [];
    const active = entry.path === activePath;
    const fileBtn = el("button",
      { class: `rn-file${active ? " active" : ""}`, onclick: () => onOpen(entry.path) },
      el("span", { class: "rn-name" }, entry.name || entry.path),
      headings.length ? el("span", { class: "rn-count" }, String(headings.length)) : null);
    const kids = headings.map((h) => el("button",
      { class: `rn-h rn-h${h.level}`, onclick: () => onOpen(entry.path, h.text) }, h.text));
    return el("div", { class: "rn-node" }, fileBtn,
      kids.length ? el("div", { class: "rn-headings" }, kids) : null);
  };

  const group = (label, entries) => el("div", { class: "rn-group" },
    el("div", { class: "rn-grouphead" }, label),
    entries.map(fileNode));

  root.append(group("entry", [tree.main]));
  if (tree.stages?.length) root.append(group(`stages · ${tree.stages.length}`, tree.stages));
  return root;
}
