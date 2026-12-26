"""A util's docstring header: what each line parses to, and what the header gate refuses, from a missing
line to a credential or a sibling the code uses without declaring it."""

from rsched.utils import header
from rsched.utils.headercheck import header_problems

VERB_UTIL = (
    "# /// script\n# dependencies = []\n# ///\n"
    '"""verbs — a verb-dispatched util.\n\n'
    "usage: gu verbs <verb> [verb args] [--json]\n"
    "  gu verbs read FILE [--pages SPEC] [--json]\n"
    "      extract text from FILE\n"
    "  gu verbs write FILE --text S [--json]\n"
    "\n"
    "A paragraph of prose that is NOT part of the usage block.\n"
    "calls: (none)\n"
    "secrets: (none)\n"
    "tags: demo\n"
    "net: none\n"
    "fs: none\n"
    '"""\nprint("ok")\n'
)

GOOD_UTIL = (
    "# /// script\n# dependencies = []\n# ///\n"
    '"""demo — a demo util.\n\n'
    "usage: gu demo [--json]\n"
    "calls: (none)\n"
    "secrets: DEMO_API_KEY\n"
    "tags: demo, testing\n"
    "net: none\n"
    "fs: none\n"
    '"""\n'
    'import os\nkey = os.environ.get("DEMO_API_KEY")\n'
)


def test_usage_block_keeps_every_verb_and_stops_at_the_header(tmp_path):
    """`usage:` is a BLOCK: every discovery surface teaches all of a util's verbs from it."""
    usage = header.parse_header(VERB_UTIL)["usage"]
    lines = usage.splitlines()
    assert lines[0] == "usage: gu verbs <verb> [verb args] [--json]"
    assert "gu verbs read FILE [--pages SPEC] [--json]" in usage    # the verb the caller needs
    assert "gu verbs write FILE --text S [--json]" in usage
    assert lines[1].startswith("  ")                                # the author's table survives
    assert "NOT part of the usage block" not in usage               # stops at the blank line
    assert "tags:" not in usage                                     # …and at the next header key
    # a block that runs straight into the next key ends there, with no blank line between
    tight = header.parse_header(
        '"""x — y.\n\nusage: gu x A\n  gu x B\ncalls: (none)\ntags: t\nnet: none\nfs: none\n"""\n')
    assert tight["usage"] == "usage: gu x A\n  gu x B"
    assert tight["tags"] == ["t"]


def test_usage_label_with_no_invocation_is_a_header_problem():
    """A bare `usage:` label is a defect ONLY when nothing follows it; a header that lists every
    verb underneath is complete."""
    listed = VERB_UTIL.replace("usage: gu verbs <verb> [verb args] [--json]\n", "usage:\n")
    assert header_problems(listed) == []
    empty = VERB_UTIL.replace("usage: gu verbs <verb> [verb args] [--json]\n"
                              "  gu verbs read FILE [--pages SPEC] [--json]\n"
                              "      extract text from FILE\n"
                              "  gu verbs write FILE --text S [--json]\n", "usage:\n")
    assert any("names no invocation" in p for p in header_problems(empty))


