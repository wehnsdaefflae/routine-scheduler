"""The one lenient reader of a markdown document's YAML frontmatter, for files a person edits."""

from __future__ import annotations

import frontmatter
import yaml


def parse_lenient(text: str) -> tuple[dict, str]:
    """`(meta, body)`. Broken YAML reads as no frontmatter, so a bad edit never takes down the
    run or the listing that reads the file; the linter is where it is a loud problem.
    """
    try:
        return frontmatter.parse(text)
    except yaml.YAMLError:
        return {}, text
