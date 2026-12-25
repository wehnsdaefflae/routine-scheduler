"""The util catalog as the prompt's INDEX of the library — names, grouped by category.

NAMES ONLY: a util's summary and exact usage are one call away (`util name=search`,
`util name=list`), so the composed prompt never pays for them and never serves stale usage.
A reserved util keeps its annotation, since that is what a run cannot learn from the name.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable

from rsched.permissions.grantpolicy import GrantPolicy

#: The controlled category vocabulary: a util is filed under the FIRST entry whose keyword set
#: intersects its freeform `tags:`. Order resolves collisions — Connectors and the
#: scheduler/logs group sit above Health so a connector tagged `health` or a daemon "health"
#: util does not land under "Health, fitness & body".
_UTIL_CATEGORIES: tuple[tuple[str, frozenset[str]], ...] = (
    ("Jobs & freelance", frozenset({"jobs", "freelance", "procurement", "clera"})),
    ("Newsletter & digest", frozenset({"newsletter", "digest", "voting", "feedback"})),
    ("Connectors & accounts",
     frozenset({"oauth", "oauth2", "connector", "notion", "calendar", "proemion", "mcp"})),
    ("Scheduler, runs, logs & audit",
     frozenset({"meta", "audit", "runs", "transcript", "triage", "stats", "self-management",
                "tokens", "measurement", "lint", "rsched", "daemon", "discovery", "scheduling",
                "logs", "monitoring", "ops", "diagnostics", "sandbox"})),
    ("Health, fitness & body",
     frozenset({"health", "fitness", "weight", "weight-loss", "body-composition", "food",
                "gps", "coaching", "sleep", "google-fit"})),
    ("Vision, media & photos",
     frozenset({"vision", "multimodal", "photos", "audio", "transcription", "immich",
                "calories", "image"})),
    ("Email & messaging",
     frozenset({"email", "inbox", "communication", "chat", "notification", "imap", "smtp",
                "usenet", "nntp"})),
    ("Documents & PDF", frozenset({"pdf", "documents", "latex", "spreadsheet"})),
    ("Files & transfer",
     frozenset({"files", "file-transfer", "editing", "listing", "ftp", "download", "backup"})),
    ("Code & development",
     frozenset({"code", "git", "dev", "ast", "refactor", "syntax", "grep", "repo", "map"})),
    ("Web, browser & scraping",
     frozenset({"web", "browser", "scraping", "captcha", "http", "links", "stealth", "tor",
                "darknet", "publish", "storage"})),
    ("AI models & text",
     frozenset({"llm", "ai", "models", "ai-models", "uncensored", "inference", "nanogpt",
                "featherless", "detection", "text"})),
    ("Data & formats", frozenset({"json", "schema", "validation", "data", "html", "static-site"})),
    ("System, remote & seedbox",
     frozenset({"system", "ssh", "remote", "machines", "gpu",
                "seedbox", "rtorrent", "rutorrent", "xmlrpc"})),
)
_UTIL_CATEGORY_OTHER = "Other"


def util_category(tags: Iterable[object] | None) -> str:
    """The category a util with these tags is filed under, "Other" when no entry claims it."""
    tagset = {str(t).strip().lower() for t in (tags or [])}
    for label, keys in _UTIL_CATEGORIES:
        if tagset & keys:
            return label
    return _UTIL_CATEGORY_OTHER


#: Utils that exist for a TEXT-ONLY run, with the note a multimodal run is shown beside them —
#: said BEFORE the call, where it costs no turn. Keyed by util name, so the note travels with
#: the util.
_FOR_TEXT_ONLY_RUNS: dict[str, str] = {
    "vision": "  [for a text-only run — THIS run's model is multimodal: use "
              "`view_image path=…`, which needs no secret and no upload]",
}


def util_catalog_block(utils: list[dict], kinds: Collection[str], g: GrantPolicy | None, *,
                       multimodal: bool = False) -> str:
    """The catalog section: one labelled group per category in vocabulary order, "Other" last.

    The header names the route to what each util DOES, or a catalog of bare names would teach a
    run that the library is smaller than it is.
    """
    if not utils:
        return "Global utils: (none in the library yet)."
    buckets: dict[str, list[str]] = {}
    for u in utils:
        name = u["name"]
        note = _FOR_TEXT_ONLY_RUNS.get(name, "") if multimodal else ""
        if g is not None and name in g.gated_verbs and name not in g.utils:
            verbs = sorted(v for v in g.gated_verbs[name] if f"{name}:{v}" not in g.utils)
            if verbs:
                note = f"  [{', '.join(verbs)} reserved — not granted to this routine]"
        if g is not None and name in g.gated_utils and name not in g.utils:
            # A deny-forever tombstone is a settled decision; merely-not-granted is requestable.
            note = ("  [reserved — declined by the user]"
                    if f"util:{name}" in g.denied
                    else "  [reserved — not granted to this routine]")
        buckets.setdefault(util_category(u.get("tags")), []).append(f"- {name}{note}")
    order = [label for label, _ in _UTIL_CATEGORIES] + [_UTIL_CATEGORY_OTHER]
    group_blocks = [f"### {label} ({len(buckets[label])})\n" + "\n".join(sorted(buckets[label]))
                    for label in order if buckets.get(label)]
    header = (f'Global utils ({len(utils)} — NAMES ONLY, grouped by category; run '
              '`util name=search args=["<what you need>"]` to find the one for a need and read '
              'what it does, or `util name=list args=["<name>"]` for one util\'s summary and '
              'exact usage before calling it):'
              if "util" in kinds else
              f"Global utils ({len(utils)} — NAMES ONLY, grouped by category — this workflow "
              "cannot CALL utils; the list tells you what a routine can be built to do, and "
              "what each one does is in the library):")
    return header + "\n" + "\n\n".join(group_blocks)
