"""`rsched lint` and `rsched scaffold`: the library's defects fail the lint, and a scaffold either
leaves a whole routine or exits 2 with a message and leaves no directory.
"""

import pytest

from rsched.cli import instance, main


def test_the_shipped_seeds_lint_clean_and_a_bad_pattern_is_named(cli_server, capsys):
    assert main(["lint"]) == 0
    assert "PROBLEMS" not in capsys.readouterr().out

    junk = cli_server.libraries_home / "workflows" / "junk-flow.py"
    junk.write_text("print('not a workflow')\n", encoding="utf-8")
    assert main(["lint"]) == 1
    out = capsys.readouterr().out
    assert "junk-flow" in out and "PROBLEMS" in out
    assert main(["lint", "no-such-name"]) == 0          # the filter leaves the bad file out


def test_a_named_library_is_linted_without_reading_the_server_config(cli_server, monkeypatch):
    """A jailed caller cannot read the config, so `--libraries-home` must not need it."""
    def unreadable():
        raise AssertionError("the server config was read")
    monkeypatch.setattr(instance, "load_server_config", unreadable)
    assert main(["lint", "--libraries-home", str(cli_server.libraries_home)]) == 0
    with pytest.raises(AssertionError, match="config was read"):
        main(["lint"])


def test_a_scaffold_without_an_endpoint_still_leaves_a_whole_routine(cli_server):
    """No model to write the stages, so the pattern is materialized as it stands."""
    assert main(["scaffold", "scaffed", "--workflow", "general-task", "--cron", "0 7 * * *",
                 "--tz", "Europe/Berlin", "--description", "a scaffold test", "--tag", "t1"]) == 0
    d = cli_server.routines_home / "scaffed"
    assert all((d / name).is_file() for name in ("main.md", "routine.yaml", "tuning.yaml"))
    assert "## Done when" in (d / "main.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(("options", "said"), [
    (["--workflow", "no-such-pattern"], "no-such-pattern"),
    (["--workflow", "general-task", "--tz", "Europe/Berlinn", "--cron", "0 7 * * *"],
     "Europe/Berlinn"),
    (["--workflow", "general-task", "--instruction-file", "{a directory}"], "error:"),
], ids=["pattern", "zone", "instruction-file"])
def test_a_scaffold_that_cannot_be_made_is_a_usage_error_and_leaves_nothing(
        cli_server, tmp_path, capsys, options, said):
    """A zone no routine can load would otherwise be written and fire on another clock."""
    words = [str(tmp_path) if word == "{a directory}" else word for word in options]
    assert main(["scaffold", "refused", *words]) == 2
    err = capsys.readouterr().err
    assert said in err and "Traceback" not in err
    assert not (cli_server.routines_home / "refused").exists()
