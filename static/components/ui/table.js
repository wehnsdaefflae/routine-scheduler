// Table pieces every hand-built table needs.

import { el } from "/static/lib/util.js";

/** A column heading; `title` explains the column on hover, `cls` aligns it (`num`). */
export function th(label, title = "", cls = "") {
  return el("th", { title: title || null, class: cls || null }, label);
}
