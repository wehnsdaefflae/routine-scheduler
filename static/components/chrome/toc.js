// "On this page": the page's <h2> sections in the navigation rail, between the destinations and the
// rail's foot — a click scrolls there, and the section being read is lit. Where the rail is too
// narrow for words, base.css hides the index.

import { openFolds } from "/static/lib/landing.js";
import { asButton, el } from "/static/lib/util.js";

/** The part of the page to index, or null: a view with a page-level rail of its own gets no second
 *  one, and a tabbed page is indexed by its `data-toc` pane alone. */
function indexedScope(box) {
  if (box.querySelector(".run-rail")) return null;
  const panes = [...box.querySelectorAll("[data-tab-pane]")];
  return (panes.length ? panes.find((p) => "toc" in p.dataset) : box) || null;
}

function slugOf(title) {
  return title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "section";
}

/** The index entry of one heading, which gets an id if it has none. The link has no href — a hash
 *  would hand the destination to the console's router — so it is given a button's keyboard. */
function entry(heading, i) {
  const title = heading.textContent.trim();
  if (!heading.id) heading.id = `toc-${slugOf(title)}-${i}`;
  const jump = (e) => {
    e?.preventDefault();
    openFolds(heading);   // a section inside a closed fold has no box to scroll to
    heading.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  return el("a", { class: "toc-link", title, "data-toc-for": heading.id, onclick: jump,
                   ...asButton(jump) }, title);
}

/** Light the entry of the section in view, the first one until a section has been. */
function followReading(heads, links) {
  links[0].classList.add("on");
  const linkOf = new Map(heads.map((h, i) => [h, links[i]]));
  const seen = new IntersectionObserver((entries) => {
    for (const { isIntersecting, target } of entries) {
      if (!isIntersecting) continue;
      links.forEach((a) => a.classList.remove("on"));
      linkOf.get(target).classList.add("on");
    }
  }, { rootMargin: "-80px 0px -70% 0px", threshold: 0 });
  heads.forEach((h) => seen.observe(h));
  return seen;
}

/** Index the view rendered into `box`. Returns the teardown, or null where fewer than two sections
 *  leave nothing to index. The index shows only while the pane it indexes does. */
export function mountToc(box) {
  const scope = indexedScope(box);
  const heads = [...(scope?.querySelectorAll("h2") || [])].filter((h) => h.textContent.trim());
  if (heads.length < 2) return null;

  const links = heads.map(entry);
  const nav = el("nav", { class: "side-toc", "aria-label": "on this page" },
    el("div", { class: "side-toc-cap" }, "On this page"), links);
  const rail = document.querySelector(".topbar");
  rail.insertBefore(nav, rail.querySelector(".rail-foot"));

  const sync = () => { nav.hidden = scope.hidden; };
  const paneWatch = new MutationObserver(sync);
  paneWatch.observe(scope, { attributes: true, attributeFilter: ["hidden"] });
  sync();
  const reading = followReading(heads, links);
  return () => { reading.disconnect(); paneWatch.disconnect(); nav.remove(); };
}
