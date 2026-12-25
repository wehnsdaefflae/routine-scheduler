// What a drop on the week strip does (week-grid-drag.js names the moves). Each is a change of TIMING:
// who fires when, and in which lane. What a routine may do and reach is its own config, untouched here.

import { cronToFriendly, specAtInstant } from "/static/components/settings/friendly-spec.js";
import { api } from "/static/data/api.js";
import { fmtWeekdayTime } from "/static/lib/format.js";
import { toast, toastError } from "/static/lib/util.js";
import { nameOf } from "/static/views/routines/fleet.js";
import { movedMember, saveMembers } from "/static/views/routines/lane-members.js";

/** The strip's drag handlers. `fleet()` is what the page shows now; `reload()` redraws the strip from
 *  the server after every drop, a refused one included. */
export function weekDrops({ fleet, reload }) {
  const routine = (slug) => fleet().routines.find((r) => r.slug === slug) || { slug };
  const name = (slug) => nameOf(routine(slug));

  async function drop(change, said) {
    try { await change(); toast(said); } catch (err) { toastError(err); }
    await reload();
  }

  /** Re-time a stored cron to `when`; a custom one has no single time to move. */
  function retime(path, { cron, when, said, custom }) {
    const friendly = specAtInstant(cronToFriendly(cron), when, fleet().serverTz);
    if (!friendly) { toast(custom, 4000, { error: true }); return undefined; }
    return drop(() => api(path, { method: "PATCH", body: { schedule: { friendly } } }),
      `${said} → ${fmtWeekdayTime(when)}`);
  }

  return {
    reorder(lane, slug, target, after) {
      const order = movedMember(lane.members, slug, target, after);
      return drop(() => saveMembers(lane.id, order),
        `${name(slug)} → position ${order.indexOf(slug) + 1} in ${lane.name}`);
    },
    join: (lane, slug, from) => drop(async () => {
      // leave first: a routine is in at most one lane, and the store refuses a second claim
      if (from) await saveMembers(from.id, from.members.filter((s) => s !== slug));
      await saveMembers(lane.id, [...lane.members, slug]);
    }, `${name(slug)} joined ${lane.name}`),
    leave: (lane, slug) => drop(
      () => saveMembers(lane.id, lane.members.filter((s) => s !== slug)),
      `${name(slug)} left ${lane.name}`),
    reschedule: (slug, when) => retime(`/api/routines/${slug}`, { cron: routine(slug).cron, when,
      said: name(slug), custom: "custom schedule — edit it on the routine page" }),
    rescheduleLane: (lane, when) => retime(`/api/lanes/${lane.id}`, { cron: lane.cron, when,
      said: `lane ${lane.name}`, custom: "custom lane schedule — edit it in the lane editor" }),
  };
}
