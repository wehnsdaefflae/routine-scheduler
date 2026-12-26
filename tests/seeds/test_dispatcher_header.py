"""The `gu` dispatcher reads a util's header exactly as the engine does. The two parsers are
separate copies — `gu` can import nothing — so generated headers go through both: every field must
come out equal, and what the engine's save gate refuses, `gu lint` refuses.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import random
from collections.abc import Iterator
from types import ModuleType

import pytest

from rsched.core.ids import is_slug
from rsched.core.paths import repo_root
from rsched.utils import headercheck, ingests, verbs
from rsched.utils.header import parse_fs, parse_header
from rsched.utils.library import STAGING_PREFIX

FIELDS = ("doc", "summary", "usage", "tags", "secrets", "verb_secrets", "calls", "net", "fs")
CASES = 4000


@pytest.fixture(scope="module")
def gu() -> ModuleType:
    """The dispatcher as a module; it has no `.py` suffix, so its loader is named."""
    loader = importlib.machinery.SourceFileLoader("gu_dispatcher",
                                                  str(repo_root() / "util-seed" / "gu"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


SCRIPT_BLOCK = "# /// script\n# dependencies = []\n# ///\n"
#: What each header line may hold: the documented forms, and the ways an author bends them.
VALUES = {
    "usage": [" gu probe [--json]", " gu probe get X", "", " gu probe put\n  gu probe get [--x]",
              "\n  gu probe get\n  gu probe put X", "\ngu probe get", "\n\n  gu probe get", " X"],
    "calls": [" (none)", " none", " NONE", " git", " git, remote", " Git", " git, the rest", "",
              " git,,none"],
    "tags": [" a, b", " a", "", " ,", " none"],
    "net": [" none", " outbound", " Outbound", " outbound (http)", ""],
    "fs": [" none", " roots", " ROOTS", " rw ~/x, ro /y", " none, roots", " rw x", " RW /x", " ,",
           "", " roots,ro $HOME/z"],
    "secrets": [" (none)", " none", " (None)", " A_KEY", " A_KEY?", " A_KEY@get", " A_KEY@get?",
                " A_KEY?@get", " A_KEY@get, A_KEY@put", " A_KEY@gone", " a_key, B_TOKEN ?", " ?",
                " @get", " A_KEY ? @ get", " (none), A_KEY", ""],
    "ingests": [" web", " Web, mail", " none", " wbe", ""],
}
SUMMARIES = ["probe — a fixture.", "probe - a fixture.", "", "\nprobe — a fixture.",
             "net: outbound", "other — a fixture."]
BODIES = ["", 'import os\nK = os.environ["A_KEY"]\n', 'import os\nN = "A_KEY"\nK = os.getenv(N)\n',
          'import os\nNS = ("A_KEY", "B_TOKEN")\nK = [os.environ.get(n) for n in NS]\n',
          'def f():\n    """net: outbound"""\n']


def _header_line(rng: random.Random, key: str) -> str:
    shown = rng.choice([key, key, key, key, key.upper(), key.capitalize()])
    indent = rng.choice(["", "", "", "  "])
    colon = rng.choice([":", ":", ":", ":", " :"])
    # mostly the plain value, so that one bent line decides a verdict often
    value = VALUES[key][0] if rng.random() < 0.6 else rng.choice(VALUES[key])
    return f"{indent}{shown}{colon}{value}"


def _sources(seed: int) -> Iterator[str]:
    """Util sources whose headers vary in every way an author can write one."""
    rng = random.Random(seed)  # noqa: S311 — a repeatable generator, no secret
    for _ in range(CASES):
        keys = [k for k in VALUES if rng.random() < 0.95]
        keys += rng.sample(sorted(VALUES), k=rng.choice([0, 0, 0, 1, 2]))    # a repeated line
        if rng.random() < 0.3:
            rng.shuffle(keys)
        lines = [_header_line(rng, key) for key in keys]
        if rng.random() < 0.3:
            lines.insert(rng.randrange(len(lines) + 1),
                         rng.choice(["", "prose", "secrets are kept.", "informational-exits: 2"]))
        opening, closing = rng.choice([('"""', '"""')] * 6 + [("'''", "'''"), ('r"""', '"""')])
        doc = "\n".join([rng.choice(SUMMARIES[:1] * 5 + SUMMARIES), "", *lines])
        yield (f"{SCRIPT_BLOCK}{opening}{doc}\n--json --selftest\n{closing}\n"
               f"{rng.choice(BODIES)}")


@pytest.fixture(scope="module")
def sources() -> list[str]:
    return list(_sources(seed=1))


def test_every_field_of_a_header_reads_the_same_on_both_sides(gu, sources):
    for src in sources:
        engine, seed = parse_header(src), gu.parse_header(src)._asdict()
        assert seed == {field: engine[field] for field in FIELDS}, src


@pytest.mark.slow     # waits for one dispatcher process per header
def test_what_the_engine_refuses_in_a_header_the_dispatcher_refuses(gu, sources):
    """One direction only: `gu lint` asks for more than the save gate does."""
    verdicts = {True: 0, False: 0}
    for src in sources:
        refused = headercheck.header_problems(src)
        verdicts[bool(refused)] += 1
        assert not refused or gu.util_problems("probe", src), f"{refused}\n{src}"
    assert min(verdicts.values()) > 100, f"the generator reaches one verdict only: {verdicts}"


@pytest.mark.slow     # waits for one dispatcher process per header
def test_each_rule_behind_the_verdict_is_the_engines(gu, sources):
    for src in sources:
        doc = parse_header(src)["doc"]
        header = gu.parse_header(src)
        assert gu.declared_verbs(header.usage) == set(verbs.declared_verbs(src)), src
        assert bool(gu.ingests_problems(doc)) == bool(ingests.problems(doc)), src
        assert gu.secrets_read(src) == headercheck._secrets_read(src), src
        if header.fs:
            assert gu.fs_problems(header.fs) == parse_fs(header.fs)[2], src


def test_the_shared_vocabulary_is_one(gu):
    assert gu.STAGING_PREFIX == STAGING_PREFIX
    assert gu.INGEST_SOURCES == ingests.SOURCES
    for name in ("a", "a-1", "A", "-a", "", "a_b", "1a"):
        assert bool(gu.SLUG_RE.match(name)) == is_slug(name), name
