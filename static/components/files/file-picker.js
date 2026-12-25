// The attachment picker of every composer: a file dialog, removable chips, and paste-to-attach.

import { el } from "/static/lib/util.js";

// A pasted screenshot arrives nameless or as a generic `image.png`; give it a name of its own.
function named(file) {
  const name = file.name && file.name !== "image.png" ? file.name
    : `pasted-${Date.now()}.${(file.type.split("/")[1] || "png").replace("+xml", "")}`;
  return new File([file], name, { type: file.type });
}

/** A picker: `picker` is its node, `files()` what is attached now, `clearFiles()` empties it after a
 *  send, and `wirePaste(target)` attaches the files pasted into a message box. */
export function filePicker() {
  const input = el("input", { type: "file", multiple: true, hidden: true });
  const chips = el("span", { class: "attach-chips" });
  const btn = el("button", { class: "btn small", onclick: () => input.click() }, "📎 attach");
  let pending = [];

  // A chip is a button to the keyboard and to assistive tech. One removed by key hands focus to its
  // neighbour, never to the page.
  function chip(file, i) {
    const remove = (byKey) => {
      pending.splice(i, 1);
      renderChips();
      if (byKey) (chips.children[i] || chips.children[i - 1] || btn).focus();
    };
    return el("span", { class: "attach-chip removable", role: "button", tabindex: "0",
      title: "click to remove", "aria-label": `remove ${file.name}`,
      onclick: () => remove(false),
      onkeydown: (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); remove(true); }
      } }, file.name, " ×");
  }

  function renderChips() { chips.replaceChildren(...pending.map(chip)); }

  function addFiles(list) {
    pending.push(...[...list].map(named));
    renderChips();
  }

  input.onchange = () => { addFiles(input.files); input.value = ""; };

  return {
    picker: el("span", { class: "row", style: "gap:6px" }, btn, input, chips),
    files: () => [...pending],
    clearFiles: () => { pending = []; input.value = ""; renderChips(); },
    // pasted text is left to the message box
    wirePaste: (target) => target.addEventListener("paste", (e) => {
      const files = [...(e.clipboardData?.files || [])];
      if (!files.length) return;
      e.preventDefault();
      addFiles(files);
    }),
  };
}
