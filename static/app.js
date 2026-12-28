// The console's entry: the hash router, where-you-are (active nav, breadcrumb), the daemon lamp and
// the notices above every page, and the boot order that starts everything global.

import { api } from "/static/data/api.js";
import { startBus } from "/static/data/bus.js";
import { initNotifications } from "/static/data/notify.js";
import { startPresence } from "/static/data/push.js";
import { loadQuestions } from "/static/data/questions-store.js";
import { installTracing } from "/static/data/trace.js";
import { crumbsFor } from "/static/lib/crumbs.js";
import { installFormPersistence } from "/static/lib/formpersist.js";
import { wireMainNav } from "/static/lib/resizable.js";
import { parseHash } from "/static/lib/router.js";
import { el, skeleton, startTimeTicker, storage, toast, toastError } from "/static/lib/util.js";
import { initHeaderBadges } from "/static/components/chrome/header-badges.js";
import { initSearchBox } from "/static/components/chrome/search-box.js";
import { renderSkewBanner } from "/static/components/chrome/skew-banner.js";
import { initLlmActivity } from "/static/components/chrome/llm-activity.js";
import { mountToc } from "/static/components/chrome/toc.js";
import { initBrowserDock } from "/static/components/screens/browser-dock.js";
import { initMachineDock } from "/static/components/screens/machine-dock.js";

installTracing();
installFormPersistence();

