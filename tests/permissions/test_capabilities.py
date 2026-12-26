"""What a routine may use: the capabilities mapping is held to one vocabulary, raised and floored by
the permissions it holds, and is all the policy enforces; a conduct doc alone unlocks nothing.
"""

from __future__ import annotations

from types import SimpleNamespace

from grant_builders import AUTHORING, COMMUNICATION, SIGNAL_DOC, permission_library
from rsched.lint.documents import lint_permission_text, lint_rule_text
from rsched.permissions.capabilities import (
    EMPTY_CAPABILITIES,
    capabilities_for,
    floor_capabilities,
    normalize_capabilities,
)
from rsched.permissions.declarations import (
    normalize_expects,
    read_library_expects,
    read_library_requires,
)
from rsched.permissions.grantpolicy import GrantPolicy, load_policy
from rsched.permissions.grants_apply import _apply_capability


def test_normalize_capabilities_accepts_the_schema():
    c, problems = normalize_capabilities({"actions": ["shell", "write_util"],
                                          "utils": ["discord"], "confirm": "always"})
    assert problems == []
    assert c == {"actions": ["shell", "write_util"], "utils": ["discord"], "confirm": "always"}
    # only the canonical vocabulary is accepted: a level nobody defines has no alias
    for unknown in (True, False, "revisions-only"):
        got, probs = normalize_capabilities({"confirm": unknown})
        assert got == {} and any("confirm" in p for p in probs)
    assert normalize_capabilities({"confirm": "creations"})[0] == {"confirm": "creations"}
    assert normalize_capabilities({"runs": "none"})[0] == {"runs": "none"}
    assert normalize_capabilities({"runs": "all"})[0] == {"runs": "all"}
    assert normalize_capabilities(None) == ({}, [])


def test_normalize_capabilities_reports_and_drops_invalid_parts():
    c, problems = normalize_capabilities({"actions": ["shell", "util", "dance", "detach"],
                                          "utils": ["Not A Slug"],
                                          "confirm": "sometimes", "shell": True,
                                          "runs": "some", "self_modify": True})
    text = " | ".join(problems)
    assert "'dance' is not a capability" in text
    # a kind every routine may use needs no switch — naming one is config that says nothing
    assert "'util' is not a capability — every routine may use it" in text
    # …and detach is structural: no config names it
    assert "'detach' is not a capability" in text
    assert "'Not A Slug' is not a kebab-case util name" in text
    assert "confirm must be always, creations or never" in text
    assert "capabilities.shell: unknown key" in text
    assert "runs must be none or last or all" in text
    assert "capabilities.self_modify: unknown key" in text
    assert c == {"actions": ["shell"], "utils": []}     # invalid entries dropped, valid kept
    assert normalize_capabilities("write_util")[1]      # non-mapping → problem
    bad_list, problems2 = normalize_capabilities({"actions": "util"})
    assert bad_list == {} and any("must be a list" in p for p in problems2)


def test_requires_mode_takes_only_actions_and_utils():
    """A doc may not demand a SETTING — an approval level, run-history depth or the reminder
    stores are the user's choice per routine, so a doc naming one is a lint problem."""
    req, problems = normalize_capabilities({"actions": ["write_util"], "confirm": True},
                                           label="requires", requires=True)
    assert req == {"actions": ["write_util"]}
    assert any("requires.confirm: unknown key" in p for p in problems)
    for setting in ({"runs": "all"}, {"reminders": "local"}):
        got, p2 = normalize_capabilities(setting, label="requires", requires=True)
        assert got == {} and any("a setting the user chooses" in p for p in p2)


def test_requires_read_from_library_only(tmp_path):
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION,
                           "plain": "# permission: plain — no requires\nbody\n"})
    lib = read_library_requires(home)
    assert set(lib) == {"util-authoring", "messaging-discord"}   # requires-less docs omitted
    assert lib["util-authoring"] == {"actions": ["write_util"]}
    assert read_library_requires(tmp_path / "nowhere") == {}   # missing library → none


