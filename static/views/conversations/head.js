// The header of an open conversation: its editable title, its place in its branch family, delete, the
// model line, its tags, and the folded settings panel.

import { tagsEditor } from "/static/components/settings/tags.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { navigate } from "/static/lib/router.js";
import { el, toast, toastError } from "/static/lib/util.js";
import { branchControls } from "/static/views/conversations/branches.js";
import { modelLine } from "/static/views/conversations/model-line.js";
import { settingsPanel } from "/static/views/conversations/settings-panel.js";

/** The heading, saved when it loses focus. An emptied one goes back: it is no new name. */
function editableTitle(current, onSave) {
  let saved = current;      // moves with every save, so renaming it back is a change again
  const title = el("h1", { class: "conv-h1", contenteditable: "plaintext-only", spellcheck: "false" },
    current);
  title.onblur = async () => {
    const next = title.textContent.trim();
    if (!next) { title.textContent = saved; return; }
    if (next === saved) return;
    try {
      await onSave(next);
      saved = next;
    } catch (err) { toastError(err); }
  };
  return title;
}

function deleteButton(slug) {
  const btn = el("button", { class: "btn small danger" }, "delete");
  btn.onclick = async () => {
    if (!(await confirmDialog("Delete this conversation? It is unversioned — this cannot be undone.",
      { confirmLabel: "delete" }))) return;
    try {
      const { home_kept: kept } = await api(`/api/conversations/${slug}`, { method: "DELETE" });
      if (kept) toast(`deleted, but its home in the virtual machine was kept: ${kept}`, 8000);
      navigate("#/conversations");
    } catch (err) { toastError(err); }
  };
  return btn;
}

/** Fill `head` for the conversation in `detail`. `onListChanged()` follows a change the list shows;
 *  `family` and `railBody` are the branch bar's (branches.js), which is returned: the thread refreshes
 *  it on a state change and stops it. */
export function renderHead(head, detail, stateChip,
                           { slug, isLive, onListChanged, family, railBody }) {
  const patch = async (body) => {
    await api(`/api/conversations/${slug}`, { method: "PATCH", body });
    onListChanged();
  };
  const title = editableTitle(detail.title || slug, (next) => patch({ title: next }));
  const tags = tagsEditor(detail.tags, (next) => patch({ tags: next }), { placeholder: "add tag…" });
  const settings = settingsPanel(detail, { slug, isLive });
  const branchBar = branchControls(slug, { family, railBody });
  head.replaceChildren(
    el("div", { class: "conv-head-row" }, stateChip, title,
      el("span", { style: "margin-left:auto" }), branchBar.node, deleteButton(slug)),
    el("div", { class: "conv-head-row sub" }, modelLine(detail, { slug, isLive }),
      el("span", { class: "conv-tagwrap" }, el("span", { class: "faint small" }, "tags"),
        el("span", { class: "conv-tagline" }, tags))),
    settings);
  return branchBar;
}
