"""The daemon forwards each record an engine appends to its run's LLM sidecar while the run lives,
and once more what was written just before it ended; nothing it meets there ends the tail.
"""

from __future__ import annotations

import asyncio
import contextlib
import json

import pytest

import rsched.daemon.llm_tailer as tailer_mod
from daemon_builders import until


@pytest.fixture
async def tail(tmp_path, monkeypatch):
    """A tail over an empty sidecar: its file, the records it delivered, how many polls it has
    finished, and a way to stop it."""
    class Tail:
        def __init__(self) -> None:
            self.path, self.got, self.polls = tmp_path / "llm-tasks.jsonl", [], 0

        async def polled(self) -> None:
            """Return once a poll that began after this call is over."""
            seen = self.polls
            await until(lambda: self.polls >= seen + 2)

        async def stop(self) -> None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        def append(self, data: bytes) -> None:
            with self.path.open("ab") as stream:
                stream.write(data)

    it = Tail()
    real = asyncio.sleep

    async def pause(_seconds):
        it.polls += 1
        await real(0.001)
    monkeypatch.setattr(tailer_mod, "asyncio", type("A", (), {
        "sleep": staticmethod(pause), "to_thread": staticmethod(asyncio.to_thread)}))
    task = asyncio.create_task(tailer_mod.tail_llm_sidecar(tmp_path, it.got.append))
    it.task = task
    yield it
    await it.stop()


def _line(rid, phase, **extra) -> bytes:
    return (json.dumps({"id": rid, "phase": phase, **extra}, ensure_ascii=False) + "\n").encode()


async def test_records_arrive_while_the_run_lives(tail):
    await tail.polled()                                 # no file yet is no error
    tail.append(_line("a", "started"))
    await until(lambda: len(tail.got) == 1)
    tail.append(_line("a", "finished"))
    await until(lambda: len(tail.got) == 2)
    assert [r["phase"] for r in tail.got] == ["started", "finished"]


async def test_what_an_engine_wrote_last_is_delivered_on_the_way_out(tail, monkeypatch):
    """The run ends between two polls, so its final records are read by nothing else."""
    await tail.polled()
    monkeypatch.setattr(tailer_mod.asyncio, "sleep", lambda _s: asyncio.Event().wait())
    await asyncio.sleep(0.01)
    tail.append(_line("z", "finished"))
    await tail.stop()
    assert [r["id"] for r in tail.got] == ["z"]


async def test_a_record_read_mid_character_is_read_whole_later(tail):
    """A read during a write can stop inside a multi-byte character, on which a strict read
    raises: the tail outlives that poll, and the record arrives once."""
    whole = _line("a", "started", purpose="Compaction · archival")
    cut = whole.index("·".encode()) + 1
    tail.append(whole[:cut])
    await tail.polled()
    assert tail.got == [] and not tail.task.done()
    tail.append(whole[cut:])
    await until(lambda: tail.got)
    await tail.polled()
    assert [r["purpose"] for r in tail.got] == ["Compaction · archival"]
