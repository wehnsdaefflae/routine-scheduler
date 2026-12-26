// The rail's FILES card: which files a run read, wrote or edited, in first-touched order, with what
// was done to each and the way to open or save it. The server derives it from the transcript, child
// runs and a person's slash commands included (/api/runs/<id>/files).

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";
import { openFile } from "/static/components/files/blob-tab.js";

const POKE_MS = 1500;
const PENDING_MS = 2000;       // the first wait for verdicts still being checked, then longer
const PENDING_MAX_MS = 15_000;

function opsLine(f) {
  const times = (verb, n) => n && (n > 1 ? `${verb} ×${n}` : verb);
  return [times("read", f.reads), times("wrote", f.writes), times("edit", f.edits),
          f.errors && `✕${f.errors}`].filter(Boolean).join(" · ");
}

/** The two controls of a file the console serves; `said` is the node a failure is said in. */
function fileButtons(route, path, said) {
  const name = path.split("/").pop();
  return [
    el("button", { class: "file-act", title: "open in a new tab",
                   onclick: () => openFile(route, name, said) }, "⧉"),
    el("button", { class: "file-act", title: "download",
                   onclick: () => openFile(route, name, said, { download: true }) }, "⭳")];
}

/** One touched file. `servable` is the file route's own verdict: only `true` gets the controls, and
 *  `null` — a network share still being checked — is not yet known, so it gets none either. */
function fileRow(f, routeOf) {
  const said = el("span", { class: "file-ops" }, opsLine(f));
  const notServed = f.servable !== true && f.servable !== null;
  let controls;
  if (f.servable === true) controls = fileButtons(routeOf(f.path), f.path, said);
  else {
    controls = el("span", { class: "file-act faint",
      title: notServed ? "the console does not serve this path"
        : "on a network share — checking whether the console can serve it" },
      notServed ? "—" : "…");
  }
  const title = [f.path, opsLine(f), f.bytes ? `${f.bytes} bytes written` : "",
                 f.sub ? "touched in a child run" : "",
                 notServed ? "\nnot served: outside the run, its routine directory and "
                   + "the routine's granted read roots" : ""].filter(Boolean).join("\n");
  return el("div", { class: `file-row${f.errors ? " err" : ""}${notServed ? " unservable" : ""}`, title },
    // the path is laid out rtl so a long one is cut on the LEFT, keeping the file name; the
    // left-to-right marks hold its leading and trailing slashes in place
    el("span", { class: "file-path" }, `\u200e${f.sub ? "↳ " : ""}${f.path}\u200e`),
    said, controls);
}

/** One archive a compaction wrote: context the model no longer carries word for word. */
function historyRow(name, routeOf) {
  const path = `history/${name}`;
  const said = el("span", { class: "file-ops" }, "archived");
  return el("div", { class: "file-row hist", title: `${path} - context archived by compaction` },
    el("span", { class: "file-path" }, `↷ ${name}`), said, fileButtons(routeOf(path), path, said));
}

/** The card in `container`, read from `url`. `refresh()` reads now; `poke()` is for the live tail,
 *  whose file observations come in bursts: one read for each. */
export function createFileActivity(container, { url }) {
  const box = el("div", { class: "filelist" });
  container.append(box);
  const routeOf = (path) =>
    `${url.replace(/\/files$/, "/file")}?path=${encodeURIComponent(path)}`;
  const say = (text) => box.replaceChildren(el("div", { class: "faint small" }, text));
  const reads = newestRead();
  let loaded = false;
  let pokeTimer = null, pendingTimer = null;
  let pendingWait = PENDING_MS;

  function paint(files, history) {
    if (!files.length && !history.length) { say("no files read or written"); return; }
    box.replaceChildren(...files.map((f) => fileRow(f, routeOf)));
    if (!history.length) return;
    box.append(el("div", { class: "rail-sub faint small" }, "compacted history"),
      ...history.map((name) => historyRow(name, routeOf)));
  }

  /** While the server still checks rows on a network share, ask again, less and less often. */
  function awaitVerdicts(pending) {
    clearTimeout(pendingTimer);
    if (!pending) { pendingWait = PENDING_MS; return; }
    pendingTimer = setTimeout(readIfShown, pendingWait);
    pendingWait = Math.min(pendingWait * 1.5, PENDING_MAX_MS);
  }

  async function refresh() {
    const isNewest = reads.begin();
    let card;
    try { card = await api(url); }
    catch (err) {
      // a failed FIRST read must not look like "no files"; a later one keeps what is painted
      if (isNewest() && !loaded) say(`file activity unavailable — ${err.message}`);
      return;
    }
    if (!isNewest()) return;
    paint(card.files || [], card.history || []);
    loaded = true;
    awaitVerdicts(card.pending);
  }

  // a card its view has left asks for nothing more
  function readIfShown() { if (box.isConnected) refresh(); }

  refresh();
  return {
    refresh,
    poke() {
      pokeTimer ??= setTimeout(() => { pokeTimer = null; readIfShown(); }, POKE_MS);
    },
  };
}
