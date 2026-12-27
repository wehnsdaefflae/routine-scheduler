"""Files a run left behind, on the page of that run, and what a page among them that runs a script
could reach."""

from __future__ import annotations

from playwright.sync_api import Error as PlaywrightError

from ui_helpers import until

RUN = "20260715-150000"

#: A page that TRIES what its frame must refuse and writes down what it got: the token the console
#: keeps, and an answer of the API. The console's own origin would get both.
PROBE = """<!doctype html><meta charset="utf-8"><title>probe</title>
<body><p id="out">pending</p><script>
var said = [];
try { said.push("storage:" + (localStorage.getItem("rsched_token") || "empty")); }
catch (e) { said.push("storage:blocked"); }
fetch("/api/status").then(function (r) { return r.text(); })
  .then(function (t) { said.push("api:" + t.slice(0, 40)); })
  .catch(function (e) { said.push("api:blocked"); })
  .then(function () { document.getElementById("out").textContent = said.join(" | "); });
</script>"""

#: A page that hands its work BACK: the export an interactive artifact owes its reader. The click
#: makes a blob and saves it, which the frame's sandbox decides.
EXPORTER = """<!doctype html><meta charset="utf-8"><title>exporter</title>
<body><textarea id="text">session text</textarea>
<button id="save">save</button><p id="out">pending</p><script>
document.getElementById("save").addEventListener("click", function () {
  var blob = new Blob([document.getElementById("text").value], { type: "text/plain" });
  var a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "session.txt";
  document.body.appendChild(a);
  a.click();
  a.remove();
  document.getElementById("out").textContent = "saved";
});
</script>"""

#: The same as a picture, which runs its script when it is opened as a page.
SVG_PROBE = """<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">
<text id="out">pending</text><script>
var said = "storage:";
try { said += localStorage.getItem("rsched_token") || "empty"; } catch (e) { said += "blocked"; }
document.getElementById("out").textContent = said;
</script></svg>"""


def seed_artifacts(ui, files: dict[str, str], *, slug: str = "uir", run: str = RUN) -> None:
    """A finished run of `slug` and these files in its artifacts directory."""
    ui.seed_run(slug, run, "finished", summary="done")
    home = ui.routine_dir(slug) / "artifacts"
    home.mkdir(exist_ok=True)
    for name, text in files.items():
        (home / name).write_text(text, encoding="utf-8")


def open_run(ui, page, *, run: str = RUN) -> None:
    page.goto(f"{ui.url}/#/run/uir:{run}")


def what_it_read(page) -> str:
    """The probe's own words, from whichever frame of the page it ran in: that it says anything
    means that it ran."""
    found: list[str] = []

    def ran() -> bool:
        for frame in page.frames:
            try:
                text = frame.evaluate("() => document.getElementById('out')?.textContent || ''")
            except PlaywrightError:      # a frame that is still loading has nothing to say
                continue
            if text and text != "pending":
                found.append(text)
        return bool(found)

    until(ran, what="the probe's own script", page=page)
    return found[0]
