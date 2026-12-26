"""What a console module calls it has imported, a live stream is built in one place, and an export
somebody imports is the only kind there is (static_export_ratchet.json holds the rest)."""
import re
from pathlib import Path

import pytest

import static_exports

STATIC = Path(__file__).resolve().parents[2] / "static"
MD_MODULE = "/static/lib/md.js"
#: `components/ui/prose.js` is console prose: the same `md`/`mdInline` with every item id in them
#: linked to its item. It PROVIDES both names, so importing them from there satisfies this
#: invariant exactly as importing them from `md.js` does — what the check exists to catch is a
#: call to a name the module never imported, which is a ReferenceError the moment it renders,
#: and that is about whether a BINDING exists rather than about which module supplied it.
PROSE_MODULE = "/static/components/ui/prose.js"
#: Which module each helper may come from. Only the two the prose module re-exports have a
#: second source; a call to `summaryLine` still has to reach `md.js`, where it is defined.
SOURCES = {
    "mdInline": (MD_MODULE, PROSE_MODULE),
    "md": (MD_MODULE, PROSE_MODULE),
    "clampedBody": ("/static/components/ui/clamped-body.js",),
    "summaryLine": (MD_MODULE,),
    "outcomeLine": (MD_MODULE,),
}
HELPERS = tuple(SOURCES)


def _js_files():
    # md.js itself DEFINES the helpers; every other module must import to use them. prose.js
    # defines its own `md`/`mdInline` wrappers around them, so it is exempt for those two the
    # same way — and the guard below pins that it really does import what it wraps.
    return sorted(p for p in STATIC.rglob("*.js") if p.name != "md.js")


def _imported_from(text: str, module: str) -> set[str]:
    names: set[str] = set()
    pattern = r'import\s*\{([^}]*)\}\s*from\s*"' + re.escape(module) + r'"'
    for m in re.finditer(pattern, text):
        for part in m.group(1).split(","):
            part = part.strip().split(" as ")[0].strip()
            if part:
                names.add(part)
    return names


def _without_comments(text: str) -> str:
    """The source with comment bodies blanked out, string literals left intact."""
    out, i, n = [], 0, len(text)
    quote = None                      # the string/template delimiter currently open
    while i < n:
        c, nxt = text[i], text[i + 1 : i + 2]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:          # an escape consumes the next char whole
                out.append(nxt)
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
            out.append(c)
        elif c == "/" and nxt == "/":
            while i < n and text[i] != "\n":      # blank to end of line, keep the newline
                out.append(" ")
                i += 1
            continue
        elif c == "/" and nxt == "*":
            while i < n and not (text[i] == "*" and text[i + 1 : i + 2] == "/"):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            out.append("  ")                     # the closing */
            i += 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _calls(text: str, name: str) -> bool:
    # `name(` not preceded by an identifier char or a dot (so `cmd(` / `foo.md(` don't match).
    return re.search(r"(?<![A-Za-z0-9_.])" + re.escape(name) + r"\s*\(", text) is not None


def test_md_helpers_are_imported_where_used():
    problems = []
    for path in _js_files():
        source = path.read_text(encoding="utf-8")
        text = _without_comments(source)
        served = f"/static/{path.relative_to(STATIC).as_posix()}"
        for name in HELPERS:
            if not _calls(text, name):
                continue
            # The module that DEFINES a name does not import it (md.js is excluded above;
            # prose.js defines its own md/mdInline around md.js's, which the next guard pins).
            if served in SOURCES[name]:
                continue
            sources = SOURCES[name]
            if any(name in _imported_from(text, module) for module in sources):
                continue
            rel = path.relative_to(STATIC.parent)
            problems.append(f"{rel}: calls {name}() but never imports it from "
                            f"{' or '.join(sources)}")
    assert not problems, "unimported md-helper usage (ReferenceError at runtime):\n" + "\n".join(problems)


def test_the_prose_module_really_wraps_the_renderer_it_stands_in_for():
    """`prose.js` is accepted as a source of `md`/`mdInline` above, so it has to BE one: it must
    import both from `md.js` and linkify what it returns, or the exemption would let a module
    satisfy the import check while rendering nothing."""
    text = _without_comments((STATIC / "components" / "ui" / "prose.js").read_text(encoding="utf-8"))
    from_md = _imported_from(text, MD_MODULE)
    assert {"md", "mdInline"} <= from_md, f"prose.js imports {from_md} from {MD_MODULE}"
    assert "linkifyKnownRefs" in _imported_from(text, "/static/components/ui/ref-links.js")


#: Which `data/` module defines each helper the instruments call.
DATA_HELPERS = {
    "openStreamCount": "/static/data/live-stream.js",    # the open-stream gauge
    "onRequestTiming": "/static/data/api.js",            # the request-latency hook
}


