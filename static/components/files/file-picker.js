// Attachment picker shared by the new-conversation composer and the reply composer:
// file dialog + removable chips + paste-to-attach (a pasted screenshot becomes a named
// file). Returns { picker, files(), clearFiles(), wirePaste(target) }.

import { el } from "/static/lib/util.js";

export function filePicker() {
  const input = el("input", { type: "file", multiple: true, hidden: true });
  const chips = el("span", { class: "attach-chips" });
  const btn = el("button", { class: "btn small", onclick: () => input.click() }, "📎 attach");
  let pending = [];
  // Each chip is a BUTTON to assistive tech and the keyboard (role, tab stop, Enter/Space) —
  // it was a bare span with a click handler, so a file attached from the keyboard could not be
  // taken off again. A chip removed by key hands focus to its neighbour, never to the page.
  const renderChips = () => {
    chips.replaceChildren(...pending.map((f, i) => {
      const remove = (byKey) => {
        pending.splice(i, 1);
        renderChips();
        if (byKey) (chips.children[i] || chips.children[i - 1] || btn).focus();
      };
      return el("span", { class: "attach-chip removable", role: "button", tabindex: "0",
        title: "click to remove", "aria-label": `remove ${f.name}`,
        onclick: () => remove(false),
        onkeydown: (e) => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); remove(true); }
        } }, f.name, " ×");
    }));
  };
  const addFiles = (list) => {
    for (const f of list) {
      // a pasted screenshot arrives as a nameless/generic blob — give it a real name
      const name = f.name && f.name !== "image.png" ? f.name
        : `pasted-${Date.now()}.${(f.type.split("/")[1] || "png").replace("+xml", "")}`;
      pending.push(new File([f], name, { type: f.type }));
    }
    renderChips();
  };
  input.onchange = () => { addFiles([...input.files]); input.value = ""; };
  // Ctrl/Cmd-V straight into the message box: clipboard files (screenshots, copied
  // images/documents) become attachments; plain text pastes stay untouched.
  const wirePaste = (target) => target.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (!files.length) return;
    e.preventDefault();
    addFiles(files);
  });
  return {
    picker: el("span", { class: "row", style: "gap:6px" }, btn, input, chips),
    files: () => [...pending],
    clearFiles: () => { pending = []; input.value = ""; renderChips(); },
    wirePaste,
  };
}
