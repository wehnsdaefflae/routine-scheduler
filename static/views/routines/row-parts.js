// The parts a routine's card and its table row share, so that the two cannot disagree about when it
// fires or what a click does. `page` is what the page hands every renderer: `fleet` (fleet.js),
// `reload()`, `repaint()` and `isMounted()`.

import { slugColor } from "/static/components/ui/charts.js";
import { api } from "/static/data/api.js";
import { act, el, toast } from "/static/lib/util.js";
import { nameOf } from "/static/views/routines/fleet.js";
import { openLaneEditor } from "/static/views/routines/lane-editor.js";

/** Starts a run and opens it. `icon` draws the glyph alone, for a table row. */
export function runNowButton(routine, page, { cls = "btn small primary", icon = false } = {}) {
  const ready = page.fleet.llmReady;
  const btn = el("button", { class: cls, disabled: !ready,
    title: ready ? (icon ? "run now" : "") : "connect an LLM endpoint in Settings first",
    onclick: async () => {
      const run = await act(btn, () => api(`/api/routines/${routine.slug}/run`, { method: "POST" }));
      // a reader who has gone elsewhere meanwhile is not pulled to the run
      if (run && page.isMounted()) location.hash = `#/run/${run.run_id}`;
    } }, icon ? "▶" : "▶ run now");
  return btn;
}

/** The routine's own switch. Disabled during a run, which holds the routine's config until it ends.
 *  The resume glyph is hollow, never to be taken for the filled "run now" beside it. */
export function enableToggle(routine, page, { icon = false } = {}) {
  const on = Boolean(routine.enabled);
  const word = on ? (icon ? "⏸" : "⏸ pause") : (icon ? "▷" : "▷ resume");
  const title = on
    ? "pause this routine — schedule, triggers and one-shots stop firing (“▶ run now” still works)"
    : "resume this routine's schedule";
  const btn = el("button", { class: "btn small ghost", disabled: Boolean(routine.active_run),
    title: routine.active_run ? "a run is active — pausing waits until it ends" : title,
    onclick: () => act(btn, async () => {
      await api(`/api/routines/${routine.slug}`, { method: "PATCH", body: { enabled: !on } });
      toast(on ? `${nameOf(routine)} paused — nothing fires until resumed`
               : `${nameOf(routine)} resumed`);
      await page.reload();
    }) }, word);
  return btn;
}

/** The routine's identity colour: the key to its bars on the week strip. */
export const swatch = (slug) => el("span", { class: "id-swatch", style: `background:${slugColor(slug)}`,
  title: "this routine's color in the week strip" });

/** The schedule of the lane that fires this routine, or null when its own cron does: a SCHEDULED lane
 *  suppresses its members' crons, an unscheduled one nothing. */
export function laneSchedule(routine, fleet) {
  const lane = fleet.laneOf.get(routine.slug);
  if (!lane?.cron) return null;
  return `⛓ ${lane.name} — ${lane.paused ? "lane paused" : (lane.schedule_desc || "scheduled")}`;
}

/** The lane the routine fires in, as the way into that lane's editor; null for none. */
export function laneChip(routine, page) {
  const lane = page.fleet.laneOf.get(routine.slug);
  if (!lane) return null;
  return el("div", { class: "lanes-row" },
    el("button", { class: "chip lane-chip", title: `runs in lane “${lane.name}” — edit the lane`,
      onclick: (e) => {
        e.stopPropagation();
        openLaneEditor(lane.record, page.fleet.lanesData, { reload: page.reload });
      } }, `⛓ ${lane.name}`));
}
