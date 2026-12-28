"""A DENIED NETWORK is the fifth jail decision invisible from inside the command.

Landlock denies `connect()` with EACCES, so a util or script that never declared `net: outbound`
sees `[Errno 13] Permission denied` and nothing else. Read from inside, that is indistinguishable
from a credential problem or a host that refuses — and the repair, one line in the module
docstring, is nowhere in sight. These tests pin the note that says so.
"""

from __future__ import annotations

import pytest

from rsched.execution import utils_run
from rsched.sandbox import jailnotes
from rsched.sandbox.sandbox import SandboxPolicy


@pytest.fixture
def policy(tmp_path):
    own = tmp_path / "routines" / "r"
    own.mkdir(parents=True)
    return SandboxPolicy(mode="permissive", own_dir=own)


@pytest.mark.parametrize("said", [
    "urllib.error.URLError: <urlopen error [Errno 13] Permission denied>",
    "requests.exceptions.ConnectionError: HTTPSConnectionPool(host='api.example.com', port=443): "
    "Max retries exceeded (Caused by NewConnectionError('Permission denied'))",
    "OSError: [Errno 13] Permission denied: connect to 10.0.0.2:443",
    "socket.gaierror: [Errno 13] Permission denied",
])
def test_a_denied_connect_names_the_declaration_that_would_allow_it(policy, said):
    """The whole point: the reader must learn that egress is DECLARED, not absent."""
    notes = jailnotes.jail_notes(policy, "", said, 1, net=False)

    assert "net: outbound" in notes["net_denied"]["note"]


def test_a_call_that_declared_egress_is_never_told_its_network_was_denied(policy):
    """A call the jail let out met a real network failure; sending its author to the docstring
    would be a wrong repair."""
    said = "urllib.error.URLError: <urlopen error [Errno 13] Permission denied>"

    assert "net_denied" not in jailnotes.jail_notes(policy, "", said, 1, net=True)


def test_a_call_whose_egress_is_unknown_is_asked_nothing(policy):
    """`shell` always has the network and a caller that cannot say composes no note: an
    unasked question must not be answered with a guess."""
    said = "urllib.error.URLError: <urlopen error [Errno 13] Permission denied>"

    assert "net_denied" not in jailnotes.jail_notes(policy, "", said, 1)


def test_a_successful_call_is_asked_nothing(policy):
    """As for blocked paths: only a FAILED call is diagnosed."""
    said = "warning: Permission denied while connecting to the optional cache"

    assert "net_denied" not in jailnotes.jail_notes(policy, said, "", 0, net=False)


def test_a_denied_FILE_is_not_reported_as_a_denied_network(policy):
    """Both denials are EACCES. Blaming the network for a path would send the reader to the
    wrong line of the wrong header."""
    said = "PermissionError: [Errno 13] Permission denied: '/etc/shadow'"

    assert "net_denied" not in jailnotes.jail_notes(policy, "", said, 1, net=False)


def test_the_util_call_site_reads_the_same_flag_the_jail_was_composed_from(tmp_path):
    """One derivation, one answer. A note computed from a second reading of the header could
    tell the author his network was denied on a call that in fact had it.
    """
    home = tmp_path / "utils"
    (home / "fetcher").mkdir(parents=True)
    (home / "fetcher" / "main.py").write_text(
        '"""fetcher — one line.\n\nusage: fetcher\nnet: outbound\nfs: none\n"""\n',
        encoding="utf-8")
    (home / "quiet").mkdir(parents=True)
    (home / "quiet" / "main.py").write_text(
        '"""quiet — one line.\n\nusage: quiet\nnet: none\nfs: none\n"""\n', encoding="utf-8")

    assert utils_run.net_for(home, "fetcher") is True
    assert utils_run.net_for(home, "quiet") is False
