// Help: the repository's hand-written guides (docs/*.md), rebuilt at daemon boot whenever they
// changed (web/system/guides.py) and served as static, self-contained pages under /docs. A page is embedded in
// an iframe: each is a complete HTML document, so the SPA's no-HTML-injection invariant holds.
//
// The list is an INDEX COLUMN, not a chip row. There are three dozen guides; as chips they
// wrapped into a five-line wall above the reading frame, with no order a reader could see and
// the frame pushed off the first screen. The column keeps the server's reading order
// (guides.GUIDE_ORDER — orientation, then worked examples, then the contract docs, then
// everything else alphabetically), so the order is defined in ONE place and this view does not
// carry a second copy of it.

import { api } from "/static/data/api.js";
import { navigate } from "/static/lib/router.js";
import { el } from "/static/lib/util.js";

export async function render(view, sub, query = {}) {
  // The running release lives here (and on the daemon lamp's tooltip), not on every page's rail.
  const release = el("div", { class: "sub" });
  api("/api/status").then((s) => {
    if (s?.version) release.textContent = `rsched ${s.version}${s.build ? `, build ${s.build}` : ""}`;
  }).catch(() => {});
  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("h1", {}, "Help"), release)));

  let index = null;
  let fetchError = "";   // a network/server failure is NOT "still being generated"
  try {
    const resp = await fetch("/docs/index.json");
    if (resp.ok) index = await resp.json();
    else if (resp.status !== 404) fetchError = `the server answered ${resp.status}`;
  } catch (err) { fetchError = err.message || "the request failed"; }
  if (!index || !Array.isArray(index.guides)) {
    view.append(el("div", { class: "empty" },
      el("div", { class: "t" }, fetchError
        ? "documentation could not be loaded" : "documentation is still being generated"),
      el("div", { class: "d" }, fetchError
        ? `${fetchError} — check the daemon log, then reload`
        : "the daemon builds it in the background at boot (a few seconds) — reload shortly")));
    return;
  }

  // NO GUIDES is not a state to pass over in silence. The guides are the repository's own
  // docs/*.md, read from beside the source the daemon runs, so an empty set is a SOURCE-ROOT
  // problem and the page says where to look at it.
  if (!index.guides.length) {
    view.append(el("div", { class: "panel warn", "data-no-guides": "" },
      el("strong", {}, "No written guides are published"),
      el("div", { class: "set-desc muted small mt" },
        "The daemon builds them from the ", el("code", {}, "docs/"), " directory beside the "
        + "source it is running — and found none. Check the source root in ",
        el("a", { href: "#/settings?section=source" }, "Settings → Source"),
        ": it must be the repository itself, not its ", el("code", {}, "src/"), " directory.")));
    return;
  }

  const pages = index.guides.map((g) => [g.slug, g.title]);
  const current = pages.some(([slug]) => slug === sub) ? sub : pages[0][0];

  // A REAL href, so a guide opens in a new tab like any other link; the router turns a plain
  // click into a re-render of this view with the new sub-path.
  const entry = ([slug, title]) => el("a", {
    class: `help-entry${slug === current ? " on" : ""}`, href: `#/help/${slug}`,
    title, onclick: (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
      e.preventDefault();
      navigate(`#/help/${slug}`);
    } }, title);
  view.append(el("div", { class: "help-layout" },
    el("nav", { class: "help-index" },
      el("div", { class: "help-index-cap" }, "guides"),
      ...pages.map(entry)),
    el("div", { class: "help-main" },
      // The generated page is read INSIDE the console's frame, so it takes the CONSOLE's theme
      // and not the machine's: `?theme=` stamps `data-theme` in the guide shell exactly as
      // index.html's pre-paint script does out here (guides.THEME_SCRIPT). Without it a
      // reader who chose light by hand got a dark rectangle inside a light shell, on the one
      // page whose job is explaining the console.
      el("iframe", { class: "help-frame", title: "documentation",
        src: `/docs/guides/${current}.html`
           + `?theme=${document.documentElement.dataset.theme || "auto"}` }),
      el("div", { class: "faint small", style: "margin-top:6px" },
        `generated from the running source (v${index.version}) — ${pages.length} guide`
        + `${pages.length === 1 ? "" : "s"} from docs/*.md`))));
}
