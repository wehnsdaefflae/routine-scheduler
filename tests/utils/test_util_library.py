"""The util library on disk: the listing an agent chooses from, the names it refuses, the deletions it
remembers, and what a call needs across everything it calls."""

import shutil

import pytest

from rsched.git import libgit
from rsched.utils import calltree, catalog, library


def _util(home, name, *, secrets="(none)", net="none", calls="(none)"):
    library.write_util_file(home, name, (
        "# /// script\n# dependencies = []\n# ///\n"
        f'"""{name} — fixture.\n\nusage: gu {name}\ncalls: {calls}\n'
        f"secrets: {secrets}\ntags: t\nnet: {net}\nfs: none\n"
        '"""\nprint("ok")\n'))


def test_ensure_library_and_dispatcher(tmp_path):
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    assert (home / "gu").exists() and (home / ".git").is_dir()
    assert catalog.list_utils(home) == []
    assert "no global utils yet" in catalog.catalog_text(home)


def test_catalog_text_includes_usage_and_call_shape(tmp_path):
    d = tmp_path / "utils" / "demo"
    d.mkdir(parents=True)
    (d / "main.py").write_text('"""demo — does a demo thing.\n\n'
                               'usage: gu demo TARGET [--json]\n\nsecrets: (none)\n"""\n')
    text = catalog.catalog_text(tmp_path)
    assert "demo — does a demo thing." in text
    assert "usage: gu demo TARGET [--json]" in text
    assert '"args": ["<arg>", "--flag"]' in text          # the call shape


def test_catalog_counts_the_forms_it_elides_and_search_shows_them(tmp_path):
    """The whole-library listing stays a listing — first form plus a count of the rest — and
    both the search hits and a single-util entry carry the block, indented under their entry
    so a multi-verb table cannot run into the next util."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "verbs", (
        '"""verbs — a verb-dispatched util.\n\n'
        "usage: gu verbs <verb> [verb args] [--json]\n"
        "  gu verbs read FILE [--pages SPEC] [--json]\n"
        "  gu verbs write FILE --text S [--json]\n"
        'calls: (none)\nsecrets: (none)\ntags: demo\nnet: none\nfs: none\n"""\n'))
    whole = catalog.catalog_text(tmp_path)
    assert "usage: gu verbs <verb> [verb args] [--json]" in whole
    assert 'more form(s): list args=["verbs"]' in whole
    assert "gu verbs read FILE" not in whole
    listing = catalog.search_listing(tmp_path, "verbs")
    assert "    usage: gu verbs <verb> [verb args] [--json]" in listing
    assert "      gu verbs read FILE [--pages SPEC] [--json]" in listing


def test_was_deleted_reads_git_history(tmp_path):
    """The never-recreate rule's probe: a deletion anywhere in the library's history
    counts; a slug that never existed (or a fresh recreate) reads as expected."""
    library.ensure_library(tmp_path)
    _util(tmp_path, "doomed")
    libgit.commit(tmp_path, "create doomed", routines_home=None)
    assert library.was_deleted(tmp_path, "doomed") is False
    assert library.was_deleted(tmp_path, "never-existed") is False
    shutil.rmtree(library.util_dir(tmp_path, "doomed"))
    libgit.commit(tmp_path, "delete util doomed via web", routines_home=None)
    assert library.was_deleted(tmp_path, "doomed") is True
    # recreating does not erase the history — the guard still consults the user
    _util(tmp_path, "doomed")
    libgit.commit(tmp_path, "recreate doomed", routines_home=None)
    assert library.was_deleted(tmp_path, "doomed") is True


def test_write_and_remove_reject_non_slug_names(tmp_path):
    """Backstop under validate_action's slug gate: a traversal-shaped name must never
    resolve to a path outside utils/."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    with pytest.raises(ValueError, match="invalid util name"):
        library.write_util_file(home, "../../evil", "# x")
    with pytest.raises(ValueError, match="invalid util name"):
        library.remove_util_file(home, "../adder")


def test_util_needs_transitive_closure(tmp_path):
    """Secrets and network resolve across the docstring `calls:` graph: the whole call
    tree runs inside ONE jail and ONE env, so a caller inherits its callees' needs."""
    library.ensure_library(tmp_path)
    _util(tmp_path, "leaf", secrets="LEAF_TOKEN", net="outbound")
    _util(tmp_path, "middle", calls="leaf")
    _util(tmp_path, "top", calls="middle", secrets="TOP_KEY")
    _util(tmp_path, "loner")
    secrets, net, optional, *_ = calltree.util_needs(tmp_path, "top")
    assert secrets == {"TOP_KEY", "LEAF_TOKEN"} and net is True and optional == set()
    secrets, net, optional, *_ = calltree.util_needs(tmp_path, "loner")
    assert secrets == set() and net is False
    # the reserved-util gate reads the TREE: a `calls:` edge hands over that util's credentials
    assert calltree.util_needs(tmp_path, "top").tree == ("leaf", "middle", "top")
    # cycles terminate; a missing callee contributes nothing — but IS walked, so it shows
    _util(tmp_path, "a", calls="b")
    _util(tmp_path, "b", calls="a, ghost")
    assert calltree.util_needs(tmp_path, "a") == (set(), False, set(), False, (),
                                                   ("a", "b", "ghost"))
    # `?`-marked names resolve as OPTIONAL across the tree — unless ANY declarer
    # requires them
    _util(tmp_path, "opt-leaf", secrets="SHARED?, ONLY_OPT?")
    _util(tmp_path, "opt-top", calls="opt-leaf", secrets="SHARED")
    secrets, _net, optional, *_ = calltree.util_needs(tmp_path, "opt-top")
    assert secrets == {"SHARED", "ONLY_OPT"} and optional == {"ONLY_OPT"}


def test_root_optional_marker_wins_over_a_callee_required_one(tmp_path):
    """A callee's `required` means "required WHEN I RUN", and only the util being called knows
    whether that path is taken, so a `?` on the ROOT's own line wins. Between callees one required
    declaration wins."""
    library.ensure_library(tmp_path)
    _util(tmp_path, "scorer", secrets="SCORE_KEY")          # rightly required
    _util(tmp_path, "filler", calls="scorer", secrets="OWN_KEY, SCORE_KEY?")
    secrets, _net, optional, *_ = calltree.util_needs(tmp_path, "filler")
    assert secrets == {"OWN_KEY", "SCORE_KEY"}
    assert optional == {"SCORE_KEY"}, "the root's ? decides — no exposure prompt for a plain call"
    # calling the scorer directly still requires its key
    assert calltree.util_needs(tmp_path, "scorer").optional == set()
    # and a MIDDLE util's ? does not soften what its own callee requires
    _util(tmp_path, "middle-opt", calls="scorer", secrets="SCORE_KEY?")
    _util(tmp_path, "outer", calls="middle-opt")
    assert calltree.util_needs(tmp_path, "outer").optional == set()


@pytest.mark.parametrize(("declared", "listed"), [
    ("FOO_TOKEN, FOO_USER", ["FOO_TOKEN", "FOO_USER"]), ("(none)", [])])
def test_the_catalog_lists_the_secrets_a_util_declares(tmp_path, declared, listed):
    """The console tells a person which variables to set from this."""
    _util(tmp_path, "foo", secrets=declared)
    assert catalog.list_utils(tmp_path)[0]["secrets"] == listed
