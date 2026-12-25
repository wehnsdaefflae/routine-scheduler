"""gate_progress — the pytest plugin that records durable per-test progress for a gate.

Every gated invocation loads it (`-p gate_progress`) and it appends one JSON row per test
event to the file `AUDIT_GATE_PROGRESS` names. The gate reads that ledger for what failed,
what never finished and when the first test began. Recording is best-effort: a diagnostic may
never fail the session it measures.
"""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

#: Whether this process is an xdist CONTROLLER, which replays every worker's runtest hooks.
#: Only the process that RAN a test records it, or every count read back would be doubled
#: under `-n auto` and single under `-n 0`.
_REPLAYING_CONTROLLER = False


def pytest_configure(config):
    global _REPLAYING_CONTROLLER  # noqa: PLW0603 — plugin state, set once, read by the hooks
    _REPLAYING_CONTROLLER = (not os.environ.get('PYTEST_XDIST_WORKER')
                             and getattr(config.option, 'dist', 'no') != 'no')


def record(event, **fields):
    """Append one progress row. BEST-EFFORT BY CONSTRUCTION: a diagnostic may never fail the
    session it is measuring.

    These hooks fire inside pytest's runtest log hooks, where ANY exception becomes an
    INTERNALERROR that kills the whole session with no recorded failure. So the guard is
    `Exception`, not `OSError` alone: an unwritable destination and a field `json.dumps`
    cannot serialize are equally fatal there.
    """
    destination = os.environ.get('AUDIT_GATE_PROGRESS')
    if not destination:
        return
    try:
        row = dict(event=event, time=time.time(), pid=os.getpid(),
                   worker=os.environ.get('PYTEST_XDIST_WORKER', 'controller'), **fields)
        payload = (json.dumps(row) + '\n').encode()
        fd = os.open(Path(destination), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
    except Exception:       # the SUITE is what is measured, never this row
        return


def pytest_runtest_logstart(nodeid):
    if not _REPLAYING_CONTROLLER:
        record('start', nodeid=nodeid)


def pytest_runtest_logreport(report):
    if _REPLAYING_CONTROLLER:
        return
    record('report', nodeid=report.nodeid, phase=report.when,
           outcome=report.outcome, duration=report.duration,
           failure=str(report.longrepr) if report.failed or report.outcome == 'rerun' else '')


def pytest_runtest_logfinish(nodeid):
    if not _REPLAYING_CONTROLLER:
        record('finish', nodeid=nodeid)


def pytest_runtest_call(item):
    page = item.funcargs.get('ui_page')
    if page is None:
        return
    # Record only local fixture request paths/statuses, never headers or credentials.
    pending = {}
    item._audit_pending_requests = pending

    def started(request):
        pending[id(request)] = {'method': request.method,
                                'path': urlsplit(request.url).path,
                                'started': time.monotonic()}

    def ended(request):
        pending.pop(id(request), None)

    def failed(request):
        record('browser_request_failed', nodeid=item.nodeid,
               path=urlsplit(request.url).path, error=request.failure)
        ended(request)
    page.on('request', started)
    page.on('requestfinished', ended)
    page.on('requestfailed', failed)


def pytest_runtest_makereport(item, call):
    if call.excinfo is None or call.when != 'call':
        return
    page = item.funcargs.get('ui_page')
    if page is None:
        return
    try:
        record('browser_failure', nodeid=item.nodeid, url=page.url,
               body=page.locator('body').inner_text(timeout=3000),
               errors=getattr(item.funcargs.get('ui'), 'js_errors', []),
               pending_requests=list(getattr(item, '_audit_pending_requests', {}).values()))
    except Exception as exc:
        record('browser_diagnostic_failed', nodeid=item.nodeid, error=str(exc))


def pytest_sessionfinish(exitstatus):
    record('session_finish', exitstatus=int(exitstatus))
