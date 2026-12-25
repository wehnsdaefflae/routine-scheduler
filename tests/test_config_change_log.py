"""Who authorized a routine's config change, recorded where a bleed check can read it (F1020).
`permission_audit` could say a routine's authority had CHANGED and never who changed it: `bina`
gained browser-sessions, util-authoring and write_util/revise_util with no answered card and no
capability request anywhere, which is almost certainly a legitimate routine-page grant and reads
exactly like drift. A check that fires on every legitimate grant trains its reader to ignore it.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import changelog
from rsched.config.routine import record_grants


def _home(tmp_path: Path, slug: str = "bina") -> tuple[Path, Path]:
    home = tmp_path / "routines"
    rd = home / slug
    rd.mkdir(parents=True)
    (home / ".control").mkdir()
    (rd / "routine.yaml").write_text(f"slug: {slug}\n", encoding="utf-8")
    return home, rd


def test_nothing_recorded_is_a_readable_answer_not_an_error(tmp_path):
    """The answer the bleed check HAD for bina, and it must stay reachable: a change that
    predates this log, or one that bypassed every recorded writer, reads as "nothing recorded
    it" — which is a DIFFERENT answer from drift, and the whole point of the log.
    """
    home, _rd = _home(tmp_path)
    assert changelog.rows(home) == []
    assert changelog.provenance(home, "bina", "permissions") is None


def test_a_recorded_change_names_the_authority_the_door_and_the_before_and_after(tmp_path):
    """What a bleed check needs to say "granted by the operator on the routine page at 14:02"
    instead of "changed": the actor, the door, and the values on both sides.
    """
    home, _rd = _home(tmp_path)
    changelog.record(home, "bina", fields=["permissions"],
                     before={"permissions": []},
                     after={"permissions": ["browser-sessions", "util-authoring"]},
                     via="routine page save", message="permissions set via web")
    row = changelog.provenance(home, "bina", "permissions")
    assert row is not None
    assert row["actor"] == changelog.OPERATOR          # config-mutating routes take HIS token
    assert row["via"] == "routine page save"
    assert row["changes"]["permissions"] == {
        "from": [], "to": ["browser-sessions", "util-authoring"]}
    assert row["ts"] and row["routine"] == "bina"


def test_the_newest_change_to_one_field_is_what_provenance_answers(tmp_path):
    """A routine's authority moves more than once, and the question is always "who did THIS":
    the newest row naming the field wins, and a row about another field is not an answer.
    """
    home, _rd = _home(tmp_path)
    changelog.record(home, "bina", fields=["permissions"], before={"permissions": []},
                     after={"permissions": ["shell"]}, via="first")
    changelog.record(home, "bina", fields=["machines"], before={}, after={},
                     via="unrelated change")
    changelog.record(home, "bina", fields=["permissions"], before={"permissions": ["shell"]},
                     after={"permissions": ["shell", "util-authoring"]}, via="second")
    assert changelog.provenance(home, "bina", "permissions")["via"] == "second"
    assert changelog.provenance(home, "bina", "machines")["via"] == "unrelated change"
    assert changelog.provenance(home, "bina", "rules") is None


def test_one_routines_history_is_not_anothers(tmp_path):
    """One file for the fleet, because "what changed since the baseline" is a fleet question —
    so the per-routine read has to filter, or a bleed check would attribute a neighbour's grant.
    """
    home, _rd = _home(tmp_path)
    changelog.record(home, "bina", fields=["permissions"], before={}, after={}, via="bina's")
    changelog.record(home, "grant-hunter", fields=["grants"], before={}, after={}, via="theirs")
    assert [r["via"] for r in changelog.rows(home, "bina")] == ["bina's"]
    assert [r["via"] for r in changelog.rows(home, "grant-hunter")] == ["theirs"]
    assert len(changelog.rows(home)) == 2             # and the fleet read sees both


def test_a_deny_forever_is_recorded_too_or_the_log_lies_by_omission(tmp_path):
    """`apply_forever`'s deny path writes routine.yaml through `record_grants` and RETURNS
    before the save the allow path reaches, so the record has to sit on BOTH exits. A log with
    it on one exit only would read "nothing recorded it" for half the operator's decisions —
    exactly the ambiguity the log exists to remove.
    """
    from rsched.permissions.grants_apply import apply_forever

    home, rd = _home(tmp_path)
    record_grants(rd, {"util:mail": True})          # an existing row, so `from` is not empty
    apply_forever(None, rd, ["secret:FAU_USER"], "deny_forever")
    row = changelog.provenance(home, "bina", "grants")
    assert row is not None and row["via"] == "grant decision"
    assert row["changes"]["grants"]["from"] == {"util:mail": True}
    assert row["changes"]["grants"]["to"] == {"util:mail": True, "secret:FAU_USER": False}
    assert row["message"] == "secret:FAU_USER=deny"


def test_the_record_can_never_cost_the_operator_his_change(tmp_path):
    """It is a RECORD, not a gate: appended after the write has landed, and a failure to append
    is swallowed. Losing the audit line must never turn into losing the config change — so the
    log is a lower bound on what happened, which is the honest direction for an audit trail.
    """
    # an unwritable home (an OSError), and a value JSON cannot serialize (a TypeError). Both
    # have to be swallowed, which is why the catch is `Exception` and not an errno family: the
    # second shape is what a caller's own data brings, and it reaches here through `changes`.
    assert changelog.record(tmp_path / "no" / "such" / "home", "bina",
                            fields=["permissions"], before={}, after={}) is None
    home, _rd = _home(tmp_path)
    assert changelog.record(home, "bina", fields=["models"], before={},
                            after={"models": {"main": object()}}) is None
    assert changelog.rows(home, "bina") == []       # and nothing half-written was appended


def test_a_torn_line_does_not_lose_the_history_around_it(tmp_path):
    """An append-only file read after a crash can end mid-line. Dropping the whole history on
    one unparseable row would turn a cosmetic truncation into "nothing recorded it".
    """
    home, _rd = _home(tmp_path)
    changelog.record(home, "bina", fields=["permissions"], before={}, after={}, via="kept")
    with changelog.path(home).open("a", encoding="utf-8") as fh:
        fh.write('{"ts": "2026-12-08T00:00:00+00:00", "routine": "bina", "fie')
    assert [r["via"] for r in changelog.rows(home, "bina")] == ["kept"]


def test_an_allow_forever_over_a_secret_is_recorded_with_its_rows(tmp_path):
    """A `secret:` allow-forever moves no native config key, so the record has to be taken AFTER
    `record_grants` lands the row: taken before it the field list computed empty and the row read
    `fields: [], changes: {}`, so provenance() answered "nothing recorded it" for exactly the
    decisions it exists to attribute.
    """
    from rsched.permissions.grants_apply import apply_forever
    home, rd = _home(tmp_path)
    apply_forever(None, rd, ["secret:FAU_USER"], "allow_forever")
    row = changelog.provenance(home, "bina", "grants")
    assert row is not None
    assert row["fields"] == ["grants"]
    assert row["changes"]["grants"] == {"from": None, "to": {"secret:FAU_USER": True}}
    assert row["via"] == "grant apply"
    assert "allow_forever secret:FAU_USER" in row["message"]


def test_a_native_key_and_a_grant_row_are_both_named_in_one_decision(tmp_path):
    """One card can allow a machine and a secret together: the machine moves a native key and
    the secret lands a row, so both names belong in the same record or the reader learns half
    of what the operator did.
    """
    from rsched.permissions.grants_apply import apply_forever
    home, rd = _home(tmp_path)
    apply_forever(None, rd, ["machine:gpu-box", "secret:FAU_USER"], "allow_forever")
    row = changelog.provenance(home, "bina", "grants")
    assert row is not None
    assert row["fields"] == ["grants", "machines"]
    assert row["changes"]["machines"] == {"from": None, "to": ["gpu-box"]}
    assert row["changes"]["grants"]["to"] == {"secret:FAU_USER": True}


def test_a_rules_patch_records_the_set_it_replaced(api_client, make_routine):
    """The "before" is read from the file at the write, so nothing may have put the new rules
    there earlier: the row would then read as a change from the new set to itself.
    """
    c, tmp = api_client
    make_routine(slug="bina")
    rules_home = tmp / "library" / "rules"
    rules_home.mkdir(parents=True, exist_ok=True)
    for slug in ("alpha", "beta"):
        (rules_home / f"{slug}.md").write_text(f"# rule: {slug} — a rule\n\nbody\n",
                                               encoding="utf-8")
    for held in (["alpha"], ["alpha", "beta"]):
        r = c.patch("/api/routines/bina", json={"rules": held})
        assert r.status_code == 200, r.text
    row = changelog.provenance(tmp / "routines", "bina", "rules")
    assert row is not None
    assert row["changes"]["rules"] == {"from": ["alpha"], "to": ["alpha", "beta"]}