def test_broken_frontmatter_degrades_to_no_requires(tmp_path):
    home = permission_library(tmp_path, {"broken": "---\nrequires: [not: closed\n---\n# permission: broken — x\n"})
    assert read_library_requires(home) == {}


def test_a_forever_grant_on_a_setting_writes_the_setting_itself(tmp_path):
    """The four-state model needs all four states. Run-history depth and the reminder stores
    are SETTINGS no doc covers, so allow_forever on such a request writes the level granted
    — without activating any permission — and never lowers one already set."""
    perms = tmp_path / "permissions"
    perms.mkdir(parents=True)
    server = SimpleNamespace(permissions_home=perms)
    raw: dict = {"permissions": [], "capabilities": {}}
    _apply_capability(server, raw, "reminders", "global")
    assert raw["permissions"] == []
    assert raw["capabilities"]["reminders"] == "global"   # the LEVEL granted
    _apply_capability(server, raw, "runs", "all")
    assert raw["capabilities"]["runs"] == "all"
    _apply_capability(server, raw, "runs", "last")
    assert raw["capabilities"]["runs"] == "all"           # a grant never lowers a setting


def test_capabilities_for_raises_the_base_to_cover_active_docs(tmp_path):
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    lib = read_library_requires(home)
    caps = capabilities_for(["util-authoring", "messaging-discord"], lib)
    assert caps == {"actions": ["write_util"], "utils": ["discord"], "runs": "none",
                    "confirm": "always", "rule_confirm": "always", "jobs": "off",
                    "remind_confirm": "always", "config_confirm": "always",
                    "reminders": "none"}

    # the settings pass through untouched: the raise only ever adds means
    base = {"actions": ["shell"], "utils": [], "confirm": "never", "runs": "all"}
    caps2 = capabilities_for(["util-authoring"], lib, base)
    assert caps2["runs"] == "all" and caps2["confirm"] == "never"
    assert caps2["actions"] == ["shell", "write_util"]
    assert capabilities_for([], lib) == EMPTY_CAPABILITIES


def test_floor_capabilities_binds_gated_capabilities_to_held_permissions(tmp_path):
    """A gated action / reserved util survives only as the MEANS of a HELD permission;
    the settings (approval dials, run depth, reminder stores) remain user policy under it.
    raise+floor together == exactly the union of the held docs' requires (plus settings)."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    lib = read_library_requires(home)
    orphan = {"actions": ["write_util"], "utils": ["discord"], "confirm": "never", "runs": "all"}
    # nothing held → every gated capability is floored away; the settings are preserved
    assert floor_capabilities([], lib, orphan) == {
        "actions": [], "utils": [], "confirm": "never", "rule_confirm": "always",
        "remind_confirm": "always", "runs": "all", "config_confirm": "always",
        "reminders": "none", "jobs": "off"}
    # util-authoring held → write_util survives; discord is still floored
    assert floor_capabilities(["util-authoring"], lib, orphan) == {
        "actions": ["write_util"], "utils": [], "confirm": "never", "runs": "all",
        "rule_confirm": "always", "remind_confirm": "always",
        "config_confirm": "always", "reminders": "none", "jobs": "off"}
    # raise THEN floor == exactly the held docs' requires + settings, no contradiction
    active = ["util-authoring", "messaging-discord"]
    assert floor_capabilities(active, lib, capabilities_for(active, lib)) == {
        "actions": ["write_util"], "utils": ["discord"], "confirm": "always", "runs": "none",
        "rule_confirm": "always", "remind_confirm": "always",
        "config_confirm": "always", "reminders": "none", "jobs": "off"}


def test_floor_keeps_gated_kind_via_default_source_when_doc_predates_it(tmp_path):
    """A gated kind whose permission doc's `requires:` does not name it persists when the user
    opts in AND holds its canonical source permission, else every save would strip it and the
    toggle would revert."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING,
                           "rule-authoring": AUTHORING.replace(
                               "actions: [write_util]", "actions: []")})
    lib = read_library_requires(home)
    opt_in = {"actions": ["write_util", "write_rule"]}
    # rule-authoring held + explicit opt-in → write_rule survives via the canonical source
    assert floor_capabilities(["util-authoring", "rule-authoring"], lib, opt_in)["actions"] == \
        ["write_util", "write_rule"]
    # not held → floored away entirely
    assert floor_capabilities([], lib, opt_in)["actions"] == []
    # RAISE adds only what a held doc requires: merely holding util-authoring does NOT auto-add anything else
    assert capabilities_for(["util-authoring"], lib)["actions"] == ["write_util"]


