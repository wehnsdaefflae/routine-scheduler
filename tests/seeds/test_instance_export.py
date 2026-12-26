"""The library export (`util-seed/utils/instance-export`, live as `rsched export`) never puts a
credential the instance holds into the mirror library-sync pushes, wherever a routine keeps it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
import yaml

from rsched.connections import store as oauth_store
from rsched.redaction import marker
from rsched.scheduling import triggers
from rsched.secrets import store as secrets
from seed_utils import load_seed_util

CONFIG = ('token: "console-token-abcdef"\nroutine_token: "routine-token-abcdef"\n'
          "endpoints:\n  nano:\n    kind: openai\n    api_key: nano-key-abcdef\n"
          "    key_var: NANO_GPT_API_KEY\n")
PEM = ("-----BEGIN OPENSSH PRIVATE KEY-----\n"
       "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAAB\n"
       "-----END OPENSSH PRIVATE KEY-----\n")


@pytest.fixture(scope="module")
def export():
    return load_seed_util("instance-export")


@pytest.fixture
def instance(tmp_path, monkeypatch):
    """A config dir whose Secrets store is written by the scheduler's own writer, a routines
    home and an empty library tree."""
    conf = tmp_path / "config"
    (conf / secrets.SCOPED_DIR).mkdir(parents=True)
    (conf / "config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(secrets, "secrets_path", lambda: conf / secrets.SECRETS_FILE)
    home, dest = tmp_path / "routines", tmp_path / "library"
    home.mkdir()
    dest.mkdir()
    return conf, home, dest


def test_it_reads_the_stores_where_and_how_the_scheduler_keeps_them(export, instance):
    conf, _, _ = instance
    assert export.SECRETS_FILE == secrets.SECRETS_FILE
    assert export.SCOPED_DIR == secrets.SCOPED_DIR
    assert export.CONNECTIONS_FILE == oauth_store.CONNECTIONS_FILE
    assert export.MIN_SECRET_CHARS == marker.REDACT_MIN_CHARS
    secrets.set_secret("AGENT_KEY", PEM)              # the multi-line (JSON-quoted) form
    secrets.set_secret("PLAIN_TOKEN", "plain-token-123")
    secrets.set_routine_secret("demo", "OWN_PASS", "own-pass-123")
    with (conf / secrets.SECRETS_FILE).open("a", encoding="utf-8") as fh:
        fh.write('# a comment\nLEGACY="quoted-legacy"\n')
    for path in (secrets.secrets_path(), secrets.scoped_path("demo")):
        assert export.read_store(path) == secrets._read(path)


def test_a_webhook_trigger_the_scheduler_made_never_reaches_the_mirror(export, instance):
    conf, home, dest = instance
    trigger = triggers.new_webhook_trigger()
    routine = home / "hooked"
    (routine / "scripts").mkdir(parents=True)
    (routine / "routine.yaml").write_text(yaml.safe_dump({"name": "Hooked",
                                                          "triggers": [trigger]}))
    (routine / "scripts" / "post.py").write_text(f"HOOK = '{triggers.hook_path('hooked', trigger)}'\n")
    result = export.run(str(dest), str(home), str(conf / "config.yaml"))["routines"]
    mirrored = yaml.safe_load((dest / "routines" / "hooked" / "routine.yaml").read_text())
    assert mirrored["triggers"][0]["token"] == "REDACTED"
    assert mirrored["triggers"][0]["id"] == trigger["id"]
    assert result["redacted"] == [{"path": "hooked/routine.yaml", "values": 1}]
    assert result["withheld"] == [{"path": "hooked/scripts/post.py", "was_mirrored": False,
                                   "carries": ["routine hooked's webhook token"]}]
    assert not (dest / "routines" / "hooked" / "scripts" / "post.py").exists()


def test_a_copy_of_the_config_in_a_routines_state_is_withheld_and_pruned(export, instance):
    """The copy an earlier export pushed is pruned from the tree, named with what
    it carries and flagged as already mirrored — and no credential byte is left anywhere."""
    conf, home, dest = instance
    secrets.set_secret("NANO_GPT_API_KEY", "nano-key-abcdef")
    secrets.set_secret("GMAIL_ADDRESS", "operator@example.org")  # a setting, not a credential
    state = home / "config-optimizer" / "state"
    state.mkdir(parents=True)
    (state / "config.yaml.proposed").write_text(CONFIG)
    (state / "notes.md").write_text("mail goes to operator@example.org\n")
    leaked = dest / "routines" / "config-optimizer" / "state" / "config.yaml.proposed"
    leaked.parent.mkdir(parents=True)
    leaked.write_text(CONFIG)
    result = export.run(str(dest), str(home), str(conf / "config.yaml"))
    assert result["routines"]["withheld"] == [{
        "path": "config-optimizer/state/config.yaml.proposed", "was_mirrored": True,
        "carries": ["config endpoints.nano.api_key", "config routine_token", "config token",
                    "secret NANO_GPT_API_KEY"]}]
    assert not leaked.exists()
    assert result["routines"]["removed"] == 1
    assert (dest / "routines" / "config-optimizer" / "state" / "notes.md").is_file()
    assert result["config"] == {"exported": True, "redacted_values": 3}
    mirror = b"".join(p.read_bytes() for p in dest.rglob("*") if p.is_file())
    for value in ("console-token-abcdef", "routine-token-abcdef", "nano-key-abcdef"):
        assert value.encode() not in mirror, value


@pytest.mark.parametrize(("name", "is_credential"), [
    *[(n, True) for n in ("NANO_GPT_API_KEY", "OPENROUTER_UTIL_KEY", "GPU_BOX_AGENT_KEY",
                          "CLAUDE_CODE_OAUTH_TOKEN", "GOOGLE_OAUTH_CLIENT_SECRET",
                          "GMAIL_APP_PASSWORD", "NNTP_PASS", "TELEGRAM_API_HASH", "DEEPL_API",
                          "GOOGLE_APPLICATION_CREDENTIALS", "pass", "key", "app_password",
                          "bot_token")],
    *[(n, False) for n in ("GMAIL_ADDRESS", "NNTP_USER", "NNTP_PORT", "ZULIP_SITE", "NTFY_URL",
                           "TELEGRAM_API_ID", "WITHINGS_CLIENT_ID", "GRANTS_AUTH_SOURCE",
                           "host", "user", "address", "channel_id")],
])
def test_a_store_value_is_a_credential_when_its_name_says_so(export, name, is_credential):
    """The store keeps plain settings beside credentials; those settings sit in hundreds of
    routine files (an address in every letter a routine drafts) — matching every store value
    would withhold a routine's whole working record. The names are the kind a real store holds."""
    assert bool(export.CREDENTIAL_NAME_RE.search(name)) is is_credential


