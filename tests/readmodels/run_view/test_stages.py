"""A recipe's stage files read as phases: their order is where the main document first names each file, and
a run entered a stage it read or one it recorded."""

import pytest

from rsched.library import stages


def test_the_phases_are_the_stage_files_in_the_order_the_document_routes_them(tmp_path):
    """One the flow leaves out follows, and one never named is last: the front matter's own list is
    no mention, nor is a word that only holds the name. The first heading describes it."""
    d = tmp_path / "r"
    (d / "stages").mkdir(parents=True)
    (d / "stages" / "act.md").write_text("# Step: apply the fixes\n…\n", encoding="utf-8")
    (d / "stages" / "gather.md").write_text("prose without a heading\n", encoding="utf-8")
    (d / "stages" / "extra.md").write_text("# leftover\n", encoding="utf-8")
    (d / "stages" / "tidy.md").write_text("# tidying\n", encoding="utf-8")
    (d / "main.md").write_text(
        "---\nname: R\nmodules:\n- act\n- extra\n- gather\n- tidy\n---\n"
        "## Standing practices come first in prose\n\n## Run flow\n"
        "1. `stages/gather.md` — collect.\n2. `stages/act.md` — apply.\n\n"
        "Any time may be used to tidy.\n", encoding="utf-8")
    phases = stages.stage_phases(d)
    assert [s["name"] for s in phases] == ["gather", "act", "tidy", "extra"]
    assert phases[1]["desc"] == "Step: apply the fixes"
    assert phases[0]["desc"] == ""   # no heading — no description
    # 'act' matched its own mention, not the 'practices' substring (word-ish boundaries)
    assert stages.module_rank((d / "main.md").read_text(encoding="utf-8"), "act") \
        > stages.module_rank((d / "main.md").read_text(encoding="utf-8"), "gather")


@pytest.mark.parametrize("flow", [
    "1. `stages/orient.md` — look around.\n2. `stages/record.md` — close.\n",
    "Begin with `stages/orient.md`. `stages/record.md` closes.\n"])
def test_a_file_reference_outranks_a_name_in_the_prose(tmp_path, flow):
    """An introduction may name a stage long before the flow reaches it, whether that is a list or
    not."""
    d = tmp_path / "r"
    (d / "stages").mkdir(parents=True)
    (d / "stages" / "orient.md").write_text("# Step: orient\n", encoding="utf-8")
    (d / "stages" / "record.md").write_text("# Step: record\n", encoding="utf-8")
    (d / "main.md").write_text(
        f"Work until `record` finishes the run.\n\n## Run flow\n{flow}", encoding="utf-8")
    assert [s["name"] for s in stages.stage_phases(d)] == ["orient", "record"]


def test_an_outline_is_the_headings_outside_code():
    """From the second level down."""
    md = ("# Title\n\n## Run flow\n\n```python\n## not a heading\ndef run(): ...\n```\n\n"
          "## Completion criteria\n### Sub point\ntext\n#### deep\n")
    got = [(h["level"], h["text"]) for h in stages.outline(md)]
    assert got == [(2, "Run flow"), (2, "Completion criteria"), (3, "Sub point"), (4, "deep")]


def test_the_recipe_tree_lists_the_stages_in_flow_order(tmp_path):
    """Named in bold as well as by file, and the rest after them."""
    d = tmp_path / "r"
    (d / "stages").mkdir(parents=True)
    (d / "main.md").write_text(
        "## Run flow\n1. **survey** — c.\n2. **draft** — d.\n\n## Completion criteria\n- done\n",
        encoding="utf-8")
    (d / "stages" / "draft.md").write_text("## How\ndo it\n", encoding="utf-8")
    (d / "stages" / "survey.md").write_text("text\n", encoding="utf-8")
    (d / "stages" / "extra.md").write_text("no flow entry\n", encoding="utf-8")   # extras sort last
    tree = stages.recipe_tree(d)
    assert tree["main"]["path"] == "main.md"
    assert [h["text"] for h in tree["main"]["outline"]] == ["Run flow", "Completion criteria"]
    assert [s["name"] for s in tree["stages"]] == ["survey", "draft", "extra"]
    assert [h["text"] for h in tree["stages"][1]["outline"]] == ["How"]


def test_a_stage_was_entered_when_it_was_read_or_recorded(tmp_path):
    """A run may work a stage without reading its file again. A phase that is no stage of this
    recipe is no evidence."""
    d = tmp_path / "r"
    (d / "stages").mkdir(parents=True)
    for stem in ("orient", "gather", "act", "record"):
        (d / "stages" / f"{stem}.md").write_text(f"# Step: {stem}\n", encoding="utf-8")
    (d / "main.md").write_text(
        "## Run flow\n1. `stages/orient.md`\n2. `stages/gather.md`\n"
        "3. `stages/act.md`\n4. `stages/record.md`\n", encoding="utf-8")

    cov = stages.stage_coverage(d, ["orient"], recorded=["gather", "act"])
    assert cov["declared"] == ["orient", "gather", "act", "record"]
    assert cov["entered"] == ["orient", "gather", "act"]   # flow order, not arrival order
    assert cov["skipped"] == ["record"]                    # the only one genuinely untouched

    assert stages.stage_coverage(d, [], recorded=["not-a-stage"])["entered"] == []
    assert stages.stage_coverage(d, ["orient"])["skipped"] == ["gather", "act", "record"]