def test_api_stream_gauge_is_imported_where_used():
    """The open-stream gauge and the request-latency hook, whose callers are traces: an unimported
    name there is a ReferenceError in the one path nobody is looking at."""
    problems = []
    for path in _js_files():
        text = path.read_text(encoding="utf-8")
        for name, module in DATA_HELPERS.items():
            if f"/static/{path.relative_to(STATIC).as_posix()}" == module:
                continue
            if _calls(text, name) and name not in _imported_from(text, module):
                rel = path.relative_to(STATIC.parent)
                problems.append(f"{rel}: calls {name}() but never imports it from {module}")
    assert not problems, "unimported data-helper usage (ReferenceError at runtime):\n" + "\n".join(problems)


PANEL_MODULE = "/static/views/settings/panel.js"


def _panel_section_callbacks(text: str) -> list[tuple[int, str]]:
    """Every `panelSection(...)` render callback, as (offset, parameter-list)."""
    out = []
    for m in re.finditer(r"panelSection\s*\(", text):
        depth, i, n = 1, m.end(), len(text)
        start = i
        while i < n and depth:                      # walk to this call's closing paren
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
            i += 1
        call = text[start : i - 1]
        arrow = re.search(r"\(([^()]*)\)\s*=>", call)
        if arrow:
            out.append((m.start(), arrow.group(1)))
    return out


def test_a_settings_section_that_reloads_declares_the_reload_it_was_handed():
    """`panelSection` hands `reload` to its render callback as the THIRD argument, and a section
    that omits the parameter but calls `reload()` throws ReferenceError at runtime."""
    problems = []
    for path in _js_files():
        text = _without_comments(path.read_text(encoding="utf-8"))
        if "panelSection" not in text:
            continue
        for offset, params in _panel_section_callbacks(text):
            names = [p.strip() for p in params.split(",") if p.strip()]
            if "reload" in names:
                continue
            body = text[offset:]
            end = body.find("panelSection", 1)      # this section's slice of the module
            if _calls(body[: end if end > 0 else len(body)], "reload"):
                rel = path.relative_to(STATIC.parent)
                line = text[:offset].count("\n") + 1
                problems.append(f"{rel}:{line}: the panelSection callback ({params}) calls "
                                f"reload() but never declares it — panelSection passes it as "
                                f"the third argument ({PANEL_MODULE})")
    assert not problems, ("a settings section calls a reload it was never handed "
                          "(ReferenceError at runtime):\n" + "\n".join(problems))


#: Files allowed to build a WebSocket, each with the reason it is not a live stream.
SOCKETS_ELSEWHERE = {
    "data/live-stream.js": "liveStream() — every live stream, and the gauge that counts them",
    "components/screens/relay.js": "relayReachable() — a probe of a noVNC relay, closed on its first frame",
}


def test_every_live_stream_is_a_websocket_built_in_live_stream_js():
    """A browser holds about six HTTP connections per origin across all its tabs, and an
    EventSource keeps one for good: a few open tabs would block every request of the next. A
    WebSocket is not counted there (F606)."""
    offenders = []
    for path in _js_files():
        text = _without_comments(path.read_text(encoding="utf-8"))
        for ctor in ("new EventSource", "new WebSocket"):
            if ctor in text and (ctor == "new EventSource" or path.relative_to(STATIC).as_posix() not in SOCKETS_ELSEWHERE):
                line = text[: text.find(ctor)].count("\n") + 1
                offenders.append(f"{path.relative_to(STATIC.parent)}:{line} ({ctor})")
    assert not offenders, (
        "a live stream is built outside static/data/live-stream.js's liveStream(), or as an EventSource "
        "that would hold one of the ~6 per-origin HTTP connections: "
        + ", ".join(offenders))
    stream_js = _without_comments((STATIC / "data" / "live-stream.js").read_text(encoding="utf-8"))
    assert "new WebSocket" in stream_js and "openStreamCount" in stream_js


def test_a_helper_named_only_in_prose_is_not_a_call():
    """The check reads what the browser executes. A module that explains why it renders with
    one helper rather than the other names the other one, and that sentence is worth writing.
    """
    src = ('// md() is a superset of mdInline(), so nothing reads worse for it.\n'
           '/* mdInline() lives here too */\n'
           'import { md } from "/static/lib/md.js";\n'
           'const u = "https://example.test/a//b";\n'
           'export const go = () => md(u);\n')
    stripped = _without_comments(src)
    assert not _calls(stripped, "mdInline")          # prose is not a call
    assert _calls(stripped, "md")                    # the real call survives
    assert "https://example.test/a//b" in stripped   # a `//` inside a string is not a comment


# ---- an export no other static/ module imports, held shrink-only ---------------------------
# The symbol is NOT dead — it is used inside its own module — so the fix is dropping the
# `export` keyword. `static_exports` owns the scan and the `--update` that records a shrink; what
# each import form means for the claim is pinned below.


