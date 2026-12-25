// Settings view - grouped by WHAT you're configuring, so the page teaches a cognitive model:
// Intelligence (models) · Connections (accounts + machines) · Code (the source repo) ·
// This instance (secrets, server, notifications). Each section keeps its stable id="sec-<id>"
// (deep links #/settings?section=<id> AND the side-TOC depend on it); every section BODY lives
// in its own views/settings/*.js module (renderX(view, ...) appends its panel and returns the fill
// promise). This file owns only order, grouping, nav, the per-section copy, and the banner.

import { api } from "/static/data/api.js";
import { setQuery } from "/static/lib/router.js";
import { settingsSection } from "/static/components/settings/section.js";
import { act, asButton, el } from "/static/lib/util.js";
import { renderConnections } from "/static/views/settings/connections.js";
import { renderDecisions } from "/static/views/settings/decisions.js";
import { renderEndpoints } from "/static/views/settings/endpoints.js";
import { renderGithub } from "/static/views/settings/github.js";
import { renderMachines } from "/static/views/settings/machines.js";
import { renderNotifications } from "/static/views/settings/notify.js";
import { renderSecrets } from "/static/views/settings/secrets.js";
import { renderServer, renderServerConfig } from "/static/views/settings/server.js";
import { renderSource } from "/static/views/settings/source.js";
import { themeChoice } from "/static/views/settings/theme-choice.js";

export async function render(view, query = {}) {
  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("h1", {}, "Settings"))));

  const st = await api("/api/status").catch(() => ({}));

  // The cognitive model: four groups answering "what am I configuring?". A group's `blurb` says
  // why those sections belong together. `nav` is the short chip label; `title` is the section
  // heading (and TOC text). Intelligence leads because LLM endpoints are the first-run critical
  // path.
  //
  // ONE EXPLANATION PER SECTION. The page used to stack three: the group blurb, a section
  // `desc`, and the mounted panel's own intro — all three between the h1 and the first control,
  // saying the same thing in different words ("Provider connections, the model catalog…" then
  // "Model transports only — the scheduler is the only harness…"). The panel owns its intro,
  // because it renders wherever the panel is mounted and the routine page shows the same panels;
  // so `desc` survives only where the panel has none, which today is Server alone.
  const GROUPS = [
    { label: "Intelligence",
      blurb: "Where your routines get their reasoning — the providers they call and the models they pick from.",
      sections: [
        { id: "endpoints", nav: "Endpoints", title: "LLM endpoints",
          fill: (v) => renderEndpoints(v) },
        { id: "decisions", nav: "Decisions", title: "Decision endpoints",
          fill: (v) => renderDecisions(v) },
      ] },
    { label: "Connections",
      blurb: "External accounts and machines the scheduler signs into on your behalf.",
      sections: [
        { id: "github", nav: "GitHub", title: "GitHub",
          fill: (v) => renderGithub(v, query) },
        { id: "connections", nav: "Connections", title: "Connections",
          fill: (v) => renderConnections(v) },
        { id: "machines", nav: "Machines", title: "Machines",
          fill: (v) => renderMachines(v) },
      ] },
    { label: "Code",
      blurb: "The Git repository that defines the scheduler itself. (The shared library repo has no settings surface — the library-sync routine manages it.)",
      sections: [
        { id: "source", nav: "Source", title: "Source repository",
          fill: (v) => renderSource(v) },
      ] },
    { label: "This instance",
      blurb: "The secret store, this server process, how the console reaches you, and how it looks in this browser.",
      sections: [
        { id: "secrets", nav: "Secrets", title: "Secrets",
          fill: (v) => renderSecrets(v) },
        { id: "server", nav: "Server", title: "Server",
          desc: "Runtime configuration for this process, plus a graceful restart.",
          fill: (v) => Promise.all([renderServerConfig(v), renderServer(v)].filter(Boolean)) },
        { id: "notifications", nav: "Notifications", title: "Notifications",
          fill: (v) => { v.append(renderNotifications()); } },
        { id: "appearance", nav: "Appearance", title: "Appearance",
          fill: (v) => { v.append(themeChoice()); } },
      ] },
  ];

  // Section nav - a visible location indicator, grouped to mirror the page. The active section is
  // in the URL (#/settings?section=endpoints), so a deep link / reload lands on the same section.
  const secNav = el("div", { class: "filterbar settings-nav" });
  view.append(secNav);
  // On a phone the SAME eleven chips and four eyebrows flow into a four-line jumble where a
  // separator lands mid-line and the "Connections" eyebrow sits beside the "Connections" chip
  // — the only navigation a 20 000px page has, unreadable as a structure. The groups are an
  // <optgroup> each: same destinations, same deep links, one control.
  const narrow = !window.matchMedia("(min-width: 861px)").matches;
  const secSel = !narrow ? null : el("select", { "aria-label": "settings section" },
    GROUPS.map((g) => el("optgroup", { label: g.label },
      g.sections.map((s) => el("option", { value: s.id }, s.nav)))));
  const goSection = (id, smooth = true) => {
    setQuery({ section: id });
    document.getElementById(`sec-${id}`)?.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
    secNav.querySelectorAll(".tag").forEach((b) => b.classList.toggle("on", b.dataset.sec === id));
    if (secSel) secSel.value = id;
  };
  if (secSel) {
    secSel.onchange = () => goSection(secSel.value);
    secNav.append(el("span", { class: "lbl" }, "section"), secSel);
  } else {
    for (const g of GROUPS) {
      secNav.append(el("span", { class: "lbl" }, g.label));
      for (const s of g.sections) {
        const go = () => goSection(s.id);
        const b = el("span", { class: "tag click", onclick: go, ...asButton(go) }, s.nav);
        b.dataset.sec = s.id;
        secNav.append(b);
      }
    }
  }

  // -- first-run setup banner -----------------------------------------------------
  if (st.needs_setup) {
    const banner = el("div", { class: "panel warn", style: "margin-bottom:14px" });
    const done = el("button", { class: "btn small primary" }, "finish setup");
    done.onclick = () => act(done, async () => {
      await api("/api/setup/complete", { method: "POST" });
      banner.remove();
    }, "setup complete - no more first-run redirect");
    banner.append(
      el("strong", {}, "First-run setup"),
      el("div", { class: "muted mt small" },
        "Add a model provider (LLM endpoints, at the top), connect GitHub, and point at your repos - ",
        "Test each remote. When you're set:"),
      el("div", { class: "row mt" }, done));
    view.append(banner);
  }

  // -- groups, in DOM order: each group prints its eyebrow + blurb, then its sections. Every
  // section appends its <h2 id="sec-…"> and a description, then its module fills the panel below
  // (called un-awaited so all the panel data loads in parallel while DOM order stays fixed).
  const fills = [];
  GROUPS.forEach((g, gi) => {
    view.append(el("div", { class: "set-group", style: gi ? "margin-top:26px" : "" },
      el("div", { class: "kicker" }, g.label),
      el("div", { class: "set-groupblurb muted small" }, g.blurb)));
    for (const s of g.sections) {
      view.append(...settingsSection({ title: s.title, id: s.id }, s.desc));
      const p = s.fill(view);
      if (p) fills.push(p);
    }
  });

  // The section fills load in parallel - every panel was appended above in its final DOM order,
  // so each async render only fills its own box. Wait for all before the deep-link jump so the
  // anchor lands on settled heights.
  await Promise.all(fills);

  // Land on the requested section (deep link / reload); otherwise just highlight the first chip.
  if (query.section) goSection(query.section, false);
  else secNav.querySelector(".tag")?.classList.add("on");
}
