// The directory picker: a modal that browses the DAEMON's filesystem (/api/fs/list), so a path is
// picked where it exists instead of typed blind.
//   const dir = await pickDirectory({ title: "read root" }); if (dir == null) return;

import { api } from "/static/data/api.js";
import { openModal } from "/static/components/ui/dialog.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

const line = (cls, text) => el("div", { class: cls, style: "padding:8px" }, text);

/** One entry of a listing. A folder is a BUTTON, so the keyboard reaches and opens it. */
function entryRow(icon, name, onOpen, title = "open") {
  const parts = [el("span", { class: "dp-ic", "aria-hidden": "true" }, icon),
                 el("span", { class: "dp-name" }, name)];
  return onOpen
    ? el("button", { type: "button", class: "dp-row", onclick: onOpen, title }, parts)
    : el("div", { class: "dp-row file" }, parts);
}

/** Every row of one listing. A folder the daemon cannot read stays visible and can be opened, which
 *  shows the endpoint's own error; an empty one says so even where ".." shows. */
function listingRows({ parent, entries }, open) {
  return [
    parent ? entryRow("⤴", "..", () => open(parent)) : null,
    ...entries.map((e) => {
      if (!e.is_dir) return entryRow("📄", e.name, null);
      if (e.unreadable) {
        return entryRow("🔒", e.name, () => open(e.path),
                        "not readable by the daemon — open it to see the exact error");
      }
      // It can be browsed, but granting it would be refused for containing a credential
      // store: say so on the row, so the refusal is not the first anyone hears of it.
      return e.contains_store
        ? entryRow("📁", e.name, () => open(e.path),
                   `browsable, but cannot be granted: it contains the credential store ${e.contains_store}`)
        : entryRow("📁", e.name, () => open(e.path));
    }),
    entries.length ? null : line("muted small",
      "(empty directory — as the DAEMON sees it: mounts hidden from its service or "
      + "container namespace don't appear here; type a path above to jump directly)"),
  ];
}

/** Ask for a directory: resolves to the path of the folder shown, or null on cancel. */
export function pickDirectory({ title = "Select a directory", start = "" } = {}) {
  return new Promise((resolve) => {
    let shown = start;
    const reads = newestRead();
    const done = (path) => { reads.dispose(); close(); resolve(path); };

    const pathInput = el("input", { type: "text", class: "code", style: "flex:1;min-width:0",
      placeholder: "/path/to/directory", "data-nopersist": true });
    const listBox = el("div", { class: "dirpicker-list" });
    const note = el("div", { class: "muted small", style: "min-height:16px" });
    // until a folder is shown there is no path to select, and "" is not one
    const select = el("button", { class: "btn primary", disabled: !shown,
      onclick: () => done(shown) }, "select this folder");

    async function load(path) {
      const isNewest = reads.begin();
      const typed = pathInput.value;
      listBox.replaceChildren(line("muted small", "loading…"));
      note.textContent = "";
      let listing;
      try { listing = await api(`/api/fs/list?path=${encodeURIComponent(path || "")}`); }
      catch (err) {
        if (!isNewest()) return;
        const failed = line("small", err.message);
        failed.style.color = "var(--err)";
        listBox.replaceChildren(failed);
        return;
      }
      if (!isNewest()) return;
      shown = listing.path;
      // A folder CONTAINING a credential store is browsable and ungrantable: the grant refuses
      // it, so selecting it here would only move the refusal one click later. Say which store
      // is inside and what to pick instead — descending past it is exactly the way out.
      select.disabled = Boolean(listing.contains_store);
      select.title = listing.contains_store
        ? `this folder contains the credential store ${listing.contains_store}, which no routine may be granted`
        : "";
      // the field takes focus on open: what the reader typed meanwhile wins over the listing's path
      if (pathInput.value === typed) pathInput.value = listing.path;
      listBox.replaceChildren(el("div", {}, listingRows(listing, load)));
      if (listing.contains_store) {
        note.textContent = `This folder cannot be granted: it contains the credential store `
          + `${listing.contains_store}, which no routine may reach. Open a subfolder that holds `
          + `no credentials and select that instead.`;
      } else if (listing.truncated) {
        note.textContent = "…directory truncated (too many entries to list all)";
      }
    }

    const go = () => load(pathInput.value.trim());
    pathInput.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } };
    const heading = el("div", { class: "dlg-msg", style: "font-weight:600" }, title);
    const close = openModal(
      el("div", { class: "panel dirpicker" },
        heading,
        el("div", { class: "row", style: "gap:6px" }, pathInput,
          el("button", { class: "btn small", onclick: go }, "go")),
        listBox, note,
        el("div", { class: "row", style: "justify-content:flex-end;gap:8px" },
          el("button", { class: "btn", onclick: () => done(null) }, "cancel"), select)),
      { label: heading, focus: pathInput, onCancel: () => done(null) });
    load(start);
  });
}
