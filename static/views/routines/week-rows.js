// The rows of the week strip: which routine or lane gets one, what fires on it, and in which order.
//
// A lane's members share its row. An UNSCHEDULED lane's row carries its members' own fires; a SCHEDULED
// one the LANE's, at each of which the members run one after another — their own crons are suppressed,
// and the server sends no fires for them.

const RUNS_AVERAGED = 5;

/** A routine's recent wall-clock time as `{ secs, n }`: the mean of its newest few runs that recorded
 *  one, so that old runs do not hold the bar back. Null when none did. */
export function averageRuntime(routine) {
  const times = (routine.recent_runs || []).map((r) => r.elapsed_s)
    .filter((v) => typeof v === "number" && v >= 0).slice(0, RUNS_AVERAGED);
  return times.length ? { secs: times.reduce((a, b) => a + b, 0) / times.length, n: times.length }
                      : null;
}

const nextOf = (times, now) => times.find((t) => t >= now) ?? Infinity;

/**
 * The rows with something in view, the one that fires next first. `fleet` is fleet.js's, `routines`
 * the ones that pass the page's filters, `view` is `{ from, to, now }` in epoch ms. A row is
 * `{ lane, members, laneFires }`: `lane` is null for a routine on its own, a member is
 * `{ routine, fires, oneShots }`.
 */
export function weekRows(routines, fleet, { from, to, now }) {
  const inView = (times) => (times || []).filter((t) => t >= from && t < to);
  const members = new Map(routines.map((routine) => [routine.slug, { routine,
    fires: inView(fleet.fires.get(routine.slug)),
    oneShots: inView(fleet.oneShots.get(routine.slug)) }]));
  const firesItself = (m) => m.fires.length > 0 || m.oneShots.length > 0;

  const laneRows = fleet.lanes.map((lane) => ({ lane,
    members: lane.members.map((slug) => members.get(slug))
      .filter((m) => m && (lane.cron || firesItself(m))),
    laneFires: lane.cron ? inView(lane.fires) : [] }))
    .filter((row) => row.members.length && (row.laneFires.length || row.members.some(firesItself)));
  const ownRows = [...members.values()]
    .filter((m) => firesItself(m) && !fleet.laneOf.has(m.routine.slug))
    .map((m) => ({ lane: null, members: [m], laneFires: [] }));

  const next = (row) => Math.min(nextOf(row.laneFires, now),
    ...row.members.flatMap((m) => [nextOf(m.fires, now), nextOf(m.oneShots, now)]));
  return [...laneRows, ...ownRows].map((row) => ({ row, at: next(row) }))
    .sort((a, b) => (a.at === b.at ? 0 : a.at - b.at)).map(({ row }) => row);
}
