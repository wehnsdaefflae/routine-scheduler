// The rail's SCRIPTS section: the persistent helpers a routine or conversation holds, from the
// catalog its runs are told about (rsched/execution/scripts.py), so the rail shows what the run was
// told it could call. The section is added only once there is a script to name.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

/** The script's summary without the "<name> —" its docstring opens with: the row's heading already
 *  says the name. Matched loosely, because a file is `tidy_up.py` and its docstring says `tidy-up`. */
function blurb({ name, summary }) {
  const spelled = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/[-_]/g, "[-_]");
  return String(summary || "").trim().replace(new RegExp(`^${spelled}\\s*[—–:-]\\s*`, "i"), "");
}

/** One script: its name, and its summary with the usage — what a reader wants before calling it — on
 *  hover — and what it takes of the scheduler beside utils (its `uses:` line). */
function scriptNode(row) {
  const line = blurb(row);
  let about = null;
  if (line) about = el("div", { class: "faint small prose", title: row.usage || line }, line);
  else if (row.usage) about = el("div", { class: "faint small mono", title: row.usage }, "usage");
  return el("div", { "data-run-script": row.name },
    el("div", { class: "rj-title" }, el("b", {}, row.name)), about,
    row.uses?.length ? el("div", { class: "faint small mono", "data-script-uses": "" },
      `uses: ${row.uses.join(", ")}`) : null);
}

/** Mount the section into `rail` for the home `slug` under the route prefix `base` (`routines` or
 *  `conversations`). One read and no poller, because a run's scripts change only with its recipe; a
 *  conversation writes its own mid-reply, so its page calls `refresh()` when a reply ends. A failed
 *  read is said in the section. */
export function mountRunScripts(rail, { slug, base = "routines" }) {
  const reads = newestRead();
  const host = el("div", { class: "runjob" });

  function show(nodes) {
    host.replaceChildren(...nodes);
    if (rail.has("scripts")) rail.toggle("scripts", nodes.length > 0);
    else if (nodes.length) rail.add("scripts", host);
  }

  async function refresh() {
    const isNewest = reads.begin();
    let nodes;
    try {
      const answer = await api(`/api/${base}/${encodeURIComponent(slug)}/scripts`);
      nodes = (answer?.scripts || []).map(scriptNode);
    } catch (err) {
      nodes = [el("div", { class: "faint small" }, `couldn't list scripts — ${err.message}`)];
    }
    if (isNewest()) show(nodes);
  }

  refresh();
  return { refresh, stop: () => reads.dispose() };
}
