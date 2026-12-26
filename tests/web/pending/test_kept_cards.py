"""The operator's "keep" on obligation cards: what holds each card off for a while."""

from __future__ import annotations

import threading

import pytest

from rsched.core.paths import read_json
from rsched.readmodels import owed_work
from rsched.web.pending import owed
from servers import make_test_server


@pytest.fixture
def server(tmp_path):
    return make_test_server(tmp_path)


def test_two_cards_kept_at_once_are_both_remembered(server, monkeypatch):
    """Decisions arrive on worker threads. The first keep is held between its read and its write
    until the second has had the chance to finish: unlocked, the first then writes the second's
    card away."""
    other_done, real = threading.Event(), owed.read_json

    def slow_first(path):
        stored = real(path)
        if threading.current_thread().name == "first":
            reading.set()
            other_done.wait(0.5)
        return stored

    reading = threading.Event()
    monkeypatch.setattr(owed, "read_json", slow_first)
    cards = [{"routine": "r", "id": f"b{n}", "from_run": f"r:{n}", "text": f"t{n}"}
             for n in (1, 2)]

    def keep(card):
        owed.decide_obligation(server, {"id": f"p-{card['id']}", "fields": card},
                               owed.Choice(choice="keep"))

    first = threading.Thread(target=keep, args=(cards[0],), name="first")
    first.start()
    assert reading.wait(5)
    second = threading.Thread(target=lambda: (keep(cards[1]), other_done.set()), name="second")
    second.start()
    first.join(10)
    second.join(10)

    kept = read_json(server.routines_home / owed_work.KEPT_FILE)
    assert set(kept) == {owed_work.card_key(card) for card in cards}
