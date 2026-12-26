"""Which lines of an engine's stderr the daemon repeats in its own log."""

import io
import logging
from types import SimpleNamespace

from rsched.cli import run
from rsched.daemon.engine_process import notable_stderr


def test_only_warnings_errors_and_tracebacks_are_kept():
    assert notable_stderr(b"") == ""
    assert notable_stderr(b"2026 rsched INFO run_started\n2026 rsched INFO run_finished") == ""
    out = notable_stderr(b"2026 rsched INFO ok\n"
                         b"2026 rsched.util_stats WARNING snapshot write to /x failed: boom\n"
                         b"2026 rsched INFO more")
    assert "WARNING" in out and "snapshot write to /x failed" in out and "INFO" not in out
    assert "Traceback (most recent call last)" in notable_stderr(
        b"Traceback (most recent call last):\n  File ...\nValueError: x")


def test_a_flood_of_errors_is_cut_to_its_last_lines():
    flood = b"\n".join(f"2026 rsched ERROR e{i}".encode() for i in range(50))
    kept = notable_stderr(flood, max_lines=12)
    assert kept.count("ERROR") == 12 and "e49" in kept and "e0 " not in kept


def test_a_warning_logged_the_way_an_engine_logs_is_kept(monkeypatch):
    """The matcher reads the level NAME, so it holds only while `engine-run`'s own logging format
    writes one: the line here is produced by that configuration, never typed by hand."""
    seen: dict = {}
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: seen.update(kw))
    monkeypatch.setattr("rsched.core.oomrank.mark_run_expendable", lambda: "")
    missing = SimpleNamespace(config="/nonexistent/config.yaml", homes="")
    assert run.cmd_engine_run(missing) == 2          # refused at the config, logging already set
    written = io.StringIO()
    handler = logging.StreamHandler(written)
    handler.setFormatter(logging.Formatter(seen["format"]))
    logger = logging.Logger("engine", level=seen["level"])  # noqa: LOG001 — registers nothing
    logger.addHandler(handler)
    logger.info("routine noise")
    logger.warning("snapshot write to /x failed: boom")
    out = notable_stderr(written.getvalue().encode())
    assert "WARNING" in out and "snapshot write to /x failed" in out
    assert "routine noise" not in out