def test_a_key_files_path_is_not_the_key(export, instance):
    conf, home, dest = instance
    secrets.set_secret("SFTP_SOURCES", '{"box": {"user": "u1", "key": "/home/op/.ssh/box_key"}}')
    (home / "demo").mkdir()
    (home / "demo" / "notes.md").write_text("keyed with /home/op/.ssh/box_key\n")
    export.run(str(dest), str(home), str(conf / "config.yaml"))
    assert (dest / "routines" / "demo" / "notes.md").is_file()


@pytest.fixture
def call(export, instance, monkeypatch, capsys):
    """`gu instance-export` over `instance`, in-process: (exit code, stdout, stderr)."""
    conf, home, dest = instance

    def _call(*flags: str):
        monkeypatch.setattr(sys, "argv", ["main.py", str(dest), "--routines-home", str(home),
                                          "--config", str(conf / "config.yaml"), *flags])
        return export.main(), *capsys.readouterr()
    return _call


def _tree(home, slug, files):
    for rel, content in files.items():
        path = home / slug / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _files(root):
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


# ---- what is mirrored -----------------------------------------------------------------------------


def test_a_routine_is_mirrored_without_its_run_state_and_pruned_with_its_source(call, instance):
    _, home, dest = instance
    keep = ["routine.yaml", "main.md", "LEDGER.md", "stages/one.md", "state/phase.json"]
    _tree(home, "demo", dict.fromkeys([*keep, "status.json", "runs/r1/transcript.jsonl",
                                       "inbox/m.json", "questions/pending/q.json", "mnt/x"],
                                      "content\n"))
    _tree(home, ".control", {"restart.request": "{}"})
    (home / "demo" / "link.md").symlink_to(home / "demo" / "main.md")
    code, out, _ = call("--json")
    first = json.loads(out)["routines"]
    assert code == 0
    assert _files(dest / "routines") == {f"demo/{rel}" for rel in keep}
    assert first["exported"] == [{"slug": "demo", "copied": 5, "unchanged": 0}]
    assert (first["slugs"], first["skipped"], first["errors"]) == (["demo"], [".control"], [])
    (home / "demo" / "stages" / "one.md").unlink()
    assert call()[1] == "exported 1 routines (1 stale files pruned); config sanitized\n"
    assert not (dest / "routines" / "demo" / "stages").exists()
    assert json.loads(call("--json")[1])["routines"]["exported"] == [
        {"slug": "demo", "copied": 0, "unchanged": 4}]


