// Settings → Server, the runtime knobs of config.yaml. What is fixed at install (homes, bind
// address, port, the auth token) is not here.

import { api } from "/static/data/api.js";
import { field } from "/static/views/settings/fields.js";
import { panelSection } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

const SANDBOX_MODES = ["strict", "permissive", "off"];

export function renderServerConfig(view) {
  return panelSection(view, "/api/settings/server", ["50%", "70%"], (box, c) => {
    const address = (value, placeholder) => el("input", { type: "text", value: value || "",
      placeholder, style: "width:100%;max-width:420px" });
    const count = (value) => el("input", { type: "number", min: "1", value: String(value), style: "width:90px" });
    const about = (...words) => el("div", { class: "faint small", style: "margin-top:6px" }, ...words);
    const sandboxSel = el("select", {}, SANDBOX_MODES.map((mode) => el("option", {}, mode)));
    sandboxSel.value = c.sandbox;
    const runsIn = count(c.max_concurrent_runs);
    const rescanIn = count(c.registry_rescan_s);
    const githubIn = address(c.github_client_id, "default: the gh CLI's client id");
    const browserIn = address(c.browser_view_url, "http://host:6080/vnc.html");
    const brokerIn = address(c.desktop_broker_url, "http://172.30.7.20:8790");
    const desktopIn = address(c.desktop_view_url, "http://172.30.7.20:6080/vnc.html");
    const save = el("button", { class: "btn small primary" }, "save server settings");
    save.onclick = () => act(save, async () => {
      const r = await api("/api/settings/server", { method: "PUT", body: {
        sandbox: sandboxSel.value, max_concurrent_runs: Number(runsIn.value),
        registry_rescan_s: Number(rescanIn.value), github_client_id: githubIn.value.trim(),
        browser_view_url: browserIn.value.trim(), desktop_broker_url: brokerIn.value.trim(),
        desktop_view_url: desktopIn.value.trim() } });
      toast(r.restart_for?.length ? "server settings saved — restart to resize concurrency" : "server settings saved");
    });
    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:8px" },
        "Runtime knobs in config.yaml. The sandbox mode applies to the next util call and the ",
        "rescan cadence to the next scan; max concurrent runs sizes the run pool at startup, so it ",
        "needs a restart (below). Homes, bind, port, and the auth token stay install-time."),
      el("div", { class: "field-row" }, field("util sandbox", sandboxSel),
        field("max concurrent runs", runsIn), field("registry rescan (s)", rescanIn)),
      el("div", { class: "field-row" }, field("github OAuth client id", githubIn)),
      el("div", { class: "field-row" }, field("browser screen (noVNC) URL", browserIn)),
      about("browser screen: the noVNC page showing the shared signed-in browser the routines ",
        "drive. Set it and a Browser section appears in the nav with a live preview in the ",
        "right rail; leave it empty and neither is shown."),
      el("div", { class: "field-row" }, field("desktop broker URL", brokerIn),
        field("desktop screen (noVNC) URL", desktopIn)),
      about("agent desktops: the broker that runs one desktop per routine, and the noVNC page their ",
        "screens are served from. Set both and a Desktops section appears in the nav, with a ",
        "preview of the busiest desktop beside the browser's; the screens open with the ",
        "DESKTOP_OPERATOR_TOKEN secret and the fleet with DESKTOP_VM_TOKEN as well."),
      el("div", { class: "row mt" }, save),
      about("sandbox: strict = refuse to run a util unsandboxed · permissive = jail when the kernel ",
        "allows, warn and run bare otherwise · off = never jail"));
  });
}
