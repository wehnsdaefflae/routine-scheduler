// Where a conversation sits in its branch family: the header's lineage line, the hand-back to its
// parent, and the ONE lineage read that feeds both that line and the rail's BRANCHES rows. A hand-back
// is not a merge: the parent receives a summary and files, the branch keeps its own conversation.

import { promptDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el, toast, toastError } from "/static/lib/util.js";
import { branchRows } from "/static/views/conversations/branch-rail.js";

/** A conversation's family read off the list rows the view already holds: `{ parent, branches }`, the
 *  parent's slug and how many rows name this one as theirs. It exists so that a conversation with no
 *  family never asks `/lineage`, which reads every conversation's config. */
export function familyOf(rows, slug) {
  return { parent: rows.find((r) => r.slug === slug)?.parent || "",
           branches: rows.filter((r) => r.parent === slug).length };
}

/** The header's line: where this conversation was forked from, and what was forked from it. */
function lineageParts({ parent, branches }) {
  const parts = [];
  if (parent) {
    parts.push(el("span", {}, "branched from ", parent.exists
      ? el("a", { href: `#/conversations/${parent.slug}` }, parent.name)
      : el("a", {}, `${parent.slug} (deleted)`), ` at turn ${parent.turn}`));
  }
  if (branches?.length) {
    parts.push(el("span", {}, `${branches.length} branch${branches.length > 1 ? "es" : ""}: `,
      branches.flatMap((b, i) => [i ? ", " : "", el("a", { href: `#/conversations/${b.slug}`,
        title: `forked at turn ${b.turn}` }, b.name)])));
  }
  return parts.flatMap((part, i) => (i ? [" · ", part] : [part]));
}

function handBackButton(slug) {
  const btn = el("button", { class: "btn small", hidden: true,
    title: "hand this branch's result back to the conversation it was forked from" }, "↩ hand back");
  btn.onclick = async () => {
    const summary = await promptDialog(
      "Hand this branch's result back to its parent. Your summary is what the parent reads — "
      + "its transcript is NOT merged; anything in this branch's artifacts/ is copied over too.",
      { placeholder: "what this branch concluded" });
    if (summary == null) return;
    if (!summary.trim()) {
      toast("a hand-back needs a summary — that is what the parent reads", 4000, { error: true });
      return;
    }
    btn.disabled = true;
    try {
      const r = await api(`/api/conversations/${slug}/handback`, { method: "POST", body: { summary } });
      toast(r.copied
        ? `handed back to ${r.parent} with ${r.copied} artefact(s) — its next reply picks it up`
        : `handed back to ${r.parent} — its next reply picks it up`, 5000);
    } catch (err) { toastError(err); }
    btn.disabled = false;
  };
  return btn;
}

/** The header's branch bar, which also fills `railBody`, the rail's BRANCHES section. `family()` answers
 *  `familyOf` for this conversation. Returns `{ node, refresh, stop }`.
 *
 *  The lineage is read when the family CHANGED since the last read (`refresh`, called on every state
 *  change of this conversation) and when a run of a relative starts or finishes — never on a timer. */
export function branchControls(slug, { family, railBody }) {
  const rows = branchRows();
  railBody.replaceChildren(rows.node);
  const line = el("span", { class: "faint small" });
  const handBack = handBackButton(slug);
  const reads = newestRead();
  let readFor = null;          // the family the last read was made for
  let relatives = [];          // the slugs it named

  function paint(lineage) {
    relatives = [lineage.parent, ...(lineage.branches || [])].map((r) => r?.slug).filter(Boolean);
    line.replaceChildren(...lineageParts(lineage));
    handBack.hidden = !lineage.parent;
    rows.paint(lineage);
  }

  async function read() {
    const isNewest = reads.begin();
    try {
      const lineage = await api(`/api/conversations/${slug}/lineage`);
      if (isNewest()) paint(lineage);
    } catch { /* the last good line stands */ }
  }

  function refresh() {
    const { parent, branches } = family();
    const signature = `${parent}:${branches}`;
    if (signature === readFor) return;
    readFor = signature;
    if (parent || branches) read();
    else { reads.begin(); paint({ parent: null, branches: [] }); }   // overtakes a read in flight
  }

  const onBus = (e) => {
    const { event, run_id: runId } = e.detail || {};
    if (event !== "run_started" && event !== "run_finished") return;
    if (relatives.includes(String(runId || "").split(":")[0])) read();
  };
  window.addEventListener("rsched-bus", onBus);

  refresh();
  return {
    node: el("span", { class: "row", style: "gap:6px;align-items:center" }, line, handBack),
    refresh,
    stop() { window.removeEventListener("rsched-bus", onBus); reads.dispose(); },
  };
}
