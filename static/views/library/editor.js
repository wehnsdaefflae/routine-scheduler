// The Library's inline editor: one document's text with its save and its delete, under whatever
// panel its kind adds. A refused save (lint, selftest) is shown AT the editor, in full.

import { codeEditor } from "/static/components/ui/code.js";
import { el, toast, toastError } from "/static/lib/util.js";

/**
 * Draw the editor into `host`, replacing the one before it.
 *
 * `lang` highlights the text (workflows and utils are Python). `log` is the document's git history,
 * `extra` a node above the text. `impact` is the blast-radius panel (impact.js) of a kind routines
 * HOLD: it gates the save and the delete on what they would cost the holders. `save(text, digest)`
 * writes; `remove()` deletes and answers null when the reader backed out — without it there is no
 * delete button. `onSaved` and `onDeleted` run once the write is through.
 */
export function showEditor(host, { label, content, lang, log = null, extra = null, impact = null,
                                   save, remove = null, onSaved, onDeleted }) {
  const text = codeEditor(content, { lang, minHeight: 360 });
  const refusal = el("div", {});
  host.replaceChildren(el("h2", {}, label), extra || "",
    impact ? el("div", { class: "panel" }, impact.node) : "",
    el("div", { class: "panel" }, text.node,
      el("div", { class: "row mt" }, saveButton({ text, refusal, impact, save, onSaved }),
        remove ? deleteButton({ impact, remove, onDeleted }) : null),
      refusal,
      el("div", { class: "muted mt small" },
        "tags live in this file's frontmatter/header — edit them here"),
      log ? historyFold(log) : null));
  host.scrollIntoView({ behavior: "smooth" });
}

function saveButton({ text, refusal, impact, save, onSaved }) {
  const btn = el("button", { class: "btn primary" }, "save + commit");
  btn.onclick = async () => {
    btn.disabled = true;
    refusal.replaceChildren();
    try {
      // Always previewed first: a breaking save must carry the digest the preview returned.
      const digest = impact ? await impact.gate(text.value, { verb: "save" }) : "";
      if (digest === null) return;
      await save(text.value, digest);
      toast("saved + committed");
      onSaved();
    } catch (err) {
      refusal.append(el("div", { class: "save-errors" },
        el("strong", {}, "not saved — the gate rejected it:\n"), err.message));
      toast("save rejected — details below the editor", 3500, { error: true });
    } finally { btn.disabled = false; }
  };
  return btn;
}

function deleteButton({ impact, remove, onDeleted }) {
  const btn = el("button", { class: "btn danger small" }, "delete");
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      if (impact && (await impact.gate(null, { verb: "delete" })) === null) return;
      if (await remove() === null) return;
      toast("deleted + committed");
      onDeleted();
    } catch (err) { toastError(err, 5000); }
    finally { btn.disabled = false; }
  };
  return btn;
}

function historyFold(log) {
  return el("details", { class: "mt" }, el("summary", { style: "cursor:pointer" }, "git history"),
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack" }, el("tbody", {}, log.map((c) =>
        el("tr", {}, el("td", {}, c.commit), el("td", {}, c.date),
          el("td", { class: "muted" }, c.subject)))))));
}
