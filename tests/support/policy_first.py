"""tests/policy runs FIRST, and its first red ends the session: a broken convention is known in
seconds, and nothing the rest of the suite says about that tree is worth its minutes.

xdist gives each worker one contiguous share of the collection, so moving the policy items to the
front hands them to one worker, which parses the tree once (tree_index.py) while the others work.
A worker drains its queue even after the controller has decided to stop, so the decision travels
as a file every worker looks for between tests. A selection of policy tests alone runs whole, and
so does one that NAMES its tests: the release gate re-runs a stage's failures by node id, and one
the re-run never reached would read as one that passed.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

FOLDER = "tests/policy/"


class PolicyFirst:
    """The plugin tests/conftest.py registers in every process of the session."""

    def __init__(self, config):
        self.is_worker = hasattr(config, "workerinput")
        self.session: pytest.Session | None = None
        self.goes_further = False          # is there anything after the policy stage to skip?
        if self.is_worker:
            self.stop = Path(config.workerinput["policy_stop"])
        else:
            self._own = tempfile.TemporaryDirectory(prefix="rsched-policy-")
            self.stop = Path(self._own.name) / "stop"

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node) -> None:
        """Tell a worker where the decision to stop will be."""
        node.workerinput["policy_stop"] = str(self.stop)

    def pytest_sessionstart(self, session) -> None:
        self.session = session

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items) -> None:
        """Policy to the front, every other order kept."""
        items.sort(key=lambda item: not item.nodeid.startswith(FOLDER))
        named = all("::" in arg for arg in config.args)
        self.goes_further = (bool(items) and not named
                             and not items[-1].nodeid.startswith(FOLDER))

    def pytest_runtest_logreport(self, report) -> None:
        """A policy failure that its reruns did not clear is the decision to stop. It is taken
        where the test RAN; a controller only replays the report, and ends its own loop too."""
        if not (report.failed and report.nodeid.startswith(FOLDER)):
            return
        if self.goes_further:
            self.stop.write_text(report.nodeid, encoding="utf-8")
        if self.stop.exists():
            self._end()

    def pytest_runtest_logfinish(self) -> None:
        if self.stop.exists():
            self._end()

    def _end(self) -> None:
        assert self.session is not None
        why = (f"{self.stop.read_text(encoding='utf-8')} failed: the rest of the suite did not "
               "run (tests/support/policy_first.py)")
        self.session.shouldstop = why
        controller = self.session.config.pluginmanager.get_plugin("dsession")
        if controller is not None:
            controller.shouldstop = why

    def pytest_unconfigure(self) -> None:
        if not self.is_worker:
            self._own.cleanup()
