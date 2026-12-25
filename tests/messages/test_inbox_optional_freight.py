"""The optional keys of the `msg-*` inbox shape have ONE spelling, owned by the module that
owns the shape (F879 item F-12): three readers had three spellings and they had drifted, so a
malformed `attachments` value rendered on the routine's own Messages panel and raised on the
global one.
"""

from __future__ import annotations

from rsched.messages.inbox import optional_freight


def test_attachments_and_report_are_carried_when_they_are_there():
    out = optional_freight({"text": "x", "attachments": ["a/b.png"], "report": "R1"})
    assert out == {"attachments": ["a/b.png"], "report": "R1"}


def test_an_absent_key_is_absent_rather_than_empty():
    """A reader tests presence, so an empty list meaning "none" is a second way to say
    nothing — and the row would grow a key on every message that has no attachment."""
    assert optional_freight({"text": "x"}) == {}
    assert optional_freight({"text": "x", "attachments": [], "report": ""}) == {}


def test_a_malformed_attachments_value_is_dropped_rather_than_iterated():
    """THE DRIFT this exists to end. One reader guarded with `isinstance(…, list)` and one did
    not: a string would be iterated into one row per CHARACTER, and a dict or int would raise
    — on the global Messages page only, for the same message file.
    """
    for bad in ("a/b.png", {"path": "a/b.png"}, 7, True, None):
        assert optional_freight({"text": "x", "attachments": bad}) == {}


def test_a_report_id_is_always_a_string():
    """One reader passed `report` through raw, so a number in the file reached the page as a
    number where every other reader had already made it text."""
    assert optional_freight({"report": 17})["report"] == "17"


def test_every_reader_of_the_shape_agrees_on_a_malformed_value(tmp_path):
    """The point of one owner: the two page readers must now answer a bad file identically.
    Before this they did not — which is the whole of F-12.
    """
    from rsched.core.paths import atomic_write_json
    from rsched.messages.audit_feedback import queued_messages
    from rsched.readmodels.messages import _msg_row

    inbox = tmp_path / "inbox"
    inbox.mkdir(parents=True)
    atomic_write_json(inbox / "msg-20260101-000000-bad.json",
                      {"text": "a message", "ts": "2026-01-01T00:00:00+00:00",
                       "attachments": "not-a-list", "report": 17})

    page_row = _msg_row(inbox / "msg-20260101-000000-bad.json", folder="inbox", editable=True)
    audit_rows = queued_messages(tmp_path)

    assert "attachments" not in page_row
    assert len(audit_rows) == 1 and "attachments" not in audit_rows[0]
    assert page_row["report"] == "17" and audit_rows[0]["report"] == "17"