def _tree(tmp_path, files: dict[str, str]) -> Path:
    """A throwaway repo root with a `static/` tree — never a real module my siblings may edit."""
    for rel, text in files.items():
        path = tmp_path / "static" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_the_static_tree_is_within_the_unimported_export_ratchet():
    """The gate itself: the tree may lose unimported exports, never gain one."""
    assert static_exports.BASELINE_PATH.exists(), (
        f"{static_exports.BASELINE_PATH.name} is missing — restore it from git; it cannot be "
        f"regenerated from the tree, because that would baseline whatever is lonely today.")
    baseline = static_exports.load_baseline()
    found = static_exports.violations(static_exports.measure(), baseline)
    assert not found, (
        f"unimported static/ exports moved against the baseline "
        f"({sum(len(v) for v in baseline.values())} held), {len(found)} breach(es):\n  "
        + "\n  ".join(found))


def test_every_baseline_entry_names_a_module_in_the_governed_tree():
    """A path outside `static/` would be an entry no scan can ever clear."""
    stale = [rel for rel in static_exports.load_baseline()
             if not (STATIC.parent / rel).is_file() or not rel.startswith("static/")]
    assert stale == [], f"baseline entries outside the scanned tree: {stale}"


def test_a_new_unimported_export_reds_the_gate(tmp_path):
    """The rule's own power: an export nothing imports is NAMED, not merely counted."""
    root = _tree(tmp_path, {"a.js": "export const lonely = () => 2;\n"})
    measured = static_exports.measure(root)
    assert measured == {"static/a.js": ["lonely"]}
    found = static_exports.violations(measured, {})
    assert len(found) == 1
    assert "static/a.js → lonely is a NEW unimported export" in found[0]
    assert "Drop the `export` keyword" in found[0]
    assert static_exports.violations(measured, {"static/a.js": ["lonely"]}) == []


def test_an_imported_export_is_not_lonely(tmp_path):
    """A static `import { x } from` is the plain case — it must never red."""
    root = _tree(tmp_path, {
        "a.js": "export const used = () => 1;\n",
        "b.js": 'import { used } from "/static/a.js";\nconst go = () => used();\n',
    })
    assert static_exports.measure(root) == {}


def test_a_re_export_imports_the_symbol_it_forwards(tmp_path):
    """A barrel (`export { x } from`) is how a no-build app shares a symbol: following only
    `import` would call a legitimately shared export lonely while a live page renders it."""
    root = _tree(tmp_path, {
        "a.js": "export const shared = () => 1;\n",
        "barrel.js": 'export { shared } from "/static/a.js";\n',
    })
    assert static_exports.measure(root) == {}


def test_a_relative_specifier_resolves_the_same_as_a_served_path(tmp_path):
    root = _tree(tmp_path, {
        "deep/a.js": "export const used = () => 1;\n",
        "deep/b.js": 'import { used } from "./a.js";\nconst go = () => used();\n',
    })
    assert static_exports.measure(root) == {}


def test_a_namespace_or_dynamic_import_makes_its_target_opaque(tmp_path):
    """`import * as ns` reaches any export through the namespace and `import()` names none, so
    nothing about those modules' exports is provable — and nothing is claimed."""
    for importer in ('import * as ns from "/static/a.js";\nconst go = () => ns.lonely();\n',
                     'const go = () => import("/static/a.js");\n',
                     'import "/static/a.js";\n'):
        root = _tree(tmp_path, {"a.js": "export const lonely = () => 2;\n", "b.js": importer})
        assert static_exports.measure(root) == {}, importer


def test_a_symbol_mentioned_elsewhere_in_the_served_tree_is_discounted(tmp_path):
    """The claim is "no importer", not "unreachable code": a name in markup or in another
    module's prose may be reached by a route this scan cannot see."""
    root = _tree(tmp_path, {"a.js": "export const lonely = () => 2;\n",
                            "index.html": "<!-- the lonely chip -->\n"})
    assert static_exports.measure(root) == {}


def test_an_export_list_and_a_renaming_export_both_count_as_exports():
    names = static_exports.exported("const a = 1;\nexport { a as alias };\n"
                                    "export async function go() {}\nexport class K {}\n")
    assert names == {"alias", "go", "K"}


def test_a_shrink_must_be_recorded_and_the_updater_refuses_a_new_offender():
    baseline = {"static/a.js": ["gone", "held"]}
    found = static_exports.violations({"static/a.js": ["held"]}, baseline)
    assert len(found) == 1
    assert "no longer lonely" in found[0] and static_exports.UPDATE_COMMAND in found[0]
    assert static_exports.tightened({"static/a.js": ["held"]}, baseline) == {
        "static/a.js": ["held"]}
    assert static_exports.tightened({}, baseline) == {}
    with pytest.raises(static_exports.RatchetRefusedError, match="not to baseline"):
        static_exports.tightened({"static/a.js": ["held", "new"]}, baseline)