def test_a_routine_that_is_a_repo_is_seen_through_its_own_gitignore(call, instance):
    _, home, dest = instance
    _tree(home, "gitty", {"routine.yaml": "slug: gitty\n", ".gitignore": ".secrets/\n",
                          ".secrets/key.pem": "PRIVATE\n", "runs/r1/x": "x"})
    subprocess.run(["git", "init", "-q", str(home / "gitty")], check=True)
    subprocess.run(["git", "-C", str(home / "gitty"), "add", "routine.yaml"], check=True)
    assert call()[0] == 0
    assert _files(dest / "routines") == {"gitty/routine.yaml", "gitty/.gitignore"}


def test_an_oversize_file_is_named_and_an_earlier_copy_pruned(call, export, instance,
                                                             monkeypatch):
    _, home, dest = instance
    monkeypatch.setattr(export, "MAX_FILE_BYTES", 10)
    _tree(home, "demo", {"state/big.jsonl": "x" * 10, "state/ok.json": "x" * 9})
    _tree(dest / "routines", "demo", {"state/big.jsonl": "old"})
    assert json.loads(call("--json")[1])["routines"]["oversize"] == [
        {"path": "demo/state/big.jsonl", "bytes": 10}]
    assert _files(dest / "routines") == {"demo/state/ok.json"}
    assert "; 1 oversize file(s) NOT mirrored: demo/state/big.jsonl" in call()[1]


def test_the_config_is_mirrored_with_only_its_credentials_blanked(call, instance):
    conf, _, dest = instance
    (conf / "config.yaml").write_text(
        CONFIG + '  local:\n    api_key: ""\nmodels:\n  big:\n    context_tokens: 200000\n'
        "library:\n  remote: https://bot:url-pass-123@example.org/r.git\n", encoding="utf-8")
    assert json.loads(call("--json")[1])["config"] == {"exported": True, "redacted_values": 4}
    assert yaml.safe_load((dest / "config" / "config.yaml").read_text()) == {
        "token": "REDACTED", "routine_token": "REDACTED",
        "endpoints": {"nano": {"kind": "openai", "api_key": "REDACTED",
                               "key_var": "NANO_GPT_API_KEY"}, "local": {"api_key": ""}},
        "models": {"big": {"context_tokens": 200000}},
        "library": {"remote": "https://bot:REDACTED@example.org/r.git"}}


# ---- what is withheld -----------------------------------------------------------------------------


def test_every_store_is_matched_and_only_the_names_are_told(call, instance):
    conf, home, dest = instance
    secrets.set_secret("AGENT_KEY", PEM)
    secrets.set_secret("FTP_SOURCES", '{"box": {"host": "ftp.example.org", "pass": "ftp-pass-1"}}')
    secrets.set_secret("SHORT_PASS", "hunter2")
    secrets.set_routine_secret("demo", "OWN_TOKEN", "scoped-tok-1")
    (conf / oauth_store.CONNECTIONS_FILE).write_text(
        json.dumps({"google:me": {"refresh_token": "refresh-xyz", "label": "personal"}}))
    _tree(home, "demo", {
        "keys.jsonl": json.dumps({"key": PEM}), "ftp.json": '{"pass": "ftp-pass-1"}',
        "scoped.txt": "scoped-tok-1", "LEDGER.md": "with refresh-xyz",
        "routine.yaml": "name: [unclosed",
        "plain.md": "hunter2 at ftp.example.org, personal, named AGENT_KEY"})
    out = call("--json")[1]
    assert {w["path"]: w["carries"] for w in json.loads(out)["routines"]["withheld"]} == {
        "demo/keys.jsonl": ["secret AGENT_KEY"], "demo/ftp.json": ["secret FTP_SOURCES.box.pass"],
        "demo/scoped.txt": ["routine demo's secret OWN_TOKEN"],
        "demo/LEDGER.md": ["connection google:me.refresh_token"],
        "demo/routine.yaml": ["an unparseable routine.yaml, whose credentials cannot be redacted"]}
    assert _files(dest / "routines") == {"demo/plain.md"}
    for value in ("ftp-pass-1", "scoped-tok-1", "refresh-xyz", PEM.splitlines()[1]):
        assert value not in out + call()[1]


