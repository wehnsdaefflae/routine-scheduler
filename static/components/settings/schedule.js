// The schedule editor: a cadence select and the inputs that cadence reads. A stored cron the
// friendly cadences cannot say opens as Custom, unchanged, and building the editor reports nothing.

import { el } from "/static/lib/util.js";
import {
  WEEKDAYS, WEEKDAYS_SHORT, friendlyToCron,
} from "/static/components/settings/friendly-spec.js";

export { cronToFriendly, specAtInstant } from "/static/components/settings/friendly-spec.js";

const CADENCES = ["manual", "hourly", "daily", "weekly", "monthly", "custom"];
const CRON_FIELDS = "minute · hour · day of month · month · day of week";

function cadenceSelect(frequency, { lane, allowDisabled }) {
  const option = (value, label, selected) => el("option", { value, selected }, label);
  const own = (value) => option(value, value === "custom" ? "Custom cron"
    : value[0].toUpperCase() + value.slice(1), value === frequency);
  return el("select", { "data-nopersist": true },
    allowDisabled ? own("disabled") : null,
    lane ? option("lane-managed", "Lane managed", frequency !== "disabled") : CADENCES.map(own));
}

/** Seven toggles, because a weekly cadence is a SET of days. */
function weekdayToggles(weekdays) {
  const boxes = WEEKDAYS.map((_, i) => el("input", { type: "checkbox", "data-nopersist": true,
    checked: Array.isArray(weekdays) && weekdays.includes(i) }));
  return {
    node: el("span", { class: "row", style: "gap:4px;flex-wrap:wrap" },
      boxes.map((box, i) => el("label", { class: "day-chip", title: WEEKDAYS[i] }, box,
        el("span", {}, WEEKDAYS_SHORT[i])))),
    boxes,
    value: () => boxes.flatMap((box, i) => (box.checked ? [i] : [])),
  };
}

/** The cron field of the Custom cadence. It judges the SHAPE only, five fields; whether each one
 *  parses is the server's answer on save. */
function cronField(cron) {
  const input = el("input", { type: "text", value: cron || "", "data-custom-cron": "",
    "data-nopersist": true, spellcheck: "false", placeholder: "0 6,14 * * *",
    "aria-label": "cron expression", class: "mono", style: "width:16ch" });
  const shape = el("span", { class: "muted small" });
  const check = () => {
    const n = input.value.trim().split(/\s+/).filter(Boolean).length;
    input.setAttribute("aria-invalid", String(n !== 5));
    shape.textContent = n === 5 ? CRON_FIELDS
      : `a cron has five fields (${CRON_FIELDS}) — this has ${n}`;
  };
  return { input, shape, check };
}

/** What a lane-managed routine whose file still records a cron is offered. The lane decides when
 *  the routine fires, so clearing changes no firing; `[data-clear-cron]` is the address the setup
 *  surface's fix link lands on. */
function staleCronRow(stored, onClearCron) {
  const button = el("button", { type: "button", class: "btn small", "data-clear-cron": "" },
    "clear the stored cron");
  const row = el("div", { class: "mt" },
    el("div", { class: "muted small" }, "this file records a cron of its own — ",
      el("code", {}, stored), " — which nothing fires on while the lane is scheduled"),
    el("div", { class: "row mt", style: "gap:8px" }, button,
      el("span", { class: "muted small" },
        "clearing changes no firing: the routine still runs with the lane, on the lane's "
        + "clock. What changes is the file — it stops claiming a time of its own.")));
  button.onclick = async () => {
    button.disabled = true;
    try {
      await onClearCron();
      row.replaceChildren(el("div", { class: "muted small" },
        "cleared — this file records no time of its own; the lane's clock is the only one"));
    } catch { button.disabled = false; }   // the caller has said why; let it be retried
  };
  return row;
}

