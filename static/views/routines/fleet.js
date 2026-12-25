// The fleet as the Routines page draws it: the routines, the lanes they fire in and the fire times of
// the week, joined once so that a row, a card and the week strip agree about when a routine fires.

const instants = (stamps) => (stamps || []).map((t) => +new Date(t));

/**
 * Join what the page read: `routines`, the lanes payload (null when it could not be read), the week
 * schedule (null likewise) and `llmReady`. Returns those with
 *   lanes            in the store's order: { id, name, cron, paused, schedule_desc, members (slugs),
 *                    fires (epoch ms), record (as the store holds it) }
 *   laneOf           slug -> its lane; a routine is in at most one, which the store enforces
 *   fires, oneShots  slug -> epoch ms; a scheduled lane's member has no fires of its own
 *   serverTz         the zone crons are stored in
 */
export function joinFleet({ routines, lanesData, week, llmReady }) {
  const laneFires = new Map((week?.lanes || []).map((l) => [l.id, instants(l.fires)]));
  const lanes = (lanesData?.lanes || []).map((record) => ({
    id: record.id, name: record.name, cron: record.cron || "", paused: Boolean(record.paused),
    schedule_desc: record.schedule_desc || "", members: (record.members || []).map((m) => m.slug),
    fires: laneFires.get(record.id) || [], record }));
  const scheduled = week?.routines || [];
  return {
    routines, lanesData, llmReady, lanes,
    laneOf: new Map(lanes.flatMap((lane) => lane.members.map((slug) => [slug, lane]))),
    fires: new Map(scheduled.map((r) => [r.slug, instants(r.fires)])),
    oneShots: new Map(scheduled.map((r) => [r.slug, instants(r.one_shots)])),
    serverTz: lanesData?.server_tz || "",
  };
}

/** What a routine is called on screen. */
export const nameOf = (routine) => routine.name || routine.slug;
