// The SCHEDULE & GATE group: when this routine fires and whether a scheduled fire becomes a run at
// all. Behind its "more" menu: triggers, a one-shot run, and two standing switches.

import { api } from "/static/data/api.js";
import { el, toast, toastError, when } from "/static/lib/util.js";
import { settingsSection } from "/static/components/settings/section.js";
import { fieldBlock } from "/static/components/settings/field.js";
import { settingsGroup } from "/static/components/settings/group.js";
import { describe } from "/static/components/settings/digest.js";
import { gateEditor } from "/static/views/routine/settings/gate-editor.js";
import { scheduleEditor } from "/static/components/settings/schedule.js";
import { scheduleOnceCard } from "/static/views/routine/settings/schedule-once.js";
import { triggersEditor } from "/static/views/routine/settings/triggers.js";

/** A yes/no setting that is ON unless it was switched off. */
function switchField(form, key, attr, label) {
  return fieldBlock(form, key, (value, set) => {
    const box = el("input", { type: "checkbox", checked: value !== false, [attr]: "",
      onchange: () => set(box.checked) });
    return el("label", { class: "row", style: "gap:8px" }, box, el("span", {}, label));
  });
}

export function scheduleGroup(ctx) {
  const { slug, d, form } = ctx;
  const nextFireLine = el("div", { class: "muted mt small", "data-next-fire": "" });
  const paintNext = () => nextFireLine.replaceChildren(
    ...(d.next_fire ? ["next run · ", when(d.next_fire)] : []));
  paintNext();
  ctx.onHead(paintNext);

  // In a scheduled lane the lane decides when this routine fires, so the cadence is locked and only
  // Disabled stays a choice. Clearing the cron the lane overrides changes no firing: it is an
  // action, saved by its own button.
  async function clearCron() {
    try {
      await api(`/api/routines/${slug}`, { method: "PATCH",
        body: { schedule: { friendly: { frequency: "manual" } } } });
      toast("stored cron cleared — this routine goes on firing with its lane");
      await form.reload();
      ctx.refreshHead();
      ctx.refreshSurface();
    } catch (err) {
      toastError(err);
      throw err;              // the editor keeps its button live for another try
    }
  }
  const schedule = fieldBlock(form, "schedule", (value, set) =>
    scheduleEditor(value?.friendly || { frequency: "manual" }, d.server_tz, {
      laneManaged: d.lane_managed || null, allowDisabled: true,
      onChange: set, onClearCron: clearCron }).node);

  const gate = fieldBlock(form, "run_gate", (value, set) =>
    gateEditor({ slug, value, onChange: set }));

  const triggers = fieldBlock(form, "triggers", (value, set) =>
    triggersEditor({ value, described: d.triggers || [], set }));
  ctx.onDetail(() => triggers.redraw());   // an accepted webhook has its URL now

  const improve = switchField(form, "improve", "data-improve",
    "include in improvement — the routine-improver meta routine visits this "
    + "routine and may refine its recipe");
  const chaining = switchField(form, "chain_actions", "data-chain-actions",
    "action chaining — a reply's actions run in order, in one turn, stopping "
    + "at the first that fails; off runs only the first action of each reply");

  const moreKeys = ["triggers", "improve", "chain_actions"];
  return settingsGroup({
    form, title: "Schedule & gate", hint: "when it fires · whether a fire becomes a run",
    open: true,
    keys: ["schedule", "run_gate", ...moreKeys], moreKeys,
    digest: () => moreKeys.map((key) => describe(key, form.get(key))).join(" · "),
    sections: [
      ...settingsSection({ title: "Schedule", id: "schedule" },
        "when this routine runs on its own — a cron-like cadence in the server's timezone, plus "
        + "the Disabled choice that prevents all new starts (existing runs are unchanged). "
        + "Manual allows explicit and triggered starts without a recurring cadence. A routine in "
        + "a scheduled lane follows the lane's clock; it can still be disabled here without "
        + "changing that clock.",
        schedule.node, nextFireLine),
      ...settingsSection({ title: "Run gate", id: "run-gate" },
        ["whether a scheduled fire becomes a run at all. The gate asks its CHECKS before the "
         + "engine starts — each one a known question with parameters (is there unread mail from "
         + "these senders? did this page change? is a dated duty due?) — and a fire is skipped, "
         + "at no cost, only when every check knows there is nothing to do. Add a check with ",
         el("b", {}, "+ add a check…"), "; ",
         el("b", {}, "Test the gate now"), " asks the checks as shown, saved or not, without "
         + "starting a run. The routine's own predicate is one more check, ",
         el("code", {}, "script"), ": its file is ", el("code", {}, "scripts/admit.py"),
         ", edited below that check's row and saved at once, because it is a file of the routine "
         + "rather than a setting. The gate applies to every scheduled fire — its own cadence or a "
         + "lane's clock — and never to Run now, a trigger, a one-shot or a resume."],
        gate.node),
    ],
    more: [
      ...settingsSection({ title: "Triggers", id: "triggers" }, null, triggers.node),
      ...settingsSection({ title: "Schedule once", id: "schedule-once" },
        "an action, not a setting: arming a one-shot takes effect at once.",
        scheduleOnceCard(slug)),
      ...settingsSection({ title: "Include in improvement", id: "improve" }, null, improve.node),
      ...settingsSection({ title: "Action chaining", id: "chain-actions" },
        "a reply may carry several actions; they run in the order the model wrote them, inside "
        + "ONE turn, and every result comes back together at the start of its next turn — like "
        + "commands typed in a terminal. The chain stops at the first action that fails. Off, "
        + "the engine runs only the first action of each reply and hands the rest back.",
        chaining.node),
    ],
  });
}