def test_header_problems_gate():
    """Tags, `net:` and `fs:` are required, and every credential-looking variable the code reads
    must be DECLARED in the docstring: a comment above it does not count."""
    assert header_problems(GOOD_UTIL) == []
    no_tags = GOOD_UTIL.replace("tags: demo, testing\n", "")
    assert any("tags" in p for p in header_problems(no_tags))
    undeclared = GOOD_UTIL.replace("secrets: DEMO_API_KEY\n", "secrets: (none)\n")
    probs = header_problems(undeclared)
    assert any("DEMO_API_KEY" in p for p in probs)
    # comment-form declaration outside the docstring does NOT count
    comment_form = ("# secrets: DEMO_API_KEY\n"
                    + GOOD_UTIL.replace("secrets: DEMO_API_KEY\n", ""))
    assert any("DEMO_API_KEY" in p for p in header_problems(comment_form))
    # plain env vars (no KEY/TOKEN/SECRET shape) need no declaration
    plain = GOOD_UTIL.replace('os.environ.get("DEMO_API_KEY")', 'os.environ.get("HOME")')
    assert header_problems(plain) == []
    # the net: line is required, with exactly outbound|none as values
    no_net = GOOD_UTIL.replace("net: none\n", "")
    assert any("net:" in p for p in header_problems(no_net))
    bad_net = GOOD_UTIL.replace("net: none\n", "net: sometimes\n")
    assert any("net:" in p for p in header_problems(bad_net))
    assert header_problems(GOOD_UTIL.replace("net: none\n", "net: outbound\n")) == []
    # the fs: line is required on the same terms, and its entries are validated
    no_fs = GOOD_UTIL.replace("fs: none\n", "")
    assert any("'fs:'" in p for p in header_problems(no_fs))
    bad_fs = GOOD_UTIL.replace("fs: none\n", "fs: rw relative/path\n")
    assert any("absolute path" in p for p in header_problems(bad_fs))
    both = GOOD_UTIL.replace("fs: none\n", "fs: none, roots\n")
    assert any("cannot be combined" in p for p in header_problems(both))
    assert header_problems(GOOD_UTIL.replace("fs: none\n",
                                             "fs: roots, rw $SESSION_DIR\n")) == []
    # grouped read (the `ftp` pattern): names in a tuple looped over os.environ — the
    # credential-shaped one must be declared even though it never appears at an environ[...] site.
    grouped = (
        "# /// script\n# dependencies = []\n# ///\n"
        '"""grp — grouped-read util.\n\n'
        "usage: gu grp\ncalls: (none)\ntags: test\nnet: outbound\nfs: none\n"
        '"""\n'
        "import os\n"
        '_KEYS = ("FTP_HOST", "FTP_USER", "FTP_PASS", "FTP_PORT")\n'
        "cfg = {k: os.environ.get(k) for k in _KEYS}\n"
    )
    assert any("FTP_PASS" in p for p in header_problems(grouped)), header_problems(grouped)
    declared_grp = grouped.replace("tags: test\n", "secrets: FTP_PASS\ntags: test\n")
    assert header_problems(declared_grp) == []


def test_parse_header_net_and_calls():
    h = header.parse_header(GOOD_UTIL)
    assert h["net"] == "none" and h["calls"] == [] and h["secrets"] == ["DEMO_API_KEY"]
    with_calls = GOOD_UTIL.replace("calls: (none)\n", "calls: adder, page-fetch\n")
    assert header.parse_header(with_calls)["calls"] == ["adder", "page-fetch"]
    # a header without the lines parses as undeclared — fail closed downstream
    bare = '"""x — y.\n\nusage: gu x\n"""\n'
    h = header.parse_header(bare)
    assert h["net"] == "" and h["calls"] == [] and h["secrets"] == []
    assert h["optional_secrets"] == []
    # `secrets: none` declares no secret, and never one named "none"
    for spelling in ("secrets: none\n", "secrets: (none)\n", "secrets: NONE\n"):
        hn = header.parse_header(GOOD_UTIL.replace("secrets: DEMO_API_KEY\n", spelling))
        assert hn["secrets"] == [], spelling
    # a trailing '?' marks a secret OPTIONAL: the bare name is in both lists
    opt = GOOD_UTIL.replace("secrets: DEMO_API_KEY\n", "secrets: DEMO_API_KEY, EXTRA_TOKEN?\n")
    ho = header.parse_header(opt)
    assert ho["secrets"] == ["DEMO_API_KEY", "EXTRA_TOKEN"]
    assert ho["optional_secrets"] == ["EXTRA_TOKEN"]
    assert header.parse_header(GOOD_UTIL)["optional_secrets"] == []


def test_calls_line_prose_is_a_header_problem():
    """Prose on the `calls:` line is named rather than ignored: it would be read as a call the
    moment one of its words is a util's name."""
    prose = GOOD_UTIL.replace("calls: (none)\n",
                              "calls: (none — standalone; sibling of page-fetch)\n")
    assert any("not a slug" in p for p in header_problems(prose)), header_problems(prose)
    assert header_problems(GOOD_UTIL.replace("calls: (none)\n", "calls: none\n")) == []
    assert header_problems(GOOD_UTIL.replace("calls: (none)\n", "calls: adder, page-fetch\n")) == []


def test_header_problems_flags_undeclared_gu_calls():
    """Code exec'ing a sibling via ["gu", "<name>"] without declaring it on `calls:` is
    rejected — transitive secret/net resolution only walks DECLARED calls."""
    base = ('"""caller — calls a sibling.\n\nusage: gu caller\ntags: test\n'
            'secrets: (none)\n{calls_line}net: none\nfs: none\n"""\n'
            'import subprocess\n'
            'subprocess.run(["gu", "adder", "1", "2"])\n')
    problems = header_problems(base.format(calls_line=""))
    assert any("adder" in p and "calls:" in p for p in problems)
    assert not header_problems(base.format(calls_line="calls: adder\n"))
