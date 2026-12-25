// The rail's BRANCHES section: the conversation this one was forked from and each branch forked off it,
// with its state, its fork turn and whether it handed its result back. It makes no request: the header's
// branch bar (branches.js) reads the lineage and paints both.

import { chip, el, when } from "/static/lib/util.js";

/** One relative: its name as a link, its state chip, and what became of it. */
function row(entry, role) {
  return el("div", { class: "branch-row", "data-branch": entry.slug },
    el("span", { class: "branch-role faint small" }, role),
    el("a", { href: `#/conversations/${entry.slug}`, class: "branch-name" }, entry.name || entry.slug),
    entry.state ? chip(entry.state, entry.state) : null,
    Number.isInteger(entry.turn) ? el("span", { class: "faint small",
      title: "the turn it was forked at" }, `at turn ${entry.turn}`) : null,
    entry.updated ? el("span", { class: "faint small" }, when(entry.updated)) : null,
    entry.handed_back ? chip("handed back", "ok") : null);
}

/** A parent that no longer exists: the branch's history still came from somewhere. */
const deletedParent = (parent) => el("div", { class: "branch-row" },
  el("span", { class: "branch-role faint small" }, "from"),
  el("span", { class: "branch-name faint" }, parent.name || parent.slug),
  chip("deleted", "bad"));

/** The section's rows as `{ node, paint(lineage) }`. */
export function branchRows() {
  const node = el("div", { class: "branch-rail" });
  return {
    node,
    paint({ parent, branches = [] }) {
      const from = !parent?.slug ? [] : [parent.exists ? row(parent, "from") : deletedParent(parent)];
      node.replaceChildren(...from, ...branches.map((b) => row(b, "branch")));
    },
  };
}

/** The section's body, to hand to the header before the rail exists: the header fills it, and is
 *  rendered first. */
export function branchSectionBody() {
  return el("div", { class: "branch-rail-body" });
}

/** Give `body` its place on the rail, shown only when `family` (branches.js `familyOf`) has anyone. */
export function mountBranchSection(rail, body, family) {
  rail.add("branches", body);
  rail.toggle("branches", Boolean(family.parent || family.branches));
}
