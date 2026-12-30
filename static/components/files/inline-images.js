// INLINE IMAGES: the pictures a run wrote INTO its prose — a reply, a question, a decision card —
// shown where the words are, instead of named as a filename the reader has to go and find.
//
// `md()` renders `![alt](artifacts/shot.png)` as an <img> with NO `src`: the path rides `data-src`,
// because the route serving a run's file is authed and an `<img src>` carries no Authorization
// header (static/lib/md.js says so where it draws the tag). This is the host that mounts them: it
// fetches each through the console's one authed fetch and hands the <img> an object URL, exactly as
// a message's attachment row does. A remote picture already carries its own address and is left
// alone.
//
// `blobs` is the OWNER's array of object URLs, as everywhere else: a decoded image stays in memory
// until its URL is revoked, so whoever mounts a block keeps the array and calls revokeBlobs in its
// teardown (components/files/attachments.js).

import { openTab } from "/static/components/files/blob-tab.js";
import { apiBlobUrl } from "/static/data/api.js";
import { el } from "/static/lib/util.js";

/** The reason, not a broken picture: a door refused to serve this file and says which and why. An
 *  <img> that failed renders as nothing at all, which reads as "the run never made this". */
function refusal(rel, why) {
  return el("span", { class: "faint small", title: `${rel}: ${why}` },
    `🖼 ${rel} — not shown: ${why}`);
}

/** Mount every own-file image inside `root`, each served at `fileUrl(rel)`; returns `root` so a
 *  caller can wrap the node it already builds. Without a route the pictures keep their alt text:
 *  before a conversation's first run there is nothing to ask for the bytes.
 */
export function mountInlineImages(root, fileUrl, blobs) {
  for (const img of root.querySelectorAll("img[data-src]")) {
    const rel = img.getAttribute("data-src");
    img.removeAttribute("data-src");     // mounted once, whatever repaints around it
    if (!fileUrl) continue;
    apiBlobUrl(fileUrl(rel)).then((file) => {
      blobs?.push(file.url);
      img.src = file.url;
      img.classList.add("md-img-open");
      img.title = `${rel} — click to open`;
      img.onclick = () => {
        const tab = openTab(file, rel.split("/").pop());
        if (tab.href !== file.url) blobs?.push(tab.href);
      };
    }).catch((err) => img.replaceWith(refusal(rel, err.message)));
  }
  return root;
}
