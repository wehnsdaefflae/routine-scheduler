"""The Help tab's guides: `docs/*.md` rendered into self-contained HTML pages that follow the
console's theme.

They land OUTSIDE the source tree, so a build never dirties it, and the app serves them at `/docs`.
The daemon builds at boot, in a thread, and only when the guides changed.
"""

from __future__ import annotations

import html
import logging
import os
import re
from pathlib import Path

import markdown2

from rsched import __version__
from rsched.core.paths import atomic_write, atomic_write_json, expand

log = logging.getLogger("rsched.docs")

STAMP_FILE = ".stamp"

#: The console's own favicon (index.html).
FAVICON = ("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'>"
           "<circle cx='50' cy='50' r='34' fill='none' stroke='%233fd8c2' stroke-width='8'/>"
           "<circle cx='50' cy='16' r='9' fill='%233fd8c2'/></svg>")

#: Stamps the theme the console chose, which it passes as `?theme=`; without one a page follows the
#: machine, as the console does.
THEME_SCRIPT = """
var t = new URLSearchParams(location.search).get('theme');
if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
"""

#: tokens.css's tokens, restated because a page served from `/docs` loads nothing from `static/`.
THEME_TOKENS = """
:root { color-scheme: light dark; }
:root[data-theme="light"] { color-scheme: light; }
:root[data-theme="dark"] { color-scheme: dark; }
:root {
  --deck:    light-dark(#f4f6f9, #0d1218);
  --plate:   light-dark(#ffffff, #151e29);
  --plate-2: light-dark(#f7f9fc, #1b2634);
  --rule:    light-dark(#dde3ec, #223044);
  --ink:     light-dark(#16202c, #e3e9f0);
  --ink-2:   light-dark(#4d5f74, #94a5b8);
  --ink-3:   light-dark(#5a6c80, #7a90a8);
  --signal:  light-dark(#0f9b8a, #3fd8c2);
  --iris:    light-dark(#6a55d0, #a99cf5);
  --f-display: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --f-mono: ui-monospace, "SF Mono", "SFMono-Regular", "Cascadia Mono", Menlo, Consolas, monospace;
  --f-prose: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
"""

GUIDE_CSS = THEME_TOKENS + """
* { box-sizing: border-box; }
body { margin: 0; padding: 26px 32px 60px; background: var(--deck); color: var(--ink);
  font: 15px/1.65 var(--f-prose); max-width: 860px; }
h1, h2, h3 { color: var(--ink); font-family: var(--f-display); line-height: 1.25; }
h1 { font-size: 26px; } h2 { margin-top: 34px; } h3 { margin-top: 26px; }
a { color: var(--signal); }
code { font-family: var(--f-mono); font-size: 13px;
  background: var(--plate-2); border: 1px solid var(--rule); border-radius: 4px; padding: 1px 5px; }
pre { background: var(--plate); border: 1px solid var(--rule); border-radius: 8px;
  padding: 12px 14px; overflow-x: auto; }
pre code { background: none; border: none; padding: 0; }
table { border-collapse: collapse; margin: 12px 0; display: block; overflow-x: auto; }
th, td { border: 1px solid var(--rule); padding: 6px 12px; text-align: left; }
th { background: var(--plate-2); font-family: var(--f-display); }
blockquote { border-left: 3px solid var(--iris); margin-left: 0; padding-left: 14px;
  color: var(--ink-2); }
hr { border: none; border-top: 1px solid var(--rule); }
"""

#: The Help tab's reading order: orientation, worked examples, then the deeper contracts. A guide
#: not named here follows them alphabetically, so a new one is never missing from the tab.
GUIDE_ORDER = ["getting-started", "examples", "authoring", "conversations", "playbooks",
               "child-runs", "background-tasks", "jobs", "triggers", "schedule-once",
               "run-gates", "lanes-tags", "patterns", "rules-permissions", "curated-rules",
               "rule-assists",
               "reminders", "items", "messages", "status-pages", "run-analytics", "search",
               "notifications", "sandboxing", "admin", "endpoints", "model-gateway",
               "decision-models",
               "oauth-connections", "remote-machines", "browser-sessions", "desktop-sessions",
               "darknet", "usenet",
               "output-compression", "revise-recipe", "playground",
               "prompt-anatomy", "architecture", "contracts", "testing", "designs", "limits"]


def docs_out_dir() -> Path:
    """Where the generated guides live."""
    return expand(os.environ.get("RSCHED_DOCS_DIR") or "~/.cache/routine-scheduler/docs")


def source_stamp(source_repo: Path) -> str:
    """What the output was built from: the version and the newest guide's mtime. Not git's HEAD, so
    an uncommitted edit rebuilds too.
    """
    newest = max((int(p.stat().st_mtime) for p in source_repo.glob("docs/*.md")), default=0)
    return f"{__version__}:{newest}"


def guide_title(text: str, slug: str) -> str:
    """A guide's display title = its first markdown heading (fallback: the file's slug)."""
    m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return m.group(1).strip() if m else slug


def render_guide(text: str, title: str) -> str:
    """One guide as a self-contained HTML page."""
    body = markdown2.markdown(
        text, extras=["fenced-code-blocks", "tables", "header-ids", "strike"])
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(title)}</title><link rel="icon" href="{FAVICON}">'
            f"<style>{GUIDE_CSS}</style><script>{THEME_SCRIPT}</script>"
            f"</head><body>{body}</body></html>")


def build_docs(source_repo: Path, out: Path, *, force: bool = False) -> bool:
    """Generate the guides into `out`; False when they are current already. The stamp is written
    LAST, so a build that failed is retried at the next boot.
    """
    stamp = source_stamp(source_repo)
    marker = out / STAMP_FILE
    if not force and marker.is_file() and marker.read_text(encoding="utf-8") == stamp:
        return False
    out.mkdir(parents=True, exist_ok=True)

    index = []
    order = {slug: n for n, slug in enumerate(GUIDE_ORDER)}
    docs_md = sorted((source_repo / "docs").glob("*.md"),
                     key=lambda p: (order.get(p.stem, len(order)), p.stem))
    for md in docs_md:
        text = md.read_text(encoding="utf-8")
        title = guide_title(text, md.stem)
        atomic_write(out / "guides" / f"{md.stem}.html", render_guide(text, title))
        index.append({"slug": md.stem, "title": title})

    atomic_write_json(out / "index.json", {"version": __version__, "stamp": stamp,
                                           "guides": index})
    atomic_write(marker, stamp)
    return True


def ensure_docs(source_repo: Path) -> None:
    """Build if stale. Never raises: the Help tab must not take the daemon down. Skipped under
    RSCHED_SKIP_DOCS_BUILD, which spares a test app a build it cannot cancel.
    """
    if os.environ.get("RSCHED_SKIP_DOCS_BUILD"):
        return
    try:
        if build_docs(source_repo, docs_out_dir()):
            log.info("docs: rebuilt into %s", docs_out_dir())
    except Exception as exc:
        log.warning("docs build failed (Help tab shows last good build): %s", exc)
