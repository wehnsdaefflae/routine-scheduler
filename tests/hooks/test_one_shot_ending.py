"""A one-shot a person cancels from the routine's page ends on the hook stream: a later row about
the same id beside the arming row, which stays as it was written. Without it the stream would go
on listing the one-shot as armed, and then as overdue."""

from __future__ import annotations

from rsched.hooks import store as hookstore
from rsched.readmodels import hook_activity


def test_a_one_shot_cancelled_from_its_page_is_no_longer_what_fires_next(api_client, make_routine):
    """The arming row is still the first one, the ending is the second, and the fold that reads
    them no longer lists the one-shot."""
    client, _tmp = api_client
    make_routine(slug="weekly")
    server = client.app.state.server
    armed = client.post("/api/routines/weekly/schedule-once", json={"fire_at": "+2h"})
    assert armed.status_code == 201, armed.text
    [arming] = hookstore.read_hooks(server.routines_home)
    assert [row["hook"] for row in hook_activity.next_fires(server)] == [arming.id]

    assert client.delete(f"/api/routines/weekly/schedule-once/{arming.id}").status_code == 200

    first, ending = hookstore.read_hooks(server.routines_home)
    assert first == arming
    assert (ending.id, ending.trigger["event"], ending.disposition) == (
        arming.id, "cancelled", "settled")
    assert hook_activity.next_fires(server) == []
