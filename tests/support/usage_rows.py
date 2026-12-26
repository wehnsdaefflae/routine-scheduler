"""Usage-stream rows that carry a measured process share, and the recipe commits they run under."""

from __future__ import annotations

from pathlib import Path

from helpers import measured_run, write_usage_stream
from run_builders import git_in


def share_row(i: int, share: float | None, *, slug: str = "r", depth: int = 0,
              recipe: str | None = None, landed: int = 20) -> dict:
    """Run `i` with `share` recorded verbatim and counts that sum to `landed`, the total a run's
    length is read off. `share=None` is an unmeasured run; `recipe=None` a dir without git."""
    rec = measured_run(i, slug=slug)
    rec["depth"], rec["recipe_commit"] = depth, recipe
    if share is not None:
        process = round(share * landed)
        rec["quality"]["overhead"] = {"task": landed - process, "process": process,
                                      "friction": 0, "process_share": share}
    return rec


def share_stream(home: Path, shares: list[float], **kw: object) -> None:
    """The whole usage stream: one `share_row` per share, oldest first."""
    write_usage_stream(home, [share_row(i + 1, s, **kw) for i, s in enumerate(shares)])


def commit_recipe(d: Path, text: str, *, message: str = "recipe", date: str = "") -> str:
    """`text` as the routine's `main.md`, committed; the repository is created on first use.
    Returns the commit."""
    if not (d / ".git").is_dir():
        d.mkdir(parents=True, exist_ok=True)
        git_in(d, "init", "-q", date=date)
    (d / "main.md").write_text(text, encoding="utf-8")
    git_in(d, "add", "-A", date=date)
    git_in(d, "commit", "-qm", message, date=date)
    return str(git_in(d, "rev-parse", "HEAD").stdout.strip())