def test_a_credential_that_already_left_is_told_to_be_rotated(call, instance):
    _, home, dest = instance
    _tree(home, "demo", {"notes.md": "console-token-abcdef"})
    _tree(dest / "routines", "demo", {"notes.md": "console-token-abcdef"})
    assert call()[1] == (
        "exported 1 routines (1 stale files pruned); config sanitized; 1 file(s) WITHHELD, each "
        "carrying a live credential: demo/notes.md (config token — ALREADY IN THE REPO: "
        "rotate it)\n")


def test_a_config_whose_key_hides_a_credential_is_not_mirrored(call, instance):
    conf, _, dest = instance
    assert call()[0] == 0
    secrets.set_secret("STORE_KEY", "sk-store-abcdef")
    (conf / "config.yaml").write_text(CONFIG + "notify:\n  channel: sk-store-abcdef\n")
    assert call()[1].endswith("config NOT exported (it still carries a credential after "
                              "redaction: secret STORE_KEY)\n")
    assert not (dest / "config" / "config.yaml").exists()


# ---- what it cannot read --------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "why"), [
    (None, "refuses to mirror anything it cannot check"), ("- a list\n", "not a YAML mapping"),
    ('token: "console-token-abcdef\n', "is not valid YAML")])
def test_a_config_it_cannot_use_refuses_the_export_and_quotes_none_of_it(call, instance, text,
                                                                        why):
    conf, home, dest = instance
    _tree(home, "demo", {"main.md": "recipe\n"})
    (conf / "config.yaml").unlink()
    if text is not None:
        (conf / "config.yaml").write_text(text)
    code, out, err = call()
    assert (code, out) == (1, "") and err.startswith("error: ") and why in err
    assert "console-token" not in err
    assert not any(dest.iterdir())


needs_modes = pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 path anyway")


@needs_modes
def test_an_unreadable_part_of_a_routine_is_skipped_and_named(call, instance):
    """A read fault never prunes the copy the mirror has, unless that copy carries a credential."""
    _, home, dest = instance
    _tree(home, "demo", {"main.md": "recipe\n", "a.md": "new", "b.md": "new", "shut/x": "x"})
    _tree(dest / "routines", "demo", {"a.md": "old", "b.md": "console-token-abcdef"})
    shut = [home / "demo" / name for name in ("a.md", "b.md", "shut")]
    for path in shut:
        path.chmod(0)
    try:
        code, out, _ = call("--json")
    finally:
        for path in shut:
            path.chmod(0o700)
    routines = json.loads(out)["routines"]
    assert (code, len(routines["errors"])) == (0, 3)
    assert _files(dest / "routines") == {"demo/main.md", "demo/a.md"}
    assert routines["withheld"] == [
        {"path": "demo/b.md", "carries": ["config token"], "was_mirrored": True}]


@needs_modes
@pytest.mark.parametrize("denied", [secrets.SECRETS_FILE, secrets.SCOPED_DIR])
def test_a_store_it_cannot_read_refuses_the_whole_export(call, instance, denied):
    conf, home, dest = instance
    secrets.set_secret("ANY_TOKEN", "any-token-123")
    secrets.set_routine_secret("demo", "OWN_TOKEN", "scoped-tok-1")
    _tree(home, "demo", {"main.md": "recipe\n"})
    (conf / denied).chmod(0)
    try:
        code, out, err = call()
    finally:
        (conf / denied).chmod(0o700)
    assert (code, out) == (1, "") and "Permission denied" in err
    assert not any(dest.iterdir()), "nothing may be written when a store cannot be read"
