"""gate_progress — pytest plugin recording durable per-test progress for release gates."""
import json
import os
import time
from pathlib import Path

#: Under xdist the CONTROLLER replays every worker's runtest hooks, so each test used to be
#: recorded twice — once by the worker that ran it and once by the controller, which stamps
#: itself `worker=controller`. Every count read back off the ledger was then DOUBLED under
#: `-n auto` and single under `-n 0`, which is the worst shape a measurement can have: right
#: in the configuration nobody uses. Only the process that RAN the test records it.
_REPLAYING_CONTROLLER = False


def pytest_configure(config):
    global _REPLAYING_CONTROLLER  # noqa: PLW0603 — plugin state, set once, read by the hooks
    _REPLAYING_CONTROLLER = (not os.environ.get('PYTEST_XDIST_WORKER')
                             and getattr(config.option, 'dist', 'no') != 'no')


def record(event, **fields):
    """Append one progress row. BEST-EFFORT BY CONSTRUCTION: a diagnostic may never fail the
    session it is measuring.

    Why the blanket guard (R3093, scheduler-builder, 2026-10-30): these hooks fire inside
    `pytest_runtest_logstart/logreport/logfinish`, where ANY exception becomes
    `INTERNALERROR` and kills the whole session — no recorded failure, exit 3, and
    `candidate_gate` classifies that `timeout`, i.e. "nothing is known". It happened three
    times in one hour on three different trees: `tests/test_uitest_runner.py::
    test_the_job_file_carries_no_credential` monkeypatches `AUDIT_GATE_PROGRESS` to an
    unwritable path to prove `job.json` carries the var's NAME and not a credential, and that
    value is still in effect for the very `logreport` of that test → `FileNotFoundError`
    inside the hook → every release gate over main died there. The repo-side trigger was
    removed in 0.479.0 `7cf0a5fe`, but the NEXT unwritable destination does it again, so the
    guard is the fix that matters.

    `Exception`, not `OSError` alone: an unserializable field would raise `TypeError` from
    `json.dumps` with exactly the same fatal consequence. This is the discipline the engine's
    own best-effort seams already apply (`engine/notes.capture`, `restart.
    mark_deliberate_shutdown`, `log_health_event` — all documented as never blocking what
    they describe); this plugin was the one write in that family without it.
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
    except Exception:       # see the docstring: the SUITE is what is measured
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
    from urllib.parse import urlsplit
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