def test_util_authoring_does_not_carry_deletion(tmp_path):
    """remove_util's canonical source is util-removal, so holding util-authoring alone does not
    float an explicit remove_util past the floor: a routine that may write a util may not delete
    one."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING})
    lib = read_library_requires(home)
    opt_in = {"actions": ["write_util", "remove_util"]}
    assert floor_capabilities(["util-authoring"], lib, opt_in)["actions"] == ["write_util"]


def test_a_verb_scoped_grant_survives_the_floor(tmp_path):
    """A narrower grant survives a doc that reserves the whole util, and like any other entry is
    floored away once no held permission covers it."""
    home = permission_library(tmp_path, {"messaging-signal": SIGNAL_DOC})
    lib = read_library_requires(home)
    floored = floor_capabilities(["messaging-signal"], lib,
                                 {**EMPTY_CAPABILITIES, "utils": ["signal:read"]})
    assert floored["utils"] == ["signal:read"]
    # unheld doc → the scoped entry is floored away like any other
    assert floor_capabilities([], lib, {**EMPTY_CAPABILITIES,
                                        "utils": ["signal:read"]})["utils"] == []


def test_policy_enforces_capabilities_not_docs(tmp_path):
    """Holding a conduct doc unlocks NOTHING by itself — enforcement reads the routine's
    capabilities mapping alone, so a doc-without-capability misconfiguration fails closed."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    docs_only = load_policy(home, ["util-authoring", "messaging-discord"], {})
    assert not docs_only.allows_kind("write_util")
    assert "discord" not in docs_only.utils
    assert docs_only.active == ("util-authoring", "messaging-discord")   # prose still rides along

    caps_only = load_policy(home, [], {"actions": ["write_util"], "utils": ["discord"],
                                       "confirm": "creations", "runs": "all"})
    assert caps_only.allows_kind("write_util") and caps_only.allows_kind("util")
    assert "discord" in caps_only.utils
    assert caps_only.confirm == "creations" and caps_only.run_history == "all"
    assert caps_only.deny({"kind": "util", "name": "discord"}) is None
    # the library-wide index survives for denial wording regardless of what is enabled
    assert caps_only.gated_utils == {"discord": ("messaging-discord",)}
    assert caps_only.kind_sources == {"write_util": ("util-authoring",)}


def test_run_history_floors_at_last_for_every_routine(tmp_path):
    """Reading its own last run is always on: no saved mapping takes a routine's policy below
    `last`, and only `all` is permission-governed. The loop drops a CHILD to `none`, whose brief
    is its context."""
    home = permission_library(tmp_path, {})
    assert load_policy(home, [], {}).run_history == "last"                    # no caps
    assert load_policy(home, [], {"runs": "none"}).run_history == "last"      # explicit none
    assert load_policy(home, [], {"runs": "last"}).run_history == "last"
    assert load_policy(home, [], {"runs": "all"}).run_history == "all"        # opt-in kept


def test_policy_ignores_ungated_kinds_in_capabilities(tmp_path):
    home = permission_library(tmp_path, {})
    policy = load_policy(home, [], {"actions": ["util", "read_file", "memory_read", "shell"]})
    assert policy.actions == frozenset({"shell"})          # base kinds are never gated
    assert policy.allows_kind("util") and policy.allows_kind("read_file")


def test_needs_confirm_semantics():
    always = GrantPolicy(actions=frozenset(["write_util"]), confirm="always")
    creations = GrantPolicy(actions=frozenset(["write_util"]), confirm="creations")
    never = GrantPolicy(actions=frozenset(["write_util"]), confirm="never")
    assert always.needs_confirm(creating=True) and always.needs_confirm(creating=False)
    assert creations.needs_confirm(creating=True) and not creations.needs_confirm(creating=False)
    assert not never.needs_confirm(creating=True) and not never.needs_confirm(creating=False)


