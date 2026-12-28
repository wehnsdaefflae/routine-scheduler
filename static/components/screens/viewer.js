// The body of a screen dock: one screen's read-only frame, from the probe that proves the screen is
// there to the release that hangs up. The connection IS the frame, and moving or rebuilding an iframe
// reloads it, so the body is written only by a dial and by a release.

import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";
import { grantPass, relayReachable, screenSrc } from "/static/components/screens/relay.js";

const note = (...children) => el("div", { class: "sd-note faint small" }, ...children);

/**
 * Show one screen of the relay `prefix` in `body`. A screen is `{key, token}`, or `{key, text}` for one
 * that cannot be shown now: the words then stand in the frame's place and nothing is dialled.
 * `fullPage()` builds a link to the interactive one, with the words it is given. `renewPass` mints a
 * new pass for every dial, for a dock whose screens may first come long after the page loaded.
 * Returns:
 *   key          what the body shows or is connecting to, or null
 *   show(screen) dial it, unless it is what the body shows; what a dial found, a frame or
 *                "unreachable" with its retry, stands until another key or a release
 *   release()    hang up
 */
export function createViewer(body, { prefix, frameTitle, fullPage, renewPass = false }) {
  const dials = newestRead();     // a newer dial or a release makes an answer on its way land nowhere
  let key = null;

  function frameOf({ token }) {
    // read-only twice: noVNC's own switch, and a stylesheet that leaves the frame no pointer
    return el("iframe", { class: "sd-frame", title: frameTitle,
      src: screenSrc(prefix, { viewOnly: true, token }), tabindex: "-1", "aria-hidden": "true" });
  }

  // a state of the SCREEN, not a failure of the page: said once, with what can be done about it
  function unreachable(screen) {
    return note(el("div", {}, "screen unreachable"),
      el("div", { class: "row", style: "gap:6px;margin-top:4px" },
        fullPage("btn small ghost", "open the full page"),
        el("button", { class: "btn small ghost", type: "button",
          onclick: () => dial(screen, { pass: true }) }, "retry")));
  }

  async function dial(screen, { pass = renewPass } = {}) {
    const isNewest = dials.begin();
    if (screen.text) { body.replaceChildren(note(screen.text)); return; }
    body.replaceChildren(note("connecting…"));
    // a pass expires, and a restarted daemon knows none of the old ones: without a new one, a retry
    // could only fail again
    if (pass) await grantPass(prefix).catch(() => {});
    if (!isNewest()) return;
    const reachable = await relayReachable(prefix, { token: screen.token });
    if (!isNewest()) return;
    body.replaceChildren(...(reachable
      ? [frameOf(screen), note("read-only · click the title to take over")]
      : [unreachable(screen)]));
  }

  return {
    get key() { return key; },
    show(screen) {
      if (key === screen.key) return;
      key = screen.key;
      dial(screen);
    },
    release() {
      if (key === null) return;
      key = null;
      dials.begin();
      body.replaceChildren();
    },
  };
}
