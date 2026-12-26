// The GOAL group: when this routine is finished for good, and what one finished run delivers. The
// first is a setting, the operator's, saved by the page's accept; the second is the recipe's and
// read-only here. What a run must never do is neither: permissions, rules and reminders guard it.

import { api } from "/static/data/api.js";
import { TERMINAL } from "/static/lib/states.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";
import { settingsSection } from "/static/components/settings/section.js";
import { fieldBlock } from "/static/components/settings/field.js";
import { settingsGroup } from "/static/components/settings/group.js";
import { doneWhenPanel } from "/static/views/routine/settings/done-when.js";
import { finishLineEditor } from "/static/views/routine/settings/finish-line.js";

/** goalGroup(ctx) → { node, reload }; `reload` re-reads what the runs reported. */
export function goalGroup(ctx) {
  const { slug, d, form } = ctx;
  const reads = newestRead();
  ctx.addDisposer(reads.dispose);
  let info = null;                           // the finish-line read: what the runs reported
  const doneHost = el("div", {}, el("div", { class: "muted small" }, "reading the recipe…"));

  const finish = fieldBlock(form, "finish_line", (value, set) =>
    finishLineEditor({ value, info, set }), { noWas: true });

  // Revise recipe works from a FINISHED run: the newest one is where the change is asked for
  const reviseHref = () => {
    const done = (d.runs || []).find((r) => TERMINAL.has(r.state));
    return done ? `#/run/${done.run_id}?revise=1` : "";
  };

  function paintDone() {
    doneHost.replaceChildren(info
      ? doneWhenPanel({ slug, info, reviseHref: reviseHref(), onJump: ctx.jump })
      : el("div", { class: "muted small" }, "the recipe's Done when could not be read"));
  }

  async function reload() {
    const isNewest = reads.begin();
    const next = await api(`/api/routines/${slug}/finish-line`).catch(() => null);
    if (!isNewest()) return;
    info = next;
    finish.redraw();
    paintDone();
  }
  reload();
  ctx.onDetail(paintDone);

  const node = settingsGroup({
    form, title: "Goal", hint: "when it is finished · what each run delivers", open: true,
    keys: ["finish_line"],
    sections: [
      ...settingsSection({ title: "Finish line", id: "goal" },
        "when this routine is done for good. Every outcome names who decides it is reached; "
        + "the finish line is reached when all of them are, or when its end date has passed. "
        + "It stops scheduling — it never limits what one run does.",
        finish.node),
      ...settingsSection({ title: "What a finished run delivers", id: "done-when" },
        ["the recipe's own ", el("code", {}, "## Done when"), " — one line per outcome of ONE "
         + "run, beside the verdict each of the last runs gave it. Read-only here: the recipe "
         + "owns it."],
        doneHost),
    ],
  });
  return { node, reload };
}
