// The browser preview dock: the corner window onto the shared signed-in browser that routines drive
// unattended. There is exactly one such screen, and it exists once `browser_view_url` is set.

import { admittedSlot, mountScreenDock } from "/static/components/screens/dock.js";
import { BROWSER } from "/static/components/screens/relay.js";

/** Mount the dock and show the Browser nav link, where this instance publishes the screen. */
export async function initBrowserDock() {
  const slot = await admittedSlot("browser-dock", { navId: "nav-browser", prefix: BROWSER,
    published: (status) => status.browser_view_url });
  if (!slot) return;
  // its page is this very screen at full size, so the dock hangs up there
  mountScreenDock(slot, { prefix: BROWSER, label: "Browser", page: "#/browser",
    storageKey: "browser-dock-open", frameTitle: "shared browser (read-only)", newTab: true,
    releaseOnPage: true }).show({ key: "browser", token: "" });
}
