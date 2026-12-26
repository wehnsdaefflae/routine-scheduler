"""A credential inside a URL: found wherever it stands, removed without touching the rest."""

from __future__ import annotations

import base64
import io
from urllib.parse import quote

import pytest

from rsched.redaction.captured_output import read_capped
from rsched.redaction.urlsecret import passwords, without_userinfo


@pytest.mark.parametrize(("value", "bare", "found"), [
    ("http://me:hunter22@proxy:3128", "http://proxy:3128", ["hunter22"]),
    ("postgres://u:p%40ssword@db/app?x=1", "postgres://db/app?x=1", ["p%40ssword", "p@ssword"]),
    ("https://ghp_token@github.com/a", "https://github.com/a", ["ghp_token"]),
    ("redis://:only@cache", "redis://cache", ["only"]),
    ("amqp://u:p@ss@mq", "amqp://mq", ["p@ss"]),
    ("postgres://u:a/b#c@db/app", "postgres://db/app", ["a/b#c"]),
    ("http://a:one@x,http://b:two@y", "http://x,http://y", ["one", "two"]),
    ("socks5h://me@proxy", "socks5h://proxy", ["me"]),
    ("nats://a-token@mq", "nats://mq", ["a-token"]),
    ("postgres://postgres@db/app", "postgres://db/app", []),
    ("postgresql+psycopg://reporting@db", "postgresql+psycopg://db", []),
    ("git+ssh://deployer@host/a", "git+ssh://host/a", []),
    ("git+https://ghp_token@github.com/a", "git+https://github.com/a", ["ghp_token"])])
def test_a_urls_credential_is_found_and_removed(value, bare, found):
    assert without_userinfo(value) == bare
    assert passwords(value) == found


@pytest.mark.parametrize("value", [
    "http://proxy:3128", "https://unpkg.com/@scope/pkg@1.2.3", "http://host:80/@me",
    "http://[::1]:80/@me", "https://x.org/?mail=a@b.c", "me@example.com", "/usr/bin:/bin",
    "https://x.org:/@me", ""])
def test_a_value_without_one_is_left_alone(value):
    assert without_userinfo(value) == value and passwords(value) == []


def test_a_password_printed_without_its_url_is_redacted():
    out = read_capped(io.StringIO("login as u with hunter22 at db\n"), 10_000,
                      secrets={"DATABASE_URL": "postgres://u:hunter22@db/app"})
    assert out == "login as u with [secret DATABASE_URL redacted] at db\n"


def test_a_user_name_with_no_password_stays_an_ordinary_word():
    out = read_capped(io.StringIO("the postgres server is up\n"), 10_000,
                      secrets={"DATABASE_URL": "postgres://postgres@db/app"})
    assert out == "the postgres server is up\n"


def test_an_encoded_copy_of_a_value_is_not_recognised():
    """What the capture seam does not claim: it matches a value as it is stored, and a URL's
    password also as a program decodes it. Any other encoding of a value passes."""
    value = "s3cret/value+more"
    encoded = [base64.b64encode(value.encode()).decode(), quote(value, safe="")]
    out = read_capped(io.StringIO("\n".join([value, *encoded])), 10_000, secrets={"API_KEY": value})
    assert out.splitlines() == ["[secret API_KEY redacted]", *encoded]
