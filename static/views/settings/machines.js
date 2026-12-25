// Settings → Machines: the SSH hosts a routine can act on — each with its state, a live test and its
// controls — above the form that edits one by hand. The set-up wizard is machine-wizard.js.

import { api } from "/static/data/api.js";
import { machineForm } from "/static/views/settings/machine-form.js";
import { openMachineWizard } from "/static/views/settings/machine-wizard.js";
import { deleteButton, panelSection, rowTable, runCheck } from "/static/views/settings/panel.js";
import { el } from "/static/lib/util.js";

export function renderMachines(view) {
  return panelSection(view, "/api/settings/machines", ["60%", "85%"], (box, d, reload) => {
    const taken = d.machines.map((m) => m.name);
    const setUp = (machine = null) => openMachineWizard({ machine, taken, onChanged: reload });
    const form = machineForm(reload);
    const edit = (m) => {
      form.fill(m);
      box.scrollIntoView({ behavior: "smooth", block: "end" });
    };
    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:6px" },
        "SSH hosts a routine can act on (a GPU box, a build server). “Set up a machine” walks ",
        "through it: the scheduler pins the host key, creates the login key, puts it on the box ",
        "and tests the connection. Then bind the machine on a routine's page."),
      d.machines.length ? rowTable(d.machines.map((m) => machineRow(m, { setUp, edit, reload })))
        : el("div", { class: "muted small", "data-mach-empty": "" }, "no machines yet"),
      el("div", { class: "row mt" }, el("button", { class: "btn primary", "data-mach-wizard-open": "",
        onclick: () => setUp() }, "+ set up a machine")),
      form.node);
  });
}

function machineRow(m, { setUp, edit, reload }) {
  const line = el("span", { class: "small mono" });
  const test = el("button", { class: "btn small" }, "test");
  const url = `/api/settings/machines/${encodeURIComponent(m.name)}`;
  test.onclick = () => runCheck(test, line, "testing…", async () => {
    const r = await api(`${url}/test`, { method: "POST" });
    // the test also asks the box who its login is, which the row states
    if (r.ok && r.privileged !== m.privileged) reload();
    return { ok: r.ok, text: r.ok ? "✓ reachable" : `✗ ${r.error}`, title: (r.warnings || []).join("; ") };
  });
  const missing = [m.has_host_key ? null : "no host key",
    m.has_key ? null : m.key_var ? `key ${m.key_var} unset` : "no key_var"].filter(Boolean);
  return el("tr", { "data-mach": m.name },
    el("td", {}, el("strong", {}, m.name),
      m.description ? el("div", { class: "muted small" }, m.description) : null,
      m.share ? el("div", { class: "muted small mono" }, `mnt/${m.name}/ ← ${m.share}`) : null,
      m.exclusive ? el("div", { class: "muted small" }, "exclusive · submitted jobs queue, one at a time") : null,
      loginRights(m)),
    el("td", { class: "muted small mono" }, `${m.user}@${m.host}:${m.port}`),
    el("td", { class: "small" }, missing.length
      ? missing.map((what) => el("span", { class: "small", style: "color:var(--warn)" }, what))
      : el("span", { style: "color:var(--ok)" }, "✓ ready")),
    el("td", {}, el("div", { class: "row" }, test,
      el("button", { class: "btn small", title: "create or reuse its login key and put it on the box",
        onclick: () => setUp(m) }, "set up access"),
      el("button", { class: "btn small", onclick: () => edit(m) }, "edit"),
      deleteButton({ path: url, ask: `Delete machine ${m.name}?`,
        said: `machine ${m.name} deleted`, reload })), line));
}

/** Who the login is, as the box last said. Root — or never asked, which counts as root — puts every
 *  run holding the machine under its routine's root command check. */
function loginRights(m) {
  const [who, text] = m.privileged === false ? ["user", `unprivileged login (${m.privilege_why})`]
    : m.privileged ? ["root", `root login (${m.privilege_why}) · routines holding it check their commands`]
      : ["unknown", "login rights not probed yet (test finds out) — treated as root"];
  return el("div", { class: "muted small", "data-mach-privilege": who }, text);
}
