// The browser's half of the friendly schedule vocabulary (`rsched/config/schedule.py`): a spec is
// {frequency, time, minute, weekdays, day, cron}, with only the keys its cadence reads. The server
// parses every spec that is saved; what is here reads a stored cron and starts an edit, so its
// shapes and its "custom" fallback have to match the server's.

export const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                         "Saturday"];
export const WEEKDAYS_SHORT = WEEKDAYS.map((day) => day.slice(0, 3));

const two = (n) => String(n).padStart(2, "0");
const isNumber = (field) => /^\d+$/.test(field);

/** A cron day-of-week field (digits, commas, simple ranges) as a sorted weekday set, or null when
 *  it is anything else. */
function parseDow(field) {
  const days = new Set();
  for (const part of field.split(",")) {
    if (!/^\d(-\d)?$/.test(part)) return null;
    const [from, to = from] = part.split("-").map(Number);
    if (from > to || to > 6) return null;
    for (let day = from; day <= to; day++) days.add(day);
  }
  return [...days].sort((a, b) => a - b);
}

/** Cron → friendly spec. The four simple cadences round-trip; anything else comes back as
 *  {frequency: "custom", cron}, edited as cron text and not re-timed by a drag. */
export function cronToFriendly(cron) {
  const text = (cron || "").trim();
  if (!text) return { frequency: "manual" };
  const custom = { frequency: "custom", cron: text };
  const fields = text.split(/\s+/);
  if (fields.length !== 5) return custom;
  const [minute, hour, dom, month, dow] = fields;
  if (month !== "*" || !isNumber(minute)) return custom;
  if (hour === "*" && dom === "*" && dow === "*") return { frequency: "hourly", minute: +minute };
  if (!isNumber(hour)) return custom;
  const time = `${two(+hour)}:${two(+minute)}`;
  if (dom === "*" && dow === "*") return { frequency: "daily", time };
  if (dom === "*") {
    const weekdays = parseDow(dow);
    return weekdays ? { frequency: "weekly", time, weekdays } : custom;
  }
  if (dow === "*" && isNumber(dom)) return { frequency: "monthly", time, day: +dom };
  return custom;
}

/** Friendly spec → cron, as the starting text of a Custom field: "" for a spec without one. */
export function friendlyToCron(spec) {
  const [hour, minute] = String(spec.time || "07:00").split(":").map(Number);
  if (spec.frequency === "hourly") return `${spec.minute} * * * *`;
  if (spec.frequency === "daily") return `${minute} ${hour} * * *`;
  if (spec.frequency === "weekly" && spec.weekdays?.length) {
    return `${minute} ${hour} * * ${spec.weekdays.join(",")}`;
  }
  if (spec.frequency === "monthly") return `${minute} ${hour} ${spec.day} * *`;
  return "";
}

/** `spec` re-timed to fire at `date`, its cadence kept: weekly also takes the drop's weekday,
 *  monthly its day of the month, hourly its minute. Read in the server's timezone `tz`, where the
 *  cron is stored (the browser's when unknown). Null for a cadence with nothing to drag. */
export function specAtInstant(spec, date, tz = "") {
  const frequency = spec?.frequency;
  if (!frequency || frequency === "manual" || frequency === "custom") return null;
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: tz || undefined, hourCycle: "h23",
    hour: "2-digit", minute: "2-digit", weekday: "short", day: "numeric" }).formatToParts(date);
  const part = (type) => parts.find((x) => x.type === type)?.value || "";
  const time = `${part("hour")}:${part("minute")}`;
  if (frequency === "hourly") return { frequency, minute: +part("minute") };
  if (frequency === "daily") return { frequency, time };
  if (frequency === "weekly") {
    // a SET of days keeps them: dragging one occurrence must not collapse Mon-Fri to the drop's day
    const days = Array.isArray(spec.weekdays) ? spec.weekdays : [];
    return { frequency, time, weekdays: days.length > 1 ? days
      : [WEEKDAYS_SHORT.indexOf(part("weekday"))] };
  }
  return { frequency: "monthly", time, day: +part("day") };
}
