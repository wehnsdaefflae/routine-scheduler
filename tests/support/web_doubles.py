"""What the web tests share: a clock that moves only when told, the UI trace rows a request left on
disk, a run whose files card has rows, and the noVNC server behind a relayed screen.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import httpx
import yaml

from rsched.config import ServerConfig
from rsched.core.paths import read_jsonl
from rsched.web.diagnostics.trace_store import traces_dir
from rsched.web.screens import relay
from run_builders import mk_run


class SteppedClock:
    """Stands in for the `time` module in a module that reads `time.monotonic()`: the reading is
    `now`, and only `advance` moves it, so a duration is the test's and never the machine's."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def trace_rows(server: ServerConfig, *, kind: str = "", target: str = "") -> list[dict]:
    """The rows of the UI trace store, oldest first, narrowed by kind and target when given."""
    rows = [row for day in sorted(traces_dir(server).glob("*.jsonl")) for row in read_jsonl(day)]
    return [row for row in rows if (not kind or row["kind"] == kind)
            and (not target or row["target"] == target)]


#: The timestamp of the one run `run_that_read` records.
READ_TS = "20261117-140000"


def run_that_read(routine_dir: Path, paths: Iterable) -> Path:
    """A finished run of this routine, at `READ_TS`, whose transcript read each of `paths` in
    order, one a turn: what the run page's files card lists. Returns the run dir."""
    return mk_run(routine_dir, READ_TS, "finished", transcript=[
        {"type": "observation", "turn": turn, "payload": {"kind": "read_file", "path": str(path)}}
        for turn, path in enumerate(paths, 1)])


def set_roots(routine_dir: Path, *, reads: Iterable = (), writes: Iterable = ()) -> None:
    """Rewrite the read and write roots in this routine's `routine.yaml`; both are replaced."""
    config = routine_dir / "routine.yaml"
    raw = yaml.safe_load(config.read_text(encoding="utf-8"))
    raw |= {"fs_read_roots": [str(p) for p in reads], "fs_write_roots": [str(p) for p in writes]}
    config.write_text(yaml.safe_dump(raw), encoding="utf-8")


def stub_screen_upstream(monkeypatch, answer: httpx.Response | httpx.HTTPError) -> dict:
    """Stand in for the noVNC server every relayed asset is fetched from: it gives `answer`, or
    raises it. Returns the last request, `url` and `headers` beside the client's own options;
    empty while nothing was asked."""
    asked: dict = {}

    class Client:
        def __init__(self, **options):
            self.options = options

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, url, headers=None):
            asked.update(self.options, url=url, headers=dict(headers or {}))
            if isinstance(answer, httpx.HTTPError):
                raise answer
            answer.request = httpx.Request("GET", url)
            return answer

    monkeypatch.setattr(relay.httpx, "AsyncClient", Client)
    return asked
