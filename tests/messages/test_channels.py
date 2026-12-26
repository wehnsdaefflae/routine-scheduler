"""A message's `via` is its delivery POLICY: who may read it, when, and whether it is a person
speaking. The set is closed, and its members are read off one table here."""

from __future__ import annotations

import pytest

from rsched.messages import channels, inbox

#: via → (a live run takes it at its next turn, a finished run is re-opened for it, a person
#: wrote it). A fresh run's boot reads every one, so a channel that is not live waits for that.
POLICY = {
    "":              (False, False, True),
    "conversation":  (True,  True,  True),
    "web":           (True,  True,  True),
    "web-converse":  (True,  True,  True),
    "web-audit":     (False, False, True),
    "report":        (False, False, False),
    "background":    (True,  False, False),
    "branch":        (True,  False, False),
    "schedule_once": (True,  False, False),
    "oversight":     (True,  False, False),
    "trigger":       (False, False, False),
    "pending":       (False, False, False),
    "hook":          (False, False, False),
}


def test_every_channel_has_a_policy_written_down():
    """A new channel is a decision about who reads it: it fails here until its row is written."""
    assert set(POLICY) == channels.VIAS


@pytest.mark.parametrize("via", sorted(POLICY))
def test_a_message_is_read_by_the_run_its_channel_names(tmp_path, via):
    """What a live run leaves behind stays queued, unread, for the next fresh run. A reminder
    a conversation set for itself is live: it fires by RESUMING, and no fresh run ever comes."""
    live, reopens, person = POLICY[via]
    inbox.file_message(tmp_path, "hello", via=via)
    assert inbox.has_pending_messages(tmp_path, vias=channels.USER_MESSAGE_VIAS) is reopens
    assert inbox.has_pending_messages(tmp_path, vias=channels.LIVE_MESSAGE_VIAS) is live
    assert channels.user_authored(via) is person
    assert channels.delivery(via, live=True) == ("mid-run" if live else "next-run")
    assert channels.delivery(via, live=False) == "next-run"
    taken = inbox.drain_messages(tmp_path, tmp_path / "c", vias=channels.LIVE_MESSAGE_VIAS)
    left = inbox.drain_messages(tmp_path, tmp_path / "c")
    assert ([m["via"] for m in taken], [m["via"] for m in left]) == (
        ([via], []) if live else ([], [via]))


def test_a_channel_nobody_chose_is_refused_and_files_nothing(tmp_path):
    """A typo would otherwise be a delivery policy nobody decided."""
    with pytest.raises(ValueError, match="unknown inbox via"):
        inbox.file_message(tmp_path, "hello", via="conversaton")
    assert not (tmp_path / "inbox").exists()