// [path pattern, the rail entry it lights (`data-nav`), its page]. A pattern's groups are the page's
// leading render arguments. Conversations is the landing page, so its one pattern takes the empty
// hash too.
const routes = [
  [/^(?:#?\/?|#\/conversations(?:\/([a-z0-9-]+))?)$/, "conversations",
    () => import("/static/views/conversations/page.js")],
  [/^#\/questions$/, "questions", () => import("/static/views/decisions/page.js")],
  [/^#\/messages$/, "messages", () => import("/static/views/messages/page.js")],
  [/^#\/routines$/, "dashboard", () => import("/static/views/routines/page.js")],
  [/^#\/routine\/([a-z0-9-]+)$/, "dashboard", () => import("/static/views/routine/page.js")],
  [/^#\/run\/([a-z0-9-]+:[0-9-]+)$/, "dashboard", () => import("/static/views/run/page.js")],
  [/^#\/browser$/, "browser", () => import("/static/views/screens/browser.js")],
  [/^#\/machine$/, "machine", () => import("/static/views/machine/page.js")],
  [/^#\/machine\/network$/, "machine", () => import("/static/views/machine/network.js")],
  [/^#\/changes$/, "changes", () => import("/static/views/changes/page.js")],
  [/^#\/changes\/([a-z0-9-]+)$/, "changes", () => import("/static/views/changes/routine.js")],
  [/^#\/stats$/, "stats", () => import("/static/views/stats/page.js")],
  [/^#\/library(?:\/(.*))?$/, "library", () => import("/static/views/library/page.js")],
  [/^#\/settings$/, "settings", () => import("/static/views/settings/page.js")],
  [/^#\/help(?:\/(.*))?$/, "help", () => import("/static/views/help.js")],
];

let teardown = null;
let navToken = 0;   // bumped per navigation, so a superseded route() can tell

/** Tear down the mounted view and render the one the hash names; an unknown path goes home. */
async function route() {
  const { path, query } = parseHash();
  for (const [pattern, nav, load] of routes) {
    const m = pattern.exec(path);
    if (!m) continue;
    const token = ++navToken;
    const view = document.getElementById("view");
    if (teardown) { try { teardown(); } catch { /* view already gone */ } teardown = null; }
    // Each navigation renders into its OWN container: a view goes on writing to the element it was
    // handed across its awaits, and once superseded that element is detached.
    const box = el("div", {});
    // while the module loads; the view then paints its own before it fetches
    box.append(skeleton(["30%", "100%", "100%", "70%", "45%"]));
    view.replaceChildren(box);
    showLocation(nav, path);
    try {
      const mod = await load();
      if (token !== navToken) return;   // superseded while the module loaded
      box.replaceChildren();
      // a view takes its path parameters, then the query object last
      const td = (await mod.render(box, ...m.slice(1), query)) || null;
      // superseded mid-render: release the view's listeners now
      if (token !== navToken) { try { td?.(); } catch { /* already gone */ } return; }
      let tocCleanup = null;
      try { tocCleanup = mountToc(box); } catch { /* the section index is a nicety, never fatal */ }
      teardown = () => {
        try { td?.(); } catch { /* view already gone */ }
        try { tocCleanup?.(); } catch { /* toc already gone */ }
      };
    } catch (err) {
      if (token !== navToken) return;
      box.replaceChildren(el("div", { class: "empty" },
        el("div", { class: "t" }, "view failed to load"),
        el("div", { class: "d" }, err.message)));
    }
    return;
  }
  location.hash = "#/";
}

function showLocation(nav, path) {
  document.querySelectorAll("[data-nav]").forEach((a) =>
    a.classList.toggle("active", a.dataset.nav === nav));
  renderCrumbs(path);
}

function renderCrumbs(path) {
  const bar = document.getElementById("crumbs");
  if (!bar) return;
  const segs = crumbsFor(path);
  bar.replaceChildren();
  segs.forEach((s, i) => {
    if (i) bar.append(el("span", { class: "sep" }, "›"));
    bar.append(s.href && i < segs.length - 1
      ? el("a", { href: s.href }, s.label)
      : el("span", { class: i === segs.length - 1 ? "here" : "" }, s.label));
  });
}

// The self-improvement routines are created disabled, so an instance spends nothing on itself unasked
// — and improves nothing until one is enabled. Said once, dismissible, with one-click enables.
const META_DISMISS_KEY = "rsched_meta_notice_dismissed";

function renderMetaBanner(metaRoutines) {
  const banner = document.getElementById("meta-banner");
  const all = Array.isArray(metaRoutines) ? metaRoutines : [];
  const show = all.length > 0 && all.every((m) => !m.enabled)
    && !storage.get(META_DISMISS_KEY);
  if (!show) { banner.hidden = true; banner.replaceChildren(); return; }
  const enableBtn = (m) => {
    const b = el("button", { class: "btn small" }, `enable ${m.slug}`);
    b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/api/routines/${m.slug}`, { method: "PATCH", body: { enabled: true } });
        toast(`${m.slug} enabled — it now runs on its schedule`);
        b.replaceWith(el("span", { class: "chip ok" }, "enabled"));
        refreshStatus();
      } catch (err) { toastError(err, 5000); b.disabled = false; }
    };
    return b;
  };
  banner.replaceChildren(
    el("span", { class: "nb-text" },
      el("b", {}, "Self-improvement is off. "),
      "Meta routines start disabled so an instance never spends tokens on its own — ",
      "but the system won't audit or improve itself until you enable them."),
    ...all.map(enableBtn),
    el("button", { class: "nb-close", title: "dismiss (stays dismissed on this browser)",
      "aria-label": "dismiss",   // a bare "×" is announced as "times"
      onclick: () => { storage.set(META_DISMISS_KEY, "1"); banner.hidden = true; } }, "×"));
  banner.hidden = false;
}

/** The lamp's tooltip: the link, the running release and build, the server's time zone. */
function lampTitle(s, link) {
  const lines = [link];
  if (s?.version) lines.push(`rsched ${s.version}${s.build ? ` (${s.build})` : ""}`);
  if (s?.server_tz) lines.push(`server time zone ${s.server_tz}`);
  return lines.join("\n");
}

/** Read /api/status and paint the lamp and the notices from it; resolves the payload, or null when
 *  the daemon did not answer. Boot and the poll are the same call. */
async function refreshStatus() {
  const dot = document.getElementById("daemon-dot");
  try {
    const s = await api("/api/status");
    renderMetaBanner(s.meta_routines);
    renderSkewBanner(s);
    dot.classList.add("on");
    // amber: a requested restart waits for a quiet moment, and is said rather than sprung
    dot.classList.toggle("restart-pending", !!s.restart_requested);
    dot.title = lampTitle(s, s.restart_requested
      ? "Connected — a restart is pending and applies at the next idle moment"
      : "Connected to the daemon");
    return s;
  } catch {
    dot.classList.remove("on", "restart-pending");
    dot.title = "No connection to the daemon";
    return null;
  }
}

function onBusEvent(event) {
  if (event.event === "run_started") toast(`run started: ${event.run_id}`);
  if (event.event === "run_finished") toast(`run ${event.state}: ${event.run_id}`);
}

window.addEventListener("hashchange", route);

(async function boot() {
  wireMainNav(document.querySelector(".topbar"));
  initNotifications();
  startPresence();
  initLlmActivity();
  // each preview, and its nav link, shows itself only where the instance has such a screen
  initBrowserDock().catch(() => { /* a preview is a nicety, never fatal */ });
  initMachineDock();
  initSearchBox();
  startTimeTicker();
  const s = await refreshStatus();
  // First launch goes to Settings until setup is finished. The new hash fires hashchange, which
  // routes; calling route() here as well would render twice.
  if (s?.needs_setup && !location.hash.startsWith("#/settings")) {
    toast("Welcome! Finish setup: add a model provider, connect GitHub, and point at your repos", 6000);
    location.hash = "#/settings";
    return;
  }
  route();
})();
initHeaderBadges();
loadQuestions().catch(() => { /* the daemon lamp covers connectivity */ });
startBus({
  onEvent: onBusEvent,
  onLink: (up) => document.getElementById("daemon-dot")?.classList.toggle("on", up),
});
// The floor under the bus: a dropped event, or a stream that never opened, must not leave a badge
// or the lamp frozen.
setInterval(() => { loadQuestions().catch(() => {}); refreshStatus(); }, 30000);
