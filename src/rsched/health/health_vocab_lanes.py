"""The LANE family of the health stream's vocabulary — the event names a lane's own fires and
chains write, with what each one means.

Split out of `src/rsched/health/health_vocab.py`, which prescribes this seam: a list in a docstring
cannot be split, a tuple can, so a family that outgrows that file moves to a module of its own
and is JOINED there. Lanes are a distinct subject (`src/rsched/fleet/lanes.py`,
`src/rsched/daemon/lane_runs.py`), so this is the family that moved. `EVENTS` below is joined
into `health_vocab.EVENTS`, which stays the ONE list every reader of
`.control/health-events.jsonl` filters on — nothing reads this tuple on its own, and
`tests/test_health_events.py` still checks the joined result against the real call sites in both
directions.

What each event MEANS, one paragraph per event (the payload keys it carries are named there):

lane_chain_done / lane_chain_stopped: a sequential lane chain ended (daemon/lane_runs, F316).
routine = the lane id, run_id = the chain record id (lr-...), detail = how many arm-time members
RAN, were skipped, were not-ok, went unreached (F826, lane_runs.chain_detail). A lane id is OPAQUE:
a lane keeps the id it was created with, so resolve it against the lane store (rsched.fleet.lanes)
rather than reading a prefix. The in-flight file is consumed then: this is the chain's durable
record - and a scheduled lane's periodic done event is a HEARTBEAT: its absence across a schedule
period means the lane starved (F316's defect class: a week of missed fires with zero signal).

lane_chain_member_skipped: a chain named a member that is not a routine in any home - routine =
the member slug, detail names the lane and whether the chain stopped or continued past it. A
member the user switched off, or one that retired on its own final goal, is a deliberate skip
and logs nothing.

lane_fire_refused: a DUE scheduled lane fire armed nothing because the previous chain
is still in flight (the lane analog of fire_refused; routine = the lane id, run_id
empty). One-off overlap is benign; a run of these is a wedged chain starving the lane.

lane_fire_paused: a DUE fire of a scheduled lane was skipped because global scheduling is
paused. routine = the lane id, run_id empty, carrying `cron` and `next_fire`, because the COST
of a dropped fire is the cron interval and not the pause. It is written by
`daemon/pause_skip.py`, which writes the routine's own `fire_paused` the same way — and that
event's paragraph in `src/rsched/health/health_vocab.py` holds the rule both halves obey: nothing
makes a dropped fire up, so no catchup event exists for either of them.

lane_fire_missed: a scheduled lane's fire came due while the daemon was DOWN - the lane analog
of `fire_missed` (`daemon/firemiss.py`): routine = the lane id, run_id empty, `due` the missed
time. Without it a restart-straddled fire was visible only as a missing heartbeat.
"""

from __future__ import annotations

#: The lane family's event names, joined into `health_vocab.EVENTS` — read through the module
#: (`from . import health_vocab_lanes`) rather than imported by value, so the ONE vocabulary a
#: reader filters on stays the joined tuple there.
EVENTS: tuple[str, ...] = (
    "lane_chain_done",
    "lane_chain_stopped",
    "lane_chain_member_skipped",
    "lane_fire_refused",
    "lane_fire_paused",
    "lane_fire_missed",
)