/**
 * Edit the friendly spec `initial`; returns `{ node, value() }`. `serverTz` names the zone the
 * times are read in. Options:
 *   onChange({friendly})  every edit as it is made, for a caller that keeps a draft
 *   allowDisabled         offer "disabled", a routine's off switch
 *   laneManaged {id,name} the SCHEDULED lane that fires this routine: the cadence locks on it, and
 *                         value() is the stored spec unchanged, so a save never rewrites the cron
 *   onClearCron()         clear a cron the lane suppresses; a rejection keeps the button live
 */
export function scheduleEditor(initial = { frequency: "manual" }, serverTz = "", {
  onChange, allowDisabled = false, laneManaged: lane = null, onClearCron } = {}) {
  const spec = { time: "07:00", weekdays: [1], day: 1, minute: 0, ...initial };
  const number = (min, max, value) => el("input", { type: "number", min, max, value,
    style: "width:70px", "data-nopersist": true });
  const cadence = cadenceSelect(spec.frequency, { lane, allowDisabled });
  const time = el("input", { type: "time", value: spec.time, "data-nopersist": true });
  const minute = number(0, 59, spec.minute);
  const day = number(1, 31, spec.day);
  const weekdays = weekdayToggles(spec.weekdays);
  const cron = cronField(spec.cron);
  const detail = el("span", { class: "row", style: "gap:6px;flex-wrap:wrap" });

  function specFor(frequency) {
    switch (frequency) {
      case "disabled": case "manual": return { frequency };
      case "lane-managed": return initial.frequency === "disabled" ? { frequency: "manual" } : initial;
      case "custom": return { frequency, cron: cron.input.value.trim() };
      case "hourly": return { frequency, minute: Number(minute.value) };
      case "daily": return { frequency, time: time.value };
      case "weekly": return { frequency, time: time.value, weekdays: weekdays.value() };
      default: return { frequency: "monthly", time: time.value, day: Number(day.value) };
    }
  }

  function inputsFor(frequency) {
    const muted = (text) => el("span", { class: "muted" }, text);
    switch (frequency) {
      case "disabled": return [muted("no new runs — including manual and triggered starts; "
        + "existing runs are unchanged")];
      case "lane-managed": return [muted("fires with lane "),
        el("a", { href: "#/routines" }, lane.name || lane.id),
        muted(" — this routine's own schedule is suppressed while the lane is scheduled")];
      case "hourly": return ["at minute", minute];
      case "daily": return ["at", time];
      case "weekly": return ["on", weekdays.node, "at", time];
      case "monthly": return ["on day", day, "at", time];
      case "custom": return [cron.input, cron.shape];
      default: return [muted("runs only when you click Run now")];
    }
  }

  let shown = cadence.value;
  function showInputs() {
    // Custom starts from the cadence it replaces, as text to extend
    if (cadence.value === "custom" && shown !== "custom" && !cron.input.value.trim()) {
      cron.input.value = friendlyToCron(specFor(shown));
    }
    shown = cadence.value;
    cron.check();
    detail.replaceChildren(...inputsFor(shown));
  }
  showInputs();

  const value = () => specFor(cadence.value);
  const report = () => onChange?.({ friendly: value() });
  cadence.addEventListener("change", showInputs);
  for (const input of [cadence, time, minute, day, ...weekdays.boxes]) {
    input.addEventListener("change", report);
  }
  cron.input.addEventListener("input", () => { cron.check(); report(); });

  // "disabled" is the off switch, not a stored time: clearing it would switch the routine back on
  const stale = lane && onClearCron && spec.frequency
    && !["manual", "disabled"].includes(spec.frequency);
  const node = el("div", {},
    el("div", { class: "row", style: "gap:8px" }, cadence, detail),
    stale ? staleCronRow(spec.cron || spec.frequency, onClearCron) : null,
    serverTz ? el("div", { class: "muted small", style: "margin-top:4px" },
      `times are in the server's timezone (${serverTz})`) : null);
  return { node, value };
}
