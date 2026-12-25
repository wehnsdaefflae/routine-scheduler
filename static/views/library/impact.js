// The BLAST RADIUS of a library edit. There is one copy of every rule, permission and util, so a
// save here reaches every routine that holds it at its next run. The preview is therefore part of
// saving and of deleting: a change that breaks nobody goes straight through, and one that breaks
// somebody names whom, and what they would then be missing, and asks.

import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

// What each severity of the setup surface (setup/surface.py) means for the routine. A `gains` row is
// "<severity>:<entity>".
const SEVERITY = {
  blocks: "the call is rejected or fails — the run cannot do the thing",
  interrupts: "the run stops mid-way to ask, spending a turn and your attention",
};

function breakRows(breaks) {
  return breaks.map((b) => el("div", { class: "impact-break", "data-breaks": b.slug },
    el("b", {}, b.slug),
    el("ul", { class: "impact-gains" }, b.gains.map((g) => {
      const [severity, ...rest] = g.split(":");
      return el("li", {}, el("span", { class: `chip ${severity === "blocks" ? "failed" : "warn"}` },
                             severity),
        " ", el("code", {}, rest.join(":")),
        SEVERITY[severity] ? el("div", { class: "faint small" }, SEVERITY[severity]) : null);
    }))));
}

/** Who can call this util beside its holders, or null for a document that is only ever held by name.
 *  A util has holders only where a permission doc reserves it; every other util is open to every
 *  routine, so for one an empty holder list does not mean "nobody". */
function reachLine(reach) {
  if (!reach?.open_to_all || !reach.fleet) return null;
  const what = reach.gated_verbs?.length
    ? `only ${reach.gated_verbs.join(", ")} ${reach.gated_verbs.length > 1 ? "are" : "is"} reserved`
    : "reserved by no permission doc";
  return el("div", { class: "small", "data-reach": "open" },
    el("b", {}, `every routine (${reach.fleet}) may call this`),
    el("div", { class: "faint small" },
      `${what}, so a change here reaches the whole fleet at each routine's next run. `
      + "Holders below are only those with a reserved grant — the break analysis can read "
      + "no further than those."));
}

/** `{ node, gate }`: the line saying who holds this document, and the gate its save and its delete
 *  pass. `kind` is the API path segment (utils | rules | permissions). */
export function impactPanel(kind, slug) {
  const node = el("div", { class: "impact-panel", "data-impact": `${kind}/${slug}` },
    el("span", { class: "faint small" }, "checking who holds this…"));

  const reads = newestRead();   // the slow first read must not repaint over a preview's answer
  const fetchImpact = (content) =>
    api(`/api/library/${kind}/${slug}/impact`, { method: "POST", body: { content } });

  function paint(result, { proposed }) {
    const holders = result.holders || [];
    const reach = reachLine(result.reach);
    if (!holders.length) {
      node.replaceChildren(reach || el("span", { class: "faint small" },
        "no routine holds this yet — a change here reaches nobody."));
      return;
    }
    const head = el("div", { class: "small" },
      el("b", {}, `${plural(holders.length, "routine holds", "routines hold")} this`),
      " · ", holders.join(", "),
      el("div", { class: "faint small" },
        "each picks the change up at its next run — there is one copy and no migration."));
    node.replaceChildren(head);
    if (reach) node.append(reach);
    if (!proposed) return;      // the on-open read states WHO; only a proposal states WHAT
    if (result.breaks?.length) {
      node.append(el("div", { class: "impact-breaks mt" },
        el("div", { class: "small" }, "⚠ this version would break:"), ...breakRows(result.breaks)));
    } else {
      node.append(el("div", { class: "faint small mt" }, "✓ breaks none of them"));
    }
  }

  // On open: who holds it. `null` asks about deletion, whose holder list is the same one.
  const isNewest = reads.begin();
  fetchImpact(null).then(
    (result) => { if (isNewest()) paint(result, { proposed: false }); },
    () => { if (isNewest()) node.replaceChildren(); });    // a diagnostic never breaks the editor

  /** Preview `content` (null: deletion) and resolve to the digest the write must carry — "" for a
   *  change that breaks nobody — or to null when the reader backed out. */
  async function gate(content, { verb }) {
    let result;
    try { result = await fetchImpact(content); }
    catch { return ""; }        // the preview is informational: never block a save on it
    reads.begin();              // only an answer retires the first read; a failure leaves it its line
    paint(result, { proposed: true });
    if (!result.breaks?.length) return "";
    const detail = el("div", {},
      el("div", {}, `This ${verb} breaks `
        + `${plural(result.breaks.length, "routine that holds", "routines that hold")} it. `
        + "They pick it up at their next run — nobody reviews it there."),
      el("div", { class: "impact-breaks mt" }, ...breakRows(result.breaks)));
    const ok = await confirmDialog(detail,
      { confirmLabel: `${verb} anyway`, danger: true });
    return ok ? result.digest : null;
  }

  return { node, gate };
}
