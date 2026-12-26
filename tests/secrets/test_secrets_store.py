"""The central store's file: one line per secret whatever its value holds, private to its owner,
and safe under two writers at once."""

import json

import pytest

from rsched.secrets import store as secrets

PEM = ("-----BEGIN OPENSSH PRIVATE KEY-----\n"
       "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAAB\n"
       "AAAAMwAAAAtzc2gtZWQyNTUx\n"
       "-----END OPENSSH PRIVATE KEY-----\n")


def _patch_store(monkeypatch, tmp_path):
    monkeypatch.setattr(secrets, "secrets_path", lambda: tmp_path / "secrets.env")


def test_a_value_on_one_line_is_written_as_it_is(monkeypatch, tmp_path):
    _patch_store(monkeypatch, tmp_path)
    secrets.set_secret("API_KEY", "sk-plain-123")
    secrets.set_secret("OTHER", "v2")
    raw = (tmp_path / "secrets.env").read_text(encoding="utf-8")
    assert "API_KEY=sk-plain-123\n" in raw
    assert secrets.load_secrets() == {"API_KEY": "sk-plain-123", "OTHER": "v2"}


def test_multiline_pem_round_trips(monkeypatch, tmp_path):
    """A pasted SSH private key stays one line of the file, so no fragment of it reads as a key
    of its own."""
    _patch_store(monkeypatch, tmp_path)
    secrets.set_secret("GPU_BOX_SSH_KEYS", PEM)
    secrets.set_secret("PLAIN", "x")
    raw = (tmp_path / "secrets.env").read_text(encoding="utf-8")
    assert len(raw.splitlines()) == 2               # one line per secret, quoted PEM
    got = secrets.load_secrets()
    assert got["GPU_BOX_SSH_KEYS"] == PEM
    assert got["PLAIN"] == "x"
    assert set(got) == {"GPU_BOX_SSH_KEYS", "PLAIN"}
    # a later unrelated write keeps the PEM intact
    secrets.set_secret("PLAIN", "y")
    assert secrets.load_secrets()["GPU_BOX_SSH_KEYS"] == PEM


def test_a_file_a_person_wrote_reads_with_its_quotes_and_comments(monkeypatch, tmp_path):
    _patch_store(monkeypatch, tmp_path)
    (tmp_path / "secrets.env").write_text(
        'A="quoted"\nB=\'single\'\n# comment\nC=plain\n', encoding="utf-8")
    assert secrets.load_secrets() == {"A": "quoted", "B": "single", "C": "plain"}


def test_concurrent_edits_of_one_store_all_land(monkeypatch, tmp_path):
    """Every setter is a read-modify-write of the whole file and the settings handlers run on
    worker threads: without the store's lock the last write keeps only its own entry."""
    from run_builders import hammer

    _patch_store(monkeypatch, tmp_path)

    def add_entry(tag: int) -> None:
        secrets.update_secret("FTP_SOURCES", lambda raw: json.dumps(
            {**json.loads(raw or "{}"), f"src{tag}": {"host": f"h{tag}"}}))
        secrets.set_secret(f"KEY_{tag}", str(tag))

    assert hammer(add_entry) == []
    store = secrets.load_secrets()
    assert sorted(json.loads(store["FTP_SOURCES"])) == [f"src{n}" for n in range(6)]
    assert all(store[f"KEY_{n}"] == str(n) for n in range(6))
    assert (tmp_path / "secrets.env").stat().st_mode & 0o777 == 0o600


def test_an_edit_that_raises_leaves_the_store_and_its_message_names_no_value(monkeypatch, tmp_path):
    _patch_store(monkeypatch, tmp_path)
    secrets.set_secret("API_KEY", "sk-plain-123")

    def refuse(_current):
        raise RuntimeError("not today")

    with pytest.raises(RuntimeError, match="not today"):
        secrets.update_secret("API_KEY", refuse)
    with pytest.raises(ValueError, match="valid environment variable name") as said:
        secrets.set_secret("not a name", "sk-other-456")
    assert "sk-other-456" not in str(said.value)
    assert secrets.load_secrets() == {"API_KEY": "sk-plain-123"}
