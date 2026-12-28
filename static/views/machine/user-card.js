// One user of the machine on its page: whose it is, what it is doing there, and its screen, which the
// operator opens to take the keyboard.
//
// The frame IS the hold on the machine: it is made once, by the button, and never moved or rebuilt,
// because reloading it would drop the connection under a person's hands.

import { ownerLabel, whyNoScreen } from "/static/components/screens/machine-words.js";
import { grantPass, MACHINE, screenSrc } from "/static/components/screens/relay.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { loadMachine } from "/static/data/machine-store.js";
import { act, chip, el, toast } from "/static/lib/util.js";

const note = (text) => el("div", { class: "mach-note faint small" }, text);

function chips(row) {
  return [
    row.working ? chip("working", "running") : chip("not working", "idle"),
    row.isolation === "vm" ? chip("commands run here", "bare") : null,
    row.has_screen ? null : chip(row.screen ? "screen permission withdrawn" : "no screen of its own", "bare"),
  ].filter(Boolean);
}

//: What the user may do in a folder, in the protocol's three modes; writable is the plain case.
const FOLDER_MODE = { rw: "", ro: " (read-only)", list: " (only what is named beneath it)" };

function foldersLine(row) {
  if (!row.logged_in) return "not logged in";
  if (!row.folders.length) return "no folders mounted";
  return `folders: ${row.folders.map((f) => `${f.path}${FOLDER_MODE[f.mode] ?? ` (${f.mode})`}`).join(", ")}`;
}

/** `{ node, update(machine, row) }` for one user. */
export function userCard(first) {
  const base = `/api/machine/users/${first.user.split("/").map(encodeURIComponent).join("/")}/screen`;
  const who = ownerLabel(first);
  let opened = null;            // { token, seen } of the screen in the frame
  let opening = false;
  let text = "";                // the words in the frame's place

  const marks = el("span", { class: "row" });
  const folders = el("div", { class: "muted small mt" });
  const stage = el("div", { class: "mach-stage" });
  const openBtn = el("button", { class: "btn small primary", type: "button",
    title: "show this screen and take the keyboard; wakes the machine, and keeps it awake while open",
    onclick: () => open() }, "open screen");
  const closeBtn = el("button", { class: "btn small", type: "button", hidden: true,
    title: "stop watching; what runs on the screen goes on while its run needs it",
    onclick: () => drop("Closed here. The screen goes on for as long as a run needs it.") }, "close");
  const endBtn = el("button", { class: "btn small danger", type: "button", onclick: () => end() },
    "end this screen");
  const node = el("section", { class: "panel", "data-machine-user": first.user },
    el("div", { class: "row mach-head" },
      first.owner?.href ? el("a", { class: "mach-who", href: first.owner.href }, who)
                        : el("span", { class: "mach-who" }, who),
      marks, el("span", { class: "row mach-acts" }, openBtn, closeBtn, endBtn)),
    folders, stage);

  function say(words) {
    if (text === words) return;
    text = words;
    stage.replaceChildren(...(words ? [note(words)] : []));
  }

  function drop(words) {
    opened = null;
    text = "";
    say(words);
    closeBtn.hidden = true;
    openBtn.hidden = !openBtn.dataset.offered;
  }

  async function open() {
    opening = true;
    say("Opening the screen. A suspended machine wakes first, and one that was off starts.");
    const screen = await act(openBtn, async () => {
      // without the pass the frame could only show the relay's refusal
      await grantPass(MACHINE);
      return api(`${base}/open`, { method: "POST", body: {} });
    });
    opening = false;
    if (!node.isConnected) return;        // nobody watches, so the console gives the screen back
    if (!screen) { say("The screen was not opened."); return; }
    opened = { token: screen.token, seen: false };
    text = "";
    stage.replaceChildren(el("iframe", { class: "mach-screen", title: `${who}: screen in the machine`,
      allow: "clipboard-read; clipboard-write", src: screenSrc(MACHINE, { lease: screen.lease }) }));
    openBtn.hidden = true;
    closeBtn.hidden = false;
    loadMachine();
  }

  // the confirm runs inside act(), so a second press while its dialog is open asks nothing twice
  const end = () => act(endBtn, async () => {
    if (!(await confirmDialog(`End ${who}'s screen? The programs on it close now, and what was not `
      + "saved in them is lost. Its commands go on, and its files are kept.",
      { confirmLabel: "end the screen" }))) return;
    const res = await api(`${base}/end`, { method: "POST", body: {} });
    toast(res.ended ? "screen ended" : "that screen was no longer open");
    if (opened) drop("This screen was ended.");
    loadMachine();
  });

  function update(machine, row) {
    marks.replaceChildren(...chips(row));
    folders.textContent = machine.state === "running" ? foldersLine(row) : "";
    endBtn.hidden = !row.screen;
    const offered = row.has_screen && machine.viewable;
    openBtn.dataset.offered = offered ? "1" : "";
    openBtn.hidden = !offered || Boolean(opened);
    if (opened) {
      if (row.screen?.token === opened.token) opened.seen = true;
      // only an answer that once knew this screen can say that it is gone
      else if (opened.seen && machine.state !== "unknown") drop("This screen has ended.");
      return;
    }
    if (opening) return;
    say(!row.has_screen && !row.screen ? "" : whyNoScreen(machine, row)
      || "Its screen is open in the machine.");
  }
  return { node, update };
}
