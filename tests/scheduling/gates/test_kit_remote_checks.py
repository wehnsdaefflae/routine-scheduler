"""The checks that ask another machine: a page or an API by its fingerprint, and a mailbox by its
watch list. An answer too large, too many or not reachable is not knowing, and so work.
"""

from __future__ import annotations

import base64
import imaplib
import io
import json
import ssl
import urllib.request

import pytest

from kit_context import kit_context, ok_since, one
from rsched.scheduling.gates.kit import run as kit
from rsched.scheduling.gates.kit.kit_net import (  # its own class, as it raises it
    UnknownError,
    _count,
    _matches,
    _resolve,
)


@pytest.fixture
def routine(tmp_path):
    d = tmp_path / "routine"
    (d / "state").mkdir(parents=True)
    return d


# ---- a page -----------------------------------------------------------------------------------


def test_url_changed_fingerprints_the_answer(tmp_path, routine):
    page = tmp_path / "feed.xml"
    page.write_text("<rss><item><guid>a</guid></item></rss>")
    check = [{"kind": "url_changed", "url": page.as_uri(), "select": "feed", "id": "feed"}]
    first = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))
    assert first["decision"] == "run"                     # no fingerprint recorded yet
    fp = one(first)["fingerprint"]
    same = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"feed": fp})))
    assert same["decision"] == "skip"
    page.write_text("<rss><item><guid>a</guid></item><item><guid>b</guid></item></rss>")
    changed = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"feed": fp})))
    assert changed["decision"] == "run"


def test_an_answer_too_large_to_read_whole_is_work(tmp_path, routine):
    """A page that changed only past the limit would fingerprint as unchanged."""
    page = tmp_path / "big.html"
    page.write_bytes(b"x" * (8 * 2**20) + b"<p>first</p>")
    check = [{"kind": "url_changed", "url": page.as_uri(), "id": "big"}]
    first = one(kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1))))
    page.write_bytes(b"x" * (8 * 2**20) + b"<p>second</p>")          # changed past the limit
    baseline = {"big": first.get("fingerprint") or "none recorded"}
    out = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, baseline)))
    assert out["decision"] == "run" and "8 MiB" in one(out)["reason"]


def test_a_urls_query_never_reaches_the_reason(tmp_path, routine, monkeypatch):
    """A query string is where many APIs take their key, and a reason is written to gate.json and
    to a skipped fire's result."""
    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: Answer(b"same"))
    check = [{"kind": "url_changed", "url": "https://api.example/v1/items?api_key=s3cret",
              "id": "u"}]
    first = one(kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1))))
    again = one(kit.evaluate(kit_context(tmp_path, check,
                                 last_ok=ok_since(1, {"u": first["fingerprint"]}))))
    assert again["work"] is False and "api.example/v1/items" in again["reason"]
    assert "s3cret" not in first["reason"] + again["reason"]


def test_url_changed_json_path(tmp_path, routine):
    api = tmp_path / "api.json"
    api.write_text(json.dumps({"meta": {"ts": 1}, "items": [1, 2]}))
    check = [{"kind": "url_changed", "url": api.as_uri(), "select": "json:items", "id": "a"}]
    fp = one(kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1))))["fingerprint"]
    api.write_text(json.dumps({"meta": {"ts": 2}, "items": [1, 2]}))   # only noise moved
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"a": fp})))[
        "decision"] == "skip"


def test_json_paths_map_over_lists(tmp_path, routine):
    api = tmp_path / "models.json"
    api.write_text(json.dumps({"data": [{"id": "m1", "price": 1}, {"id": "m2", "price": 2}]}))
    check = [{"kind": "url_changed", "url": api.as_uri(), "select": "json:data.*.id",
              "id": "ids"}]
    fp = one(kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1))))["fingerprint"]
    api.write_text(json.dumps({"data": [{"id": "m1", "price": 9}, {"id": "m2", "price": 2}]}))
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"ids": fp})))[
        "decision"] == "skip"                            # prices moved, the id set did not
    api.write_text(json.dumps({"data": [{"id": "m1"}, {"id": "m2"}, {"id": "m3"}]}))
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"ids": fp})))[
        "decision"] == "run"


# ---- a mailbox --------------------------------------------------------------------------------


def test_mail_without_its_secret_is_work(tmp_path, routine, monkeypatch):
    monkeypatch.delenv("MAIL_USER", raising=False)
    check = [{"kind": "mail", "host": "imap.invalid", "user_secret": "MAIL_USER",
              "password_secret": "MAIL_PASS"}]
    out = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))
    assert out["decision"] == "run" and "MAIL_USER" in one(out)["reason"]


