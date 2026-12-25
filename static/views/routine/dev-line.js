// The routine page's ONE line about development: how many changes were measured and how the newest
// did, linking to the development view that holds the rest.
//
// It is a quiet link. When the newest change regressed, or recipe health flags the newest recipe
// change, it wears SUMMONS and tells the page through `onSummons`, which brings it forward.

import { api } from "/static/data/api.js";
import { verdictChip } from "/static/components/ui/change-marks.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

const separator = () => el("span", { class: "dev-sep", "aria-hidden": "true" }, "·");
const tag = () => el("span", { class: "dev-tag" }, "development");

/** The number is set apart from its noun, in figures. */
function changeCount(n) {
  if (!n) return el("span", {}, "no measured change yet");
  return el("span", {}, el("span", { class: "mono" }, String(n)),
    ` measured change${n === 1 ? "" : "s"}`);
}

/** devLine(slug, { onSummons(loud) }) → { node, reload, dispose }. The bare link stands until the
 *  first read lands, and stays when a read fails. */
export function devLine(slug, { onSummons = null } = {}) {
  const node = el("a", { class: "dev-line", href: `#/changes/${encodeURIComponent(slug)}`,
    "data-dev-line": "", title: "this routine's changes, model fit and recipe health" }, tag());
  const reads = newestRead();

  async function reload() {
    const isNewest = reads.begin();
    let s;
    try { s = await api(`/api/changes/${encodeURIComponent(slug)}/summary`); }
    catch { return; }
    if (!isNewest()) return;
    const regressed = s.latest === "regressed";
    const flagged = s.recipe_regression;
    const loud = regressed || Boolean(flagged);
    node.classList.toggle("summons", loud);
    onSummons?.(loud);
    node.replaceChildren(tag(), separator(), changeCount(s.changes),
      ...(s.latest ? [separator(), "latest ", verdictChip(s.latest, { summons: regressed })] : []),
      ...(flagged ? [separator(), el("span", { class: "dev-flag", "data-recipe-flag": "",
        title: `possible regression since recipe change ${flagged.short} — "${flagged.subject}"` },
        "recipe regression flagged")] : []));
  }

  reload();
  return { node, reload, dispose: reads.dispose };
}
