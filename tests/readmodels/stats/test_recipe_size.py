"""How long each routine's recipe is now and was a month ago: the files `recipe_versions` versions, and
no baseline where git holds none."""

from datetime import UTC, datetime, timedelta

from helpers import stats_server
from rsched.readmodels.stats.recipe_size import TREND_DAYS, recipe_sizes
from usage_rows import commit_recipe


def test_the_recipe_is_its_document_its_stages_and_its_tuning(tmp_path):
    """Not `routine.yaml`, not a revision in flight, which is staged as a dot-file beside its target, and
    not a directory that is no routine. Without history there is no trend, and no error."""
    server = stats_server(tmp_path)
    d = server.routines_home / "alpha"
    (d / "stages").mkdir(parents=True)
    for name, text in (("routine.yaml", "slug: alpha\n"), ("main.md", "x" * 100),
                       ("stages/one.md", "y" * 50), ("tuning.yaml", "z" * 10),
                       ("stages/.one.md.k2j4x8.tmp", "y" * 55)):
        (d / name).write_text(text, encoding="utf-8")
    (server.routines_home / "not-a-routine").mkdir()
    assert recipe_sizes(server) == {
        "trend_days": TREND_DAYS, "by_routine": {"alpha": {"chars": 160, "chars_baseline": None}}}


def test_the_baseline_is_the_recipe_committed_before_the_lookback(tmp_path):
    """The newest commit at least that old, whatever was committed since."""
    server = stats_server(tmp_path)
    d = server.routines_home / "alpha"
    d.mkdir()
    (d / "routine.yaml").write_text("slug: alpha\n", encoding="utf-8")
    today = datetime.now(UTC)
    for text, days in (("x" * 40, TREND_DAYS + 40), ("x" * 70, TREND_DAYS + 5), ("x" * 90, 2)):
        commit_recipe(d, text, message="revise", date=(today - timedelta(days=days)).isoformat())
    assert recipe_sizes(server)["by_routine"]["alpha"] == {"chars": 90, "chars_baseline": 70}