def test_the_mailbox_login_goes_over_a_verified_tls_connection(tmp_path, routine, monkeypatch):
    """Without a context `IMAP4_SSL` accepts any certificate, and the password goes to whoever
    answers."""
    seen = {}

    class Refused:
        def __init__(self, host, port, *, ssl_context=None, timeout=None):
            seen["tls"] = ssl_context
            raise OSError("connection refused")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Refused)
    monkeypatch.setenv("MAIL_USER", "u")
    monkeypatch.setenv("MAIL_PASS", "p")
    check = [{"kind": "mail", "host": "imap.example", "user_secret": "MAIL_USER",
              "password_secret": "MAIL_PASS"}]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))["decision"] == "run"
    tls = seen["tls"]
    assert tls is not None and tls.verify_mode == ssl.CERT_REQUIRED and tls.check_hostname


class Inbox:
    """Just enough IMAP for `_count`: `n` unread messages, only message `watched` (1 = the
    oldest) from the sender the watch list names."""

    def __init__(self, n: int, watched: int):
        self.n, self.watched = n, watched

    def select(self, _mailbox, readonly):
        assert readonly
        return "OK", [str(self.n).encode()]

    def search(self, _charset, criteria):
        return "OK", [b" ".join(str(i).encode() for i in range(1, self.n + 1))]

    def fetch(self, numbers, query):
        out: list = []
        for num in numbers.split(b","):
            sender = "Watched <w@x.example>" if int(num) == self.watched else "Bulk <b@y.example>"
            out += [(num + b" (BODY[HEADER.FIELDS (FROM SUBJECT)] {40}",
                     f"From: {sender}\r\nSubject: news\r\n\r\n".encode()), b")"]
        return "OK", out


def test_a_mailbox_too_full_to_read_whole_is_work():
    """Only the newest messages are read. When none of them counts and older ones went unread, the
    watched mail may be among those."""
    watch = {"from_any": ["w@x.example"]}
    assert _count(Inbox(400, watched=1), "INBOX", watch, None, [], []) == 1
    assert _count(Inbox(900, watched=900), "INBOX", watch, None, [], []) == 1
    with pytest.raises(UnknownError, match="newest 500"):
        _count(Inbox(900, watched=1), "INBOX", watch, None, [], [])


def test_a_folded_or_encoded_header_is_matched_as_the_reader_sees_it():
    """A Subject folded onto a second line, or sent as an encoded word as an umlaut is, is the same
    Subject."""
    check = {"subject_any": ["ACME"], "from_any": ["jürgen"]}
    folded = "From: A <a@x.example>\r\nSubject: Re: the long thread about\r\n the ACME report\r\n"
    assert _matches(folded, check, [], [])
    word = base64.b64encode("Übersicht ACME".encode()).decode()
    assert _matches(f"From: B <b@x.example>\r\nSubject: =?utf-8?b?{word}?=\r\n", check, [], [])
    named = "From: =?utf-8?q?J=C3=BCrgen_M=C3=BCller?= <j@x.example>\r\nSubject: hi\r\n"
    assert _matches(named, check, [], [])
    moved = 'From: "A Very Long Display Name Indeed"\r\n <d@uni.example>\r\nSubject: ACME\r\n'
    assert _matches(moved, {}, ["d@uni.example"], [])
    assert not _matches(moved, {"subject_any": ["ACME"], "from_domains_not": ["uni.example"]}, [], [])


def test_a_mail_watch_list_counts_any_of_its_entries():
    """A reply from a new address that names the project is still work: the positive filters are
    one watch list, and only the excluded domains take a message away."""
    check = {"from_any": ["lindqvist"], "subject_any": ["ACME"],
             "from_domains_not": ["uni.example"]}

    def hdr(sender, subject):
        return f"From: {sender}\r\nSubject: {subject}\r\n"

    assert _matches(hdr("David Lindqvist <d@geo.example>", "hello"), check, [], [])
    assert _matches(hdr("Someone New <x@new.example>", "Re: ACME Abschluss"), check, [], [])
    assert not _matches(hdr("Someone <x@new.example>", "hello"), check, [], [])
    assert not _matches(hdr("Lindqvist <b@uni.example>", "ACME"), check, [], [])   # excluded
    assert _matches(hdr("Anyone <a@b.example>", "x"), {}, [], [])      # no list: every one
    assert not _matches(hdr("Circular <c@it.uni.example>", "x"),
                        {"from_domains_not": ["uni.example"]}, [], [])


def test_a_special_use_folder_is_found_whatever_the_server_calls_it():
    class Conn:
        def list(self):
            return "OK", [b'(\\HasNoChildren) "/" "INBOX"',
                          b'(\\All \\HasNoChildren) "/" "[Google Mail]/Alle Nachrichten"',
                          b'(\\HasNoChildren \\Sent) "/" "[Google Mail]/Gesendet"']

    assert _resolve(Conn(), "\\All") == "[Google Mail]/Alle Nachrichten"
    assert _resolve(Conn(), "\\Sent") == "[Google Mail]/Gesendet"
    assert _resolve(Conn(), "INBOX") == "INBOX"
    with pytest.raises(UnknownError):
        _resolve(Conn(), "\\Junk")
