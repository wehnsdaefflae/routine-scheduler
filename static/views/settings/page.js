// The Settings page of the INSTANCE: its order, groups, navigation and first-run banner. Each
// section's body is a module beside this one, `render…(view)`, which appends its panel at once and
// resolves when it is filled. A section's `sec-<id>` heading is an address other pages link to
// (`#/settings?section=<id>`) and never changes. Controls of the scheduler's own development are
// not here: they are the Develop pages'.

import { api } from "/static/data/api.js";
import { setQuery } from "/static/lib/router.js";
import { settingsSection } from "/static/components/settings/section.js";
import { act, asButton, el } from "/static/lib/util.js";
import { renderConnections } from "/static/views/settings/connections.js";
import { renderDecisions } from "/static/views/settings/decisions.js";
import { renderMachineLink } from "/static/views/settings/machine-link.js";
import { renderEndpoints } from "/static/views/settings/endpoints.js";
import { renderGithub } from "/static/views/settings/github.js";
import { renderMachines } from "/static/views/settings/machines.js";
import { renderNotifications } from "/static/views/settings/notify.js";
import { renderRestart } from "/static/views/settings/restart.js";
import { renderSecrets } from "/static/views/settings/secrets.js";
import { renderServerConfig } from "/static/views/settings/server-config.js";
import { renderSource } from "/static/views/settings/source.js";
import { themeChoice } from "/static/views/settings/theme-choice.js";

/** The page's groups, each answering "what am I configuring?"; the models lead, because nothing
 *  runs without one. `nav` is the chip, `title` the heading. A section explains itself ONCE, in its
 *  own panel: `desc` is for the one that has no words of its own. */
const GROUPS = [
  { label: "Intelligence",
    blurb: "Where your routines get their reasoning — the providers they call and the models they pick from.",
    sections: [
      { id: "endpoints", nav: "Endpoints", title: "LLM endpoints", fill: renderEndpoints },
      { id: "decisions", nav: "Decisions", title: "Decision endpoints", fill: renderDecisions },
    ] },
  { label: "Connections",
    blurb: "External accounts and machines the scheduler signs into on your behalf.",
    sections: [
      { id: "github", nav: "GitHub", title: "GitHub", fill: renderGithub },
      { id: "connections", nav: "Connections", title: "Connections", fill: renderConnections },
      { id: "machines", nav: "Machines", title: "Machines", fill: renderMachines },
      { id: "machine", nav: "Virtual machine", title: "Virtual machine", fill: renderMachineLink },
    ] },
  { label: "Code",
    blurb: "The Git repository that defines the scheduler itself. (The shared library repo has no settings surface — the library-sync routine manages it.)",
    sections: [
      { id: "source", nav: "Source", title: "Source repository", fill: renderSource },
    ] },
  { label: "This instance",
    blurb: "The secret store, this server process, how the console reaches you, and how it looks in this browser.",
    sections: [
      { id: "secrets", nav: "Secrets", title: "Secrets", fill: renderSecrets },
      { id: "server", nav: "Server", title: "Server",
        desc: "Runtime configuration for this process, plus a graceful restart.",
        fill: (view) => Promise.all([renderServerConfig(view), renderRestart(view)]) },
      { id: "notifications", nav: "Notifications", title: "Notifications", fill: renderNotifications },
      { id: "appearance", nav: "Appearance", title: "Appearance",
        fill: (view) => { view.append(themeChoice()); } },
    ] },
];

export async function render(view, query = {}) {
  view.append(el("div", { class: "page-head" }, el("div", {}, el("h1", {}, "Settings"))));
  const status = await api("/api/status").catch(() => ({}));
  if (!view.isConnected) return;

  const nav = sectionNav();
  view.append(nav.node);
  if (status.needs_setup) view.append(setupBanner());

  // every panel is in place, in page order, before any of them has loaded
  const fills = [];
  GROUPS.forEach((group, i) => {
    view.append(el("div", { class: "set-group", style: i ? "margin-top:26px" : "" },
      el("div", { class: "kicker" }, group.label),
      el("div", { class: "set-groupblurb muted small" }, group.blurb)));
    for (const s of group.sections) {
      view.append(...settingsSection({ title: s.title, id: s.id }, s.desc));
      fills.push(s.fill(view, query));
    }
  });

  // a deep link lands on settled heights — unless the reader has left, and the URL is another page's
  await Promise.all(fills);
  if (!view.isConnected) return;
  if (query.section) nav.go(query.section, { smooth: false });
  else nav.markFirst();
}

/** The section navigation, grouped like the page: chips, or on a narrow screen one <select>, where
 *  that many chips would wrap into a jumble. `go(id)` scrolls to a section and puts it in the URL. */
function sectionNav() {
  const node = el("div", { class: "filterbar settings-nav" });
  const narrow = !window.matchMedia("(min-width: 861px)").matches;
  const select = narrow ? el("select", { "aria-label": "settings section" },
    GROUPS.map((g) => el("optgroup", { label: g.label },
      g.sections.map((s) => el("option", { value: s.id }, s.nav))))) : null;

  function go(id, { smooth = true } = {}) {
    setQuery({ section: id });
    document.getElementById(`sec-${id}`)?.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
    node.querySelectorAll(".tag").forEach((chip) => chip.classList.toggle("on", chip.dataset.sec === id));
    if (select) select.value = id;
  }

  if (select) {
    select.onchange = () => go(select.value);
    node.append(el("span", { class: "lbl" }, "section"), select);
  } else {
    for (const g of GROUPS) {
      node.append(el("span", { class: "lbl" }, g.label), ...g.sections.map((s) => {
        const open = () => go(s.id);
        return el("span", { class: "tag click", "data-sec": s.id, onclick: open, ...asButton(open) }, s.nav);
      }));
    }
  }
  return { node, go, markFirst: () => node.querySelector(".tag")?.classList.add("on") };
}

function setupBanner() {
  const done = el("button", { class: "btn small primary" }, "finish setup");
  const banner = el("div", { class: "panel warn", style: "margin-bottom:14px" },
    el("strong", {}, "First-run setup"),
    el("div", { class: "muted mt small" },
      "Add a model provider (LLM endpoints, at the top), connect GitHub, and point at your repos - ",
      "Test each remote. When you're set:"),
    el("div", { class: "row mt" }, done));
  done.onclick = () => act(done, async () => {
    await api("/api/setup/complete", { method: "POST" });
    banner.remove();
  }, "setup complete - no more first-run redirect");
  return banner;
}
