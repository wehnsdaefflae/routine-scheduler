"""The util catalog is an INDEX of the library: names grouped by category, with the route to what
each one does. The one thing said beside a name is what decides whether calling it is right — a
reservation, or a util meant for a run that cannot see images."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from prompt_loops import prompt_ctx
from rsched.engine.prompt.capabilities import capabilities_digest
from rsched.engine.prompt.utilcatalog import util_catalog_block, util_category
from rsched.permissions.grantpolicy import GrantPolicy

UTILS = [
    {"name": "websearch", "summary": "web search via DuckDuckGo", "tags": ["web", "search"]},
    {"name": "mail", "summary": "list, read, attachments", "tags": ["email", "inbox"]},
    {"name": "darknet", "summary": "fetch .onion pages", "tags": ["tor"]},
    {"name": "oddball", "summary": "matches no category", "tags": ["nothing-matches-this"]},
]


def test_the_catalog_carries_names_in_groups_and_no_summaries():
    """The whole block is re-read on every turn, so a summary in it is paid for on every turn."""
    text = util_catalog_block(UTILS, ["util"], None)
    assert text.split("\n", 1)[1] == (
        "### Email & messaging (1)\n- mail\n\n"
        "### Web, browser & scraping (2)\n- darknet\n- websearch\n\n"
        "### Other (1)\n- oddball")
    for util in UTILS:
        assert util["summary"] not in text


def test_the_header_says_how_to_learn_what_a_util_does():
    """Bare names with no route would make the library read as smaller than it is. A run that
    cannot call utils still reads the list, as a map of what a routine could be built to do."""
    callable_, read_only = (util_catalog_block(UTILS, kinds, None).split("\n", 1)[0]
                            for kinds in (["util"], []))
    assert "name=search" in callable_ and "name=list" in callable_
    assert "cannot CALL utils" in read_only and "name=search" not in read_only


def test_an_empty_library_says_so(make_routine, tmp_path):
    """Silence would read as a section that was lost."""
    assert "(none in the library yet)" in capabilities_digest(prompt_ctx(make_routine, tmp_path))


@pytest.mark.parametrize(("tags", "category"), [
    (["code", "dev"], "Code & development"),
    (["communication"], "Email & messaging"),
    ([], "Other"),
    (None, "Other"),
    (["health", "logs"], "Scheduler, runs, logs & audit"),   # the vocabulary's order decides
])
def test_a_util_is_filed_under_the_first_category_its_tags_meet(tags, category):
    """A daemon-health util tagged both ways belongs with the logs, not under fitness."""
    assert util_category(tags) == category


@pytest.mark.parametrize(("grants", "row"), [
    (GrantPolicy(gated_utils={"darknet": ("darknet",)}),
     "- darknet  [reserved — not granted to this routine]"),
    (GrantPolicy(gated_utils={"darknet": ("darknet",)}, denied=frozenset({"util:darknet"})),
     "- darknet  [reserved — declined by the user]"),
    (GrantPolicy(gated_utils={"darknet": ("darknet",)}, utils=frozenset({"darknet"})),
     "- darknet"),
    (GrantPolicy(gated_verbs={"mail": {"send": ("messaging-email",)}}),
     "- mail  [send reserved — not granted to this routine]"),
], ids=["not granted", "declined for good", "granted", "one verb"])
def test_a_reservation_is_said_beside_the_name(grants, row):
    """It decides whether the call is possible at all: without it a run spends a turn on the
    refusal, or asks again for what the user already declined."""
    assert row in util_catalog_block(UTILS, ["util"], grants).splitlines()


@pytest.mark.parametrize(("multimodal", "noted"), [(True, True), (False, False), (None, False)],
                         ids=["multimodal", "text-only", "unresolvable"])
def test_only_a_run_that_sees_images_is_pointed_past_the_vision_util(
        make_routine, tmp_path, multimodal, noted):
    """`vision` forwards an image to another model for a run that cannot look itself. A run that
    can is told so before the call; where the call is right, or the model could not be resolved,
    there is no note. The util stays listed either way (R2249)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    main = ctx.server.libraries_home / "utils" / "vision" / "main.py"
    main.parent.mkdir(parents=True)
    main.write_text('"""vision — see images for a text-only model.\n\n'
                    'usage: gu vision FILE\ntags: vision, media\n"""\n', encoding="utf-8")

    def for_model(*_a):
        if multimodal is None:
            raise RuntimeError("endpoint is unreachable")
        return SimpleNamespace(), SimpleNamespace(endpoint="e", model="m", context_tokens=1_000_000,
                                                  multimodal=multimodal)

    ctx.registry = SimpleNamespace(for_model=for_model)
    row = next(line for line in capabilities_digest(ctx).splitlines()
               if line.startswith("- vision"))
    assert ("[for a text-only run" in row and "view_image path=" in row) is noted
    assert (row == "- vision") is not noted