def test_normalize_expects_validates_class_and_name():
    """`expects:` is entity CLASS → names, with '*' for 'at least one'. A bad row is dropped
    and reported, never raised — a soft edge must not be able to break a run."""
    out, problems = normalize_expects({"machine": ["*"], "secret": ["STATUS_HOST_TOKEN"],
                                       "fs-write": "/srv/site"})
    assert out == {"machine": ["*"], "secret": ["STATUS_HOST_TOKEN"],
                   "fs-write": ["/srv/site"]}
    assert problems == []
    out, problems = normalize_expects({"nonsense": ["x"]})
    assert out == {} and any("unknown entity class" in p for p in problems)
    out, problems = normalize_expects({"secret": ["not a secret name"]})
    assert out == {} and any("not a valid secret entity name" in p for p in problems)
    assert normalize_expects(None) == ({}, [])
    assert normalize_expects(["not", "a", "mapping"])[1]


def test_read_library_expects_reads_permissions_and_rules(tmp_path):
    """One reader for both halves: a permission may require AND expect, a rule may only
    expect. Docs declaring neither are simply absent from the map."""
    (tmp_path / "permissions").mkdir()
    (tmp_path / "rules").mkdir()
    (tmp_path / "permissions" / "remote-machines.md").write_text(
        "---\ntags: [a]\nrequires:\n  utils: [remote]\nexpects:\n  machine: ['*']\n---\n"
        "# permission: remote-machines — x\n", encoding="utf-8")
    (tmp_path / "permissions" / "plain.md").write_text(
        "---\ntags: [a]\nrequires: {}\n---\n# permission: plain — x\n", encoding="utf-8")
    (tmp_path / "rules" / "status-page.md").write_text(
        "---\ntags: [a, b, c]\nexpects:\n  fs-write: ['*']\n---\n# rule: status page — x\n",
        encoding="utf-8")

    assert read_library_expects(tmp_path / "permissions") == {"remote-machines": {"machine": ["*"]}}
    assert read_library_expects(tmp_path / "rules") == {"status-page": {"fs-write": ["*"]}}
    assert read_library_expects(tmp_path / "nope") == {}


def test_lint_flags_bad_requires():
    """A library doc cannot ship asking for a means nobody defines, for a setting that is the
    user's, or with the key under its old name: the lint names what to write instead."""
    bad = ("---\ntags: [a, b, c]\nrequires:\n  actions: [dance]\n  runs: all\n---\n"
           "# permission: x — y\n\nlong enough body\nmore\n")
    problems = lint_permission_text(bad, filename="x.md")
    text = " | ".join(problems)
    assert "not a capability" in text and "requires.runs: unknown key" in text
    good = ("---\ntags: [a, b, c]\n"
            "effect:\n  with: write a util every routine can then call\n"
            "  without: uses only the utils that already exist\n"
            "  when: it keeps needing a tool nobody has written yet\n"
            "requires:\n  actions: [write_util]\n---\n"
            "# permission: x — y\n\nlong enough body\nmore\n")
    assert lint_permission_text(good, filename="x.md") == []
    # a permission without requires is an error, the old `grants:` key is told its new name,
    # and a rule WITH either key is an error
    no_req = "---\ntags: [a, b, c]\n---\n# permission: x — y\n\nbody\nmore\nlines\n"
    assert any("requires" in p for p in lint_permission_text(no_req, filename="x.md"))
    renamed = ("---\ntags: [a, b, c]\ngrants:\n  actions: [write_util]\n---\n"
              "# permission: x — y\n\nbody\nmore\nlines\n")
    assert any("renamed" in p for p in lint_permission_text(renamed, filename="x.md"))
    rule_with_req = ("---\ntags: [a, b, c]\nrequires:\n  utils: [discord]\n---\n"
                     "# rule: x — y\n\nbody\nmore\nlines\n")
    assert any("must not carry" in p
               for p in lint_rule_text(rule_with_req, filename="x.md"))
