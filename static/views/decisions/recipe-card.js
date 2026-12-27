// A run's proposed revisions to its own recipe. Applying resumes that run with its recipe writable
// so it makes the edits itself. The proposal is prose, so rewording the lines is the whole of
// editing it, and the reworded lines are what the resumed run is told to implement.

import { api } from "/static/data/api.js";
import { chooseDialog } from "/static/components/ui/dialog.js";
import { bandAction, cardHead } from "/static/views/decisions/band-card.js";
import { plural } from "/static/lib/format.js";
import { el, toast, when } from "/static/lib/util.js";

export const RECIPE = "recipe-revision";

//: What a discard can truthfully mean. The proposing routine is told the reason verbatim and its
//: next run reasons from it, so "not wanted" must not be said of a change the operator made.
const WHY = {
  "not wanted": "the revision was not wanted",
  "already done": "the operator has already made this change himself — there is nothing left to "
                  + "apply, so read your recipe as it now stands before proposing it again",
};

async function askWhy(routine) {
  const why = el("select", { class: "small", "aria-label": "why you are discarding it" },
    el("option", { value: "" }, "why…"),
    el("option", { value: "not wanted" }, "the change is not wanted"),
    el("option", { value: "already done" }, "the change is already made by hand"));
  const pick = await chooseDialog(
    `Discard ${routine}'s proposed recipe revision? It is told which of these you pick, `
    + "and its next run reasons from that — so it has to be the true one.", why,
    { confirmLabel: "discard" });
  return pick == null ? null : WHY[pick];
}

export function recipeCard(rec, band) {
  const lines = rec.fields?.lines || [];
  // Why the server would refuse an apply right now, or "". A live run unlocks by ending; a run
  // whose directory is gone never does, so the two are worded apart.
  const blocked = rec.revise_blocked || "";
  const apply = el("button", { class: "btn small primary" }, "apply it");
  const edit = el("button", { class: "btn small" }, "edit");
  const drop = el("button", { class: "btn small danger" }, "discard");
  const shown = el("div", { class: "mt" });

  // While the editor is open `apply it` would send the RUN's lines and `edit` would rebuild the
  // box over the operator's, so both stay dead; so do they where the server would refuse.
  let editing = false;
  const arm = () => {
    drop.disabled = false;
    apply.disabled = edit.disabled = editing || Boolean(blocked);
  };
  const run = (fn) => bandAction([apply, edit, drop], fn,
                                 { ...band, gone: "that proposal", rearm: arm });
  const revise = (body, inWhose) => run(async () => {
    const r = await api(`/api/pending-creations/${rec.id}/revise`, { method: "POST", body });
    toast(`${r.routine} resumed with its recipe writable — it is making the edit${inWhose(r)}`,
          5000);
  });

  const showLines = () => {
    editing = false;
    arm();
    shown.replaceChildren(...lines.map((line) => el("div", { class: "small",
      "data-recipe-line": "" }, el("code", {}, "→"), " ", line)));
  };
  const showEditor = () => {
    const box = el("textarea", { class: "code", rows: String(Math.max(3, lines.length + 1)),
      "aria-label": "the revision, in your words", style: "width:100%" });
    box.value = lines.join("\n");
    const send = el("button", { class: "btn small primary" }, "apply edited");
    const cancel = el("button", { class: "btn small", onclick: showLines }, "cancel");
    send.onclick = async () => {
      send.disabled = cancel.disabled = true;
      // split, never filtered: a cleared box must be refused as an empty edit, not fall back to
      // the wording the operator just deleted
      await revise({ lines: box.value.split("\n") },
        (r) => ` in your wording (${plural(r.lines.length, "line")})`);
      send.disabled = cancel.disabled = false;
    };
    shown.replaceChildren(box, el("div", { class: "row mt", style: "gap:8px" }, send, cancel),
      el("div", { class: "faint small" },
        "one line per revision — your wording replaces the run's, and the leg is told the lines "
        + "are yours rather than its own"));
    editing = true;
    arm();
    box.focus();
  };

  apply.onclick = () => revise(undefined, () => "");
  edit.onclick = showEditor;
  drop.onclick = async () => {
    const reason = await askWhy(rec.routine);
    if (reason === null) return;
    await run(async () => {
      await api(`/api/pending-creations/${rec.id}/discard`, { method: "POST", body: { reason } });
      toast("discarded — the proposing routine was told");
    });
  };
  showLines();

  return el("div", { class: "card mt", "data-recipe": rec.id },
    cardHead([el("strong", {}, rec.routine || "?"),
              ` proposes ${plural(lines.length, "revision")} to its own recipe`],
      el("a", { class: "btn small", href: `#/routine/${rec.routine}` }, "open"),
      apply, edit, drop),
    shown,
    blocked
      ? el("div", { class: "faint small mt", "data-recipe-blocked": "" },
          rec.run_state ? "unlocks when the run finishes" : "cannot be applied from here",
          " — ", blocked)
      : null,
    el("div", { class: "faint small" },
      rec.run_id
        ? el("span", {}, "proposed in ", el("a", { href: `#/run/${rec.run_id}` }, rec.run_id))
        : "proposed at a finish",
      " · ", when(rec.created_at),
      " · applying resumes that run with its recipe writable"));
}
