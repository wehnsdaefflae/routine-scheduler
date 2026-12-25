// The settings card: the parts of the capability mapping no conduct doc switches on. Each has a dial
// because a save writes the whole mapping, and a value nobody was shown must not be written back.

import { el } from "/static/lib/util.js";
import {
  CONFIG_CONFIRM_OPTIONS, JOB_OPTIONS, REMINDER_OPTIONS, REMIND_CONFIRM_OPTIONS, RUNS_OPTIONS,
} from "/static/components/abilities/data.js";
import { dialRow } from "/static/components/abilities/row.js";

/** Build the card over the draft's live `settings`; `changed()` hears every dial. Built once: no doc
 *  tick reaches these values, and a rebuild would take a select from under the keyboard. */
export function settingsCard({ settings, changed }) {
  const dial = (kind, key, label, options, after = changed) =>
    dialRow({ kind, key, label, options, settings, changed: after });
  // each approval row names WHICH approval it is: the kind column is what a reader scans
  const reminderApproval = dial("reminder approval", "remind_confirm",
    "who approves a shared reminder", REMIND_CONFIRM_OPTIONS);
  // only `global` writes a shared reminder; hiding the dial changes nothing it holds
  const reveal = () => { reminderApproval.hidden = settings.reminders !== "global"; };
  reveal();
  return el("div", { class: "ability ab-settings", "data-ability-settings": "" },
    el("div", { class: "ability-head" },
      el("span", { "aria-hidden": "true" }, "⚙"),
      el("div", {},
        el("div", { class: "ability-name" }, "Run history, reminders, config & jobs"),
        el("div", { class: "muted small prose" },
          "settings rather than abilities: no conduct doc switches these on, and ticking one "
          + "never moves them"))),
    el("ul", { class: "ability-stack" },
      dial("history", "runs", "how far back a run reads its earlier runs", RUNS_OPTIONS),
      dial("reminders", "reminders", "the consequence-reminder layer", REMINDER_OPTIONS,
        () => { reveal(); changed(); }),
      reminderApproval,
      dial("config approval", "config_confirm",
        "who approves a config change it proposes for itself", CONFIG_CONFIRM_OPTIONS),
      dial("jobs", "jobs", "the job layer — standing work kept as jobs", JOB_OPTIONS)));
}
