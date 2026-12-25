// The tag editor: chips with a remove cross and an inline add field, no save button.

import { el, tagChip, toastError } from "/static/lib/util.js";

/** Edit the tags `initial`. `onChange(tags)` takes every change as it is made and returns a promise;
 *  the chips move only once it resolves, so they never show a tag that was not taken. Changes are
 *  taken one after another, each made to the list the one before it left. */
export function tagsEditor(initial, onChange, { placeholder = "add tag…" } = {}) {
  let tags = [...(initial || [])];
  let last = Promise.resolve();
  const input = el("input", { type: "text", placeholder, "data-nopersist": true,
    style: "width:130px" });
  const wrap = el("span", { class: "tags" });

  /** Queue `edit(tags) → tags`; resolves to whether it was taken. */
  function commit(edit) {
    last = last.then(async () => {
      const next = edit(tags);
      try { await onChange(next); }
      catch (err) { toastError(err, 3000); return false; }
      tags = next;
      draw();
      return true;
    });
    return last;
  }

  function draw() {
    wrap.replaceChildren(...tags.map((tag) => tagChip(tag, {
      onRemove: () => commit((held) => held.filter((t) => t !== tag)) })), input);
  }

  input.onkeydown = async (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const tag = input.value.trim().toLowerCase().replace(/\s+/g, "-");
    if (!tag || tags.includes(tag)) { input.value = ""; return; }
    if (await commit((held) => [...new Set([...held, tag])])) { input.value = ""; input.focus(); }
  };

  draw();
  return wrap;
}
