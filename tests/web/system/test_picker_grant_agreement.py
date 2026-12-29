"""The picker and the grant must not disagree about what a credential store is: the picker hides a
store and what is UNDER it, while the grant also refuses a directory that CONTAINS one — which is
every home directory — so the picker offered a folder the grant would always refuse, and the
refusal then said the path "is an instance credential store" and advised granting `config.yaml`,
which is no advice for a home; measured as six "start conversation" clicks in 32 seconds on
2026-12-26, each refused identically."""

from __future__ import annotations

import pytest

from rsched.permissions import fsroots


@pytest.fixture
def listing(api_client):
    """(a function from a path to the route's answer, the tmp dir)."""
    client, tmp = api_client
    return lambda path=None: client.get("/api/fs/list",
                                        params={"path": str(path)} if path else {}), tmp


def test_a_directory_containing_a_store_is_browsable_and_marked(listing, monkeypatch, tmp_path):
    """Hiding it is not the answer — a home directory is the common case and the operator has to
    reach what is inside it. It is listed, and it SAYS the grant would refuse it."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / "notes").mkdir()
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(home / ".ssh"),))
    ask, _ = listing
    body = ask(home).json()
    assert body["contains_store"] == str(home / ".ssh")
    assert "notes" in [e["name"] for e in body["entries"]]


def test_a_directory_holding_no_store_is_not_marked(listing, monkeypatch, tmp_path):
    """The ordinary folder must stay plainly selectable, or the marking means nothing."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / "notes").mkdir()
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(home / ".ssh"),))
    ask, _ = listing
    assert "contains_store" not in ask(home / "notes").json()


def test_each_listed_subdirectory_carries_the_mark_too(listing, monkeypatch, tmp_path):
    """The row is where the operator decides to descend; the mark belongs there as well as on
    the folder shown."""
    root = tmp_path / "r"
    (root / "home" / ".ssh").mkdir(parents=True)
    (root / "work").mkdir()
    monkeypatch.setattr(fsroots, "never_grantable_stores",
                        lambda: (str(root / "home" / ".ssh"),))
    ask, _ = listing
    marks = {e["name"]: e.get("contains_store") for e in ask(root).json()["entries"]}
    assert marks == {"home": str(root / "home" / ".ssh"), "work": None}


def test_the_containing_case_is_refused_in_words_that_fit_it(tmp_path, monkeypatch):
    """The one wording calls the path a credential store and advises `config.yaml`. Neither is
    true of a home directory, and the operator is left with no action he can take."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(home / ".ssh"),))
    fsroots._GUARDED.clear()
    said = fsroots.reason_for(str(home))
    assert f"contains the credential store {home / '.ssh'}" in said
    assert "is an instance credential store" not in said
    assert "config.yaml" not in said
    assert "Grant a directory that holds no credential store instead" in said


def test_a_path_that_is_a_store_keeps_the_wording_that_fits_it(tmp_path, monkeypatch):
    """The older case is not broken by the new one: for a store itself, and for anything inside
    one, the sentence that names the stores and what to grant instead still stands."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(home / ".ssh"),))
    fsroots._GUARDED.clear()
    for path in (home / ".ssh", home / ".ssh" / "id_ed25519"):
        assert fsroots.reason_for(str(path)) == fsroots.GUARDED_ROOT_REASON


def test_the_grant_edge_refuses_a_containing_root_in_its_own_words(tmp_path, monkeypatch):
    """The wording has to reach the operator where he meets it: the edge that makes a grant."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(home / ".ssh"),))
    fsroots._GUARDED.clear()
    with pytest.raises(fsroots.RootGrantError) as refused:
        fsroots.normalize_roots("fs_read_roots", [str(home)])
    assert "contains the credential store" in str(refused.value)
    assert "config.yaml" not in str(refused.value)
