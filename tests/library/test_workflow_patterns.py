"""A workflow pattern read without being run, and the Markdown a routine's recipe is made of it."""

from pathlib import Path

import frontmatter

from rsched.library.pyworkflow import dump_markdown, parse_py, render_markdown

SEED = Path(__file__).resolve().parents[2] / "library-seed"

HEAD = ('"""p"""\n'
        'META = {"name": "X", "slug": "x", "description": "d", "when_to_use": "w",\n'
        '        "version": 1, "tags": ["a", "b", "c"]}\n'
        'PHASES = ["steady"]\n')


def test_a_pattern_is_parsed_statically_and_rendered_with_every_required_section():
    source = (SEED / "workflows" / "general-task.py").read_text()
    meta = parse_py(source)
    assert meta["slug"] == "general-task" and meta["has_main"]
    assert meta["phases"] == ["bootstrap", "steady", "wrap-up"]
    markdown = render_markdown(source, meta)
    assert all(s in markdown for s in ("## Run flow", "## Phases", "```python"))
    assert "## Completion criteria" not in markdown


def test_rendered_steps_are_what_main_sequences():
    """The step list is introduced as the steps in the order and control flow of `main()`: call order,
    not definition order, and a helper no step of main calls is no work to act out."""
    source = (HEAD + "def main():\n    second()\n    first()\n"
              'def first():\n    """First step."""\n    helper()\n'
              'def second():\n    """Second step."""\n'
              'def helper():\n    """Pure plumbing nobody acts out."""\n')
    markdown = render_markdown(source, parse_py(source))
    assert "**second** — Second step." in markdown and "**first** — First step." in markdown
    assert "helper" not in markdown.split("```python")[0]
    assert markdown.index("**second**") < markdown.index("**first**")


def test_a_pattern_without_main_still_renders_its_steps():
    source = HEAD + 'def only():\n    """The only step."""\n'
    assert "**only** — The only step." in render_markdown(source, parse_py(source))


def test_dump_markdown_roundtrips_through_engine_parse():
    """What a recipe writer writes is what the engine parses back: nested provenance, key order, and
    a body holding its own `---` lines."""
    meta = {"name": "N", "slug": "s",
            "materialized_from": {"slug": "wf", "commit": "abc123", "version": 3},
            "tools": ["ask_user", "finish"]}
    body = "## Run flow\n1. x\n\n---\n\n## Completion criteria\n- done\n"
    text = dump_markdown(meta, body)
    meta2, body2 = frontmatter.parse(text)
    assert meta2 == meta and list(meta2) == list(meta)     # values AND key order survive
    assert body2 == body.strip()                           # later --- stays in the body
    assert text.endswith("\n") and not text.endswith("\n\n")
