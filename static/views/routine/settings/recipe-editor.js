// The recipe editor: the tree of the routine's OWN workflow files beside the one that is open, with
// a preview and a save that takes effect at once.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { md } from "/static/lib/md.js";
import { setQuery } from "/static/lib/router.js";
import { act, el, toastError } from "/static/lib/util.js";
import { recipeNav } from "/static/views/routine/settings/recipe-nav.js";

/** Fill the two columns; `initialFile` is a file the URL names. Returns the teardown: a read that
 *  lands after it neither paints nor rewrites the URL, which is another page's by then. */
export function mountRecipe(navCol, editorCol, slug, initialFile) {
  const treeReads = newestRead(), fileReads = newestRead();
  let tree = null;
  let currentFile = initialFile || "";

  const paintNav = () => {
    if (tree) navCol.replaceChildren(recipeNav(tree, (path, heading) => openFile(path, { heading }), currentFile));
  };

  /** Read the tree; false when it could not be read, and the last one then stays. */
  async function loadTree() {
    const isNewest = treeReads.begin();
    try {
      const next = await api(`/api/routines/${slug}/recipe`);
      if (isNewest()) { tree = next; paintNav(); }
    } catch (err) {
      if (isNewest() && !tree) {
        navCol.replaceChildren(el("div", { class: "muted" }, `couldn't load recipe: ${err.message}`));
      }
      return false;
    }
    return isNewest();
  }

  /** Open a file. The NEWEST pick owns the pane: a slower read of an earlier one would put its text
   *  under a tree that highlights another file. */
  async function openFile(path, { heading = "", fromUrl = false } = {}) {
    const isNewest = fileReads.begin();
    currentFile = path;
    paintNav();
    let file;
    try { file = await api(`/api/routines/${slug}/file?path=${encodeURIComponent(path)}`); }
    catch (err) { if (isNewest()) toastError(err); return; }
    if (!isNewest()) return;
    editorCol.replaceChildren(filePane(slug, path, file.content || "", { heading, onSaved: loadTree }));
    if (fromUrl) return;
    setQuery({ file: path });
    editorCol.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  loadTree().then((loaded) => { if (loaded && currentFile) openFile(currentFile, { fromUrl: true }); });
  return () => { treeReads.dispose(); fileReads.dispose(); };
}

/** One file, to edit or preview; `onSaved` runs after a save, which may have changed its headings. */
function filePane(slug, path, content, { heading, onSaved }) {
  const area = el("textarea", { class: "code recipe-ta" }, content);
  const preview = el("div", { class: "prose recipe-preview", style: "display:none" });
  const editBtn = el("button", { class: "btn small primary", onclick: () => show(false) }, "edit");
  const previewBtn = el("button", { class: "btn small", onclick: () => show(true) }, "preview");
  const saveBtn = el("button", { class: "btn primary", onclick: save }, "save");

  function show(previewing) {
    if (previewing) preview.replaceChildren(md(area.value));
    preview.style.display = previewing ? "" : "none";
    area.style.display = previewing ? "none" : "";
    editBtn.classList.toggle("primary", !previewing);
    previewBtn.classList.toggle("primary", previewing);
  }

  async function save() {
    const saved = await act(saveBtn, () => api(`/api/routines/${slug}/file`,
      { method: "PUT", body: { path, content: area.value } }), `${path} saved`);
    if (saved !== undefined) onSaved();
  }

  if (heading) requestAnimationFrame(() => scrollToHeading(area, heading));
  return el("div", {},
    el("div", { class: "row spread", style: "margin-bottom:8px" },
      el("span", { class: "ref-tag" }, path),
      el("div", { class: "row" }, editBtn, previewBtn)),
    area, preview,
    el("div", { class: "row mt" }, saveBtn));
}

/** Put the cursor on `heading` and scroll the textarea to it. The tree names a heading without its
 *  backticks. */
function scrollToHeading(area, heading) {
  const lines = area.value.split("\n");
  const at = lines.findIndex((line) => /^#{1,4}\s/.test(line)
    && line.replace(/^#{1,4}\s+/, "").replace(/`/g, "").trim() === heading.trim());
  if (at < 0) return;
  const offset = lines.slice(0, at).reduce((n, line) => n + line.length + 1, 0);
  area.focus();
  area.setSelectionRange(offset, offset);
  const lineHeight = parseFloat(getComputedStyle(area).lineHeight) || 18;
  area.scrollTop = Math.max(0, (at - 1) * lineHeight);
}
