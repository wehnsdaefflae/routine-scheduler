// The frame of a one-read panel on a routine's development view: read, paint, or say why not.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

/** Fill `box` with `paint(data)`'s nodes for what `path` serves. Returns `{ reload, dispose }`: only
 *  the newest read paints, and none after `dispose`. */
export function mountPanel(box, path, paint) {
  const reads = newestRead();
  async function reload() {
    const isNewest = reads.begin();
    let data;
    try { data = await api(path); }
    catch (err) {
      if (isNewest()) {
        box.replaceChildren(el("div", { class: "faint small" }, `couldn't load: ${err.message}`));
      }
      return;
    }
    if (isNewest()) box.replaceChildren(...paint(data));
  }
  reload().catch(() => {});
  return { reload, dispose: reads.dispose };
}
