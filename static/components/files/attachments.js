// The files that came with a message, shown on it: an image as a thumbnail, anything else as a chip,
// each opening in a tab of its own. Both load through the authed blob route, since an <img src>
// carries no Authorization header.
//
// `blobs` is the OWNER's array of object URLs: a decoded image stays in memory until its URL is
// revoked, so whoever mounts a row keeps the array and calls revokeBlobs in its teardown.

import { openTab } from "/static/components/files/blob-tab.js";
import { apiBlobUrl } from "/static/data/api.js";
import { el, toastError } from "/static/lib/util.js";

const IMAGES = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp"]);

function openInTab(file, name, blobs) {
  const tab = openTab(file, name);
  if (tab.href !== file.url) blobs?.push(tab.href);
}

/** An SVG is shown like any image: an <img> runs no script, and its tab is sandboxed. */
function thumbnail(route, name, blobs) {
  const img = el("img", { class: "att-thumb", alt: name, title: `${name} — click to open` });
  apiBlobUrl(route).then((file) => {
    blobs?.push(file.url);
    img.onclick = () => openInTab(file, name, blobs);
    img.src = file.url;
  }).catch((err) => img.replaceWith(
    // the reason, not the bare word: "(unavailable)" alone reads as "the model never got this file",
    // when what happened is that a door refused to SERVE it, and the server says which and why
    el("span", { class: "faint small", title: `${name}: ${err.message}` },
      `🖼 ${name} — not shown: ${err.message}`)));
  return img;
}

function chip(route, rel, name, blobs) {
  return el("button", { class: "btn small att-file", title: rel,
    onclick: () => apiBlobUrl(route)
      .then((file) => { blobs?.push(file.url); openInTab(file, name, blobs); })
      .catch((err) => toastError(`could not load ${name}: ${err.message}`)) }, `📎 ${name}`);
}

/** The row for the files `rels`, each served at `fileUrl(rel)`; null when there are none, or no route
 *  to serve them. */
export function attachmentRow(rels, fileUrl, blobs) {
  if (!rels?.length || !fileUrl) return null;
  return el("div", { class: "att-row" }, rels.map((rel) => {
    const name = String(rel).split("/").pop();
    const ext = (name.split(".").pop() || "").toLowerCase();
    return IMAGES.has(ext) ? thumbnail(fileUrl(rel), name, blobs)
      : chip(fileUrl(rel), rel, name, blobs);
  }));
}

/** Revoke and forget every object URL in an owner's array. */
export function revokeBlobs(blobs) {
  for (const url of blobs.splice(0)) URL.revokeObjectURL(url);
}
