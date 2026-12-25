// A queued creation: a routine, or a change to a fire lane, that a run proposed because it had
// nobody to ask. Nothing exists until it is approved; approving goes through the web's one
// config-writing path.

import { api } from "/static/data/api.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { bandAction, cardFold, cardHead } from "/static/views/decisions/band-card.js";
import { el, toast, when } from "/static/lib/util.js";

const isRoutine = (rec) => rec.kind === "create_routine";

function title(rec) {
  const f = rec.fields || {};
  if (isRoutine(rec)) {
    return ["create routine ", el("code", {}, f.slug || "?"),
      " from pattern ", el("code", {}, f.workflow || "?")];
  }
  const what = f.name || f.target || "";
  return ["lane: ", el("strong", {}, f.verb || "?"), what ? ` ${what}` : ""];
}

/** The whole proposal. A routine leads with what it exists to produce, the first thing to judge
 *  about it, then the instruction it would be born with. */
function proposed(rec) {
  const f = rec.fields || {};
  if (isRoutine(rec)) {
    return [el("div", { class: "faint" }, `name: ${f.name || "(none)"}`),
      el("div", { class: "mt", "data-produces": "" },
        el("div", { class: "faint" }, "exists to produce:"),
        ...(f.produces || []).map((line) => el("div", {}, line))),
      el("pre", { class: "doc mt" }, f.instruction || "(no instruction)")];
  }
  const rows = Object.entries(f).filter(([k]) => k !== "verb")
    .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`);
  return [rows.length ? el("pre", { class: "doc" }, rows.join("\n"))
    : el("div", { class: "faint" }, "no fields beyond the verb")];
}

export function creationCard(rec, band) {
  const make = el("button", { class: "btn small primary" }, "create it");
  const drop = el("button", { class: "btn small danger" }, "discard");
  const run = (fn) => bandAction([make, drop], fn, { ...band, gone: "that proposal" });
  make.onclick = () => run(async () => {
    const r = await api(`/api/pending-creations/${rec.id}/materialize`, { method: "POST" });
    toast(r.slug ? `created routine “${r.slug}”` : "lane change applied", 5000);
  });
  drop.onclick = async () => {
    if (!(await confirmDialog(
      `Discard this proposal? ${rec.routine} is told, so its next run stops waiting on it.`,
      { confirmLabel: "discard" }))) return;
    await run(async () => {
      await api(`/api/pending-creations/${rec.id}/discard`, { method: "POST", body: {} });
      toast("discarded — the proposing routine was told");
    });
  };
  return el("div", { class: "card mt" },
    cardHead(title(rec), make, drop),
    el("div", { class: "faint small" },
      `proposed by ${rec.routine} · ${rec.run_id || ""} · `, when(rec.created_at)),
    cardFold("what would be created", false, ...proposed(rec)));
}
