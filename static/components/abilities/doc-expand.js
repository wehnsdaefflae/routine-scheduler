// "Full description": a library doc's whole prose, the text the run itself reads, one click under the
// row that names it. Fetched on the first open.

import { el } from "/static/lib/util.js";
import { api } from "/static/data/api.js";
import { md } from "/static/lib/md.js";

const withoutFrontmatter = (text) => text.replace(/^---\n[\s\S]*?\n---\n?/, "");

/** The expander of one library doc (`kind` is "permissions" or "rules") as `{btn, body}`: the caller
 *  places the button in its row and the body under it. The button swallows its click, so a <label>
 *  around it never flips its checkbox. */
export function docExpander(kind, slug) {
  const body = el("div", { class: "doc-expand-body", hidden: "" });
  const btn = el("button", { class: "doc-expand-btn", type: "button", "aria-expanded": "false" },
    "▸ full description");
  let loaded = false;

  async function load() {
    loaded = true;
    body.textContent = "loading…";
    try {
      const doc = await api(`/api/library/${kind}/${slug}`);
      body.replaceChildren(md(withoutFrontmatter(doc.content || "")));
    } catch (err) {
      loaded = false;                            // a failed read is not the doc: the next open asks again
      body.textContent = `could not load ${kind}/${slug}: ${err?.message || err}`;
    }
  }
  btn.onclick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    const open = body.hidden;
    body.hidden = !open;
    btn.textContent = `${open ? "▾" : "▸"} full description`;
    btn.setAttribute("aria-expanded", String(open));
    if (open && !loaded) load();
  };
  return { btn, body };
}
