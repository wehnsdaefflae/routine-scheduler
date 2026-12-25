// The artifact panel of a conversation or a routine: every file in its deliverable dirs, newest first,
// with a viewer below. A file written again under the same name is the same artifact, updated in place.

import { artifactBody, artifactIcon } from "/static/components/files/artifact-body.js";
import { newTabHref } from "/static/components/files/blob-tab.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { api, apiBlobUrl } from "/static/data/api.js";
import { relTime } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el, emptyState, toastError } from "/static/lib/util.js";

// The deliverable dirs, as web/files/artifacts.py ARTIFACT_DIRS lists them.
const DELIVERABLE = /(?:^|\/)(?:artifacts|reports|output)\//;

// A burst of writes — a transcript replayed on opening a view — costs one list read.
const POKE_MS = 1500;

/** Is a write to `path` a row of this panel? */
export const isDeliverable = (path) => DELIVERABLE.test(String(path || ""));

const kilobytes = (size) => `${(size / 1024).toFixed(size > 10240 ? 0 : 1)}kB`;

/** The panel in `container`. `base` names the API family `slug` belongs to: "conversations" or
 *  "routines". `refresh()` re-reads the list and the open file, `poke()` does so once per burst,
 *  `openPath(path)` opens one artifact for a link outside the panel, `destroy()` frees its object
 *  URLs. */
export function createArtifacts(container, { slug, base = "conversations" }) {
  const listBox = el("div", { class: "art-list" });
  const viewer = createViewer((path) => (base === "routines"
    ? `/api/routines/${slug}/artifact?path=${encodeURIComponent(path)}`
    : `/api/conversations/${slug}/file?path=${encodeURIComponent(path)}`), renderList);
  container.append(listBox, viewer.node);
  let items = [];
  let asked = 0, painted = 0;   // list reads by number: an older one landing late paints nothing
  let pokeTimer = null;

  function renderList() {
    // The list is redrawn whole, and a removed node takes keyboard focus with it: the focused
    // control is found again by its row's path and its own class.
    const had = listBox.contains(document.activeElement) ? document.activeElement : null;
    const place = had && { path: had.closest(".art-row")?.dataset.path, cls: had.classList[0] };
    listBox.replaceChildren(...(items.length ? items.map(row)
      : [emptyState("⬡", "No artifacts yet",
          "Deliverables a run writes to artifacts/, reports/ or output/ appear here.")]));
    if (place) {
      [...listBox.children].find((r) => r.dataset.path === place.path)
        ?.querySelector(`.${place.cls}`)?.focus({ preventScroll: true });
    }
  }

  // The time is on the row, not in a tooltip: an artifact is rewritten in place across turns, and
  // which version this is must show. Open and delete are SIBLINGS, never one button in the other.
  function row(item) {
    const size = kilobytes(item.size);
    return el("div", { class: `art-row${viewer.path() === item.path ? " on" : ""}`,
                       "data-path": item.path },
      el("button", { type: "button", class: "art-item", onclick: () => viewer.open(item),
                     title: `${item.name} · ${size}` },
        el("span", { class: "art-ico" }, artifactIcon(item.name)),
        el("span", { class: "art-name" }, item.name),
        el("span", { class: "art-time faint small" }, relTime(new Date(item.mtime * 1000))),
        el("span", { class: "faint small", style: "flex:none" }, size)),
      el("button", { type: "button", class: "art-del", title: `delete ${item.name}`,
                     "aria-label": `delete ${item.name}`, onclick: () => remove(item) }, "🗑"));
  }

  async function remove(item) {
    if (!(await confirmDialog(`Delete artifact ${item.name}? The file is removed for good.`,
                              { confirmLabel: "delete" }))) return;
    try {
      await api(`/api/${base}/${slug}/artifacts?path=${encodeURIComponent(item.path)}`,
                { method: "DELETE" });
      if (viewer.path() === item.path) viewer.close();
      await refresh();
    } catch (err) {
      toastError(`could not delete: ${err.message}`);
    }
  }

  async function refresh() {
    const mine = ++asked;
    let listed;
    try { listed = await api(`/api/${base}/${slug}/artifacts`); }
    catch (err) {
      // a failed FIRST read must not look like "no artifacts"; a later one keeps the list
      if (!painted) listBox.replaceChildren(
        el("div", { class: "faint small" }, `artifacts unavailable — ${err.message}`));
      return;
    }
    if (mine < painted) return;
    painted = mine;
    items = listed;
    renderList();
    const shown = items.find((i) => i.path === viewer.path());
    if (shown) viewer.open(shown);   // it may have been rewritten
  }

  refresh();
  return {
    refresh,
    /** The file may land in the same moment as the message naming it, so a path not listed yet is
     *  looked for once more after a read. */
    async openPath(path) {
      const find = () => items.find((i) => i.path === path);
      if (!find()) await refresh();
      const item = find();
      if (item) viewer.open(item);
      else toastError(`${path} is not in this conversation's artifacts`);
    },
    poke() {
      if (pokeTimer) return;
      pokeTimer = setTimeout(() => {
        pokeTimer = null;
        if (listBox.isConnected) refresh();
      }, POKE_MS);
    },
    destroy() { viewer.destroy(); },
  };
}

/** The viewer: one file at a time, fetched from `fileUrl(path)`. `onChange()` follows every change of
 *  which file is open. Only the newest open may paint or keep its object URL; closing supersedes one
 *  too. */
function createViewer(fileUrl, onChange) {
  const node = el("div", { class: "art-viewer", hidden: true });
  const opens = newestRead();
  let openPath = null;
  let release = () => {};   // frees the shown file's object URLs

  function drop() {
    release();
    release = () => {};
  }

  function close() {
    opens.begin();
    drop();
    node.hidden = true;
    node.replaceChildren();   // a playing <audio>/<video> stops with its viewer
    openPath = null;
  }

  async function open(item) {
    const isNewest = opens.begin();
    drop();
    openPath = item.path;
    onChange();
    node.hidden = false;
    node.replaceChildren(el("div", { class: "faint small" }, "loading…"));
    try {
      const { url, type } = await apiBlobUrl(fileUrl(item.path));
      if (!isNewest()) { URL.revokeObjectURL(url); return; }
      const tab = newTabHref(url, type, item.name);
      release = () => { URL.revokeObjectURL(url); tab.revoke(); };
      const body = await artifactBody(item, url);
      if (!isNewest()) return;   // whoever superseded this open released its URLs
      node.replaceChildren(
        el("div", { class: "art-viewer-head" },
          el("span", { class: "art-name", title: item.path }, item.name),
          el("a", { class: "btn small", href: tab.href, target: "_blank",
                    title: "open full-size in a new tab" }, "⧉ open"),
          el("a", { class: "btn small", href: url, download: item.name }, "⭳ download"),
          el("button", { class: "btn small", title: "close the viewer",
                         onclick: () => { close(); onChange(); } }, "×")),
        body);
    } catch (err) {
      if (!isNewest()) return;
      node.replaceChildren(el("div", { class: "faint" }, `could not load: ${err.message}`));
    }
  }

  return { node, open, close, path: () => openPath,
           destroy() { opens.dispose(); drop(); } };
}
