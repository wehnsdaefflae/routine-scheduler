# Schedule once — one future run

A **one-shot** runs a routine once at a given moment and then is gone. Use it for "check this again in three days", without a cron that somebody must
remember to delete. The operator arms one on the routine page. A run arms one with the `schedule_run` action, for its own routine or for another.

## Arming and cancelling

**On the routine page**: *Schedule & gate → more → Schedule once*. Pick a time and a reason. It takes effect at once, without the page's accept, and the list
shows every armed one-shot with a cancel button.

**In a run**: `schedule_run` needs the `scheduling` permission.

```json
{"say": "Checking again once the results are out.",
 "kind": "schedule_run",
 "target": "<routine slug>",
 "fire_at": "+3d",
 "reason": "Check whether the results page lists the final figures and report them."}
```

- `fire_at` is an ISO-8601 time (UTC when it names no zone) or an offset: `+3d`, `+2h`, `+30m`, `+45s`. It must lie in the future and within a year;
  anything else is refused with a reason.
- `reason` becomes the message the fired run reads. Write it for a run with no other context.
- `cancel: true` with an `id` cancels that one-shot; without an `id` it cancels every one armed for the target.
- The target may be any routine. A conversation may target itself, and is then resumed at that time.

**Over the API**:

| Route | Effect |
|---|---|
| `POST /api/routines/{slug}/schedule-once` | arms one: `{fire_at, reason}`; a bad time is a 422 |
| `GET /api/routines/{slug}/schedule-once` | the armed ones and the count of past fires |
| `DELETE /api/routines/{slug}/schedule-once/{id}` | cancels one |

## How it fires

Each one-shot is a file, `<routines_home>/.control/schedule-once/<slug>/req-<id>.json`, with its time, its reason and who armed it. It lives there and
not in `routine.yaml` because a run may arm one and no run writes a routine's configuration. The daemon checks the files on every tick
(`daemon/managers/schedule_once.py`).

- **Firing consumes the file.** That is the whole guarantee that it never repeats.
- **It waits for a free routine.** If the routine is running, it fires once that run has ended. Several that are due fire one after another. One
  still waiting when the daemon restarts counts as missed.
- **A missed one is skipped, not made up.** If it came due before the daemon last started, or scheduling is paused once it is due, it is removed unfired and
  recorded as an `oneshot_skipped` health event, like any missed scheduled fire.
- **It is dropped** when the routine is gone, off or retired.
- **It does not pass the [run gate](run-gates.md).** Someone asked for this run, so it starts whether or not the checks would find work.

## Where it shows

The dashboard's week strip draws armed one-shots beside the scheduled fires, and the Messages page lists them under hook activity, soonest first. Both read a
second record: arming and ending are also written to the hook stream (`rsched/scheduling/scheduleproj.py`). The files stay the source. A failed stream write
never stops a one-shot from being armed or fired, and the strip draws what only a file holds. If the two disagree, a `hook_stream_diverged` health event
names the requests.
