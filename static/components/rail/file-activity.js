// The run's file activity — which files were read / written / edited, per-path counts
// derived server-side from the transcript (/api/runs/…/files: observation events, so
// subruns and user slash commands count too). The transcript shows every touch in
// order; this rail card answers "what did this run touch" at a glance, rows in
// first-touched order. poke() coalesces a live burst of file observations into one
// refetch, so the live tail can call it per event without hammering the endpoint.

import { api, apiBlobUrl } from "/static/data/api.js";
import { newTabHref } from "/static/components/files/blob-tab.js";
import { el } from "/static/lib/util.js";

function opsLine(f) {
  const ops = [];
  if (f.reads) ops.push(f.reads > 1 ? `read ×${f.reads}` : "read");
  if (f.writes) ops.push(f.writes > 1 ? `wrote ×${f.writes}` : "wrote");
  if (f.edits) ops.push(f.edits > 1 ? `edit ×${f.edits}` : "edit");
  if (f.errors) ops.push(`✕${f.errors}`);
  return ops.join(" · ");
}

export function createFileActivity(container, { url }) {
  const box = el("div", { class: "filelist" });
  container.append(box);
  let timer = null;
  // /api/runs/<id>/files → /api/runs/<id>/file?path=… — one row's bytes, same auth
  const fileBase = url.replace(/\/files$/, "/file");

  // Fetch one row's file with the auth header and hand it to the browser as a blob —
  // view in a new tab (sandboxed unless the type cannot carry script: blob-tab.js) or
  // download. A non-servable row has no button at all since D172 (see paint), so this
  // inline failure is now only for a file that disappeared between the paint and the
  // click — still reported where the click happened, never as a dead new tab.
  async function grab(path, ops, download) {
    try {
      const { url: burl, type } = await apiBlobUrl(`${fileBase}?path=${encodeURIComponent(path)}`);
      const name = path.split("/").pop();
      const tab = download ? null : newTabHref(burl, type, name);
      const a = el("a", download ? { href: burl, download: name }
                                 : { href: tab.href, target: "_blank" });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => { URL.revokeObjectURL(burl); tab?.revoke(); }, 60_000);
    } catch (err) {
      const prev = ops.textContent;
      ops.textContent = err.status === 400 ? "outside served scope" : "unavailable";
      setTimeout(() => { ops.textContent = prev; }, 4000);
    }
  }

  function paint(files, history) {
    box.replaceChildren();
    if (!files.length && !history.length) {
      box.append(el("div", { class: "faint small" }, "no files read or written"));
      return;
    }
    for (const f of files) {
      const detail = [f.path, opsLine(f),
                      f.bytes ? `${f.bytes} bytes written` : "",
                      f.sub ? "touched in a subrun" : ""].filter(Boolean).join("\n");
      // LRM sentinels: the path renders rtl so long paths truncate LEFT (the filename
      // end is the informative part); the marks keep leading/trailing slashes in place.
      box.append(el("div", { class: `file-row${f.errors ? " err" : ""}`, title: detail },
        el("span", { class: "file-path" }, "\u200e" + (f.sub ? "↳ " : "") + f.path + "\u200e"),
        el("span", { class: "file-ops" }, opsLine(f))));
      const row = box.lastChild;
      const ops = row.querySelector(".file-ops");
      // D172: NO click for a row the server will not serve. `servable` is decided by the
      // same predicate the file route enforces (web/files/servable.py), so the card never offers
      // a button that answers 400 — which is what it used to do for every path a run read
      // from a granted fs root. `null` is a row on a network share whose verdict a background
      // check has not kept yet (web/files/card.py): unknown is never offered as servable.
      if (f.servable === null) {
        row.append(el("span", { class: "file-act faint",
                                title: "on a network share — checking whether the console "
                                     + "can serve it" }, "…"));
      } else if (f.servable !== true) {
        row.classList.add("unservable");
        row.title = `${detail}\n\nnot served: outside the run, its routine directory and `
                  + `the routine's granted read roots`;
        row.append(el("span", { class: "file-act faint",
                                title: "the console does not serve this path" }, "—"));
      } else {
        row.append(
          el("button", { class: "file-act", title: "open in a new tab",
                         onclick: () => grab(f.path, ops, false) }, "⧉"),
          el("button", { class: "file-act", title: "download",
                         onclick: () => grab(f.path, ops, true) }, "⭳"));
      }
    }
    if (history.length) {
      // the context the model no longer carries verbatim -- compaction's archive files,
      // one per pass; servable like any files-card row (user order 2026-08-12)
      box.append(el("div", { class: "rail-sub faint small" }, "compacted history"));
      for (const name of history) {
        const hops = el("span", { class: "file-ops" }, "archived");
        box.append(el("div", { class: "file-row hist",
                              title: `history/${name} - context archived by compaction` },
          el("span", { class: "file-path" }, "↷ " + name), hops,
          el("button", { class: "file-act", title: "open in a new tab",
                         onclick: () => grab(`history/${name}`, hops, false) }, "⧉"),
          el("button", { class: "file-act", title: "download",
                         onclick: () => grab(`history/${name}`, hops, true) }, "⭳")));
      }
    }
  }

  let loadedOnce = false;
  // While the server is still checking rows on a network share (`pending`), fetch again —
  // sooner at first, then backing off — and stop once the card is gone or nothing is pending.
  let pendingTimer = null;
  let pendingWait = 2000;
  async function refresh() {
    try {
      const d = await api(url);
      paint(d.files || [], d.history || []);
      loadedOnce = true;
      clearTimeout(pendingTimer);
      pendingTimer = null;
      if (d.pending && box.isConnected) {
        pendingTimer = setTimeout(() => { pendingTimer = null; if (box.isConnected) refresh(); },
                                  pendingWait);
        pendingWait = Math.min(pendingWait * 1.5, 15_000);
      } else {
        pendingWait = 2000;
      }
    }
    catch (err) {
      // decoration on refresh (keep the last render) — but a FIRST load failing
      // must not read as "no file activity"
      if (!loadedOnce) box.replaceChildren(
        el("div", { class: "faint small" }, `file activity unavailable — ${err.message}`));
    }
  }

  refresh();
  return {
    refresh,
    poke() {  // live tail: many file observations arrive in bursts — one refetch per lull
      if (timer) return;
      // …and none once the card is gone: a view left inside the lull is torn down, and its
      // refetch would be a request for a card nobody can see
      timer = setTimeout(() => { timer = null; if (box.isConnected) refresh(); }, 1500);
    },
  };
}
