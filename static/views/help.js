// Help: the repository's guides (docs/*.md), which the daemon renders at boot into self-contained
// pages under /docs (web/system/guides.py). A guide is a whole HTML document, so it is shown in an
// iframe; the index column keeps the order the server lists them in.

import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

export async function render(view, sub) {
  const release = el("div", { class: "sub" });
  api("/api/status").then((s) => {
    if (s?.version) release.textContent = `rsched ${s.version}${s.build ? `, build ${s.build}` : ""}`;
  }).catch(() => {});
  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("h1", {}, "Help"), release)));

  let index = null;
  let fetchError = "";   // only a 404 means "still being generated"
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

  // The guides are read from beside the source the daemon runs, so an empty set is a problem with
  // the source root.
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

  const entry = ([slug, title]) => el("a", {
    class: `help-entry${slug === current ? " on" : ""}`, href: `#/help/${slug}`, title }, title);
  view.append(el("div", { class: "help-layout" },
    el("nav", { class: "help-index" },
      el("div", { class: "help-index-cap" }, "guides"),
      ...pages.map(entry)),
    el("div", { class: "help-main" },
      // `theme` makes the page follow the console's theme rather than the machine's
      el("iframe", { class: "help-frame", title: "documentation",
        src: `/docs/guides/${current}.html`
           + `?theme=${document.documentElement.dataset.theme || "auto"}` }),
      el("div", { class: "faint small", style: "margin-top:6px" },
        `generated from the running source (v${index.version}) — `
        + `${plural(pages.length, "guide")} from docs/*.md`))));
}
