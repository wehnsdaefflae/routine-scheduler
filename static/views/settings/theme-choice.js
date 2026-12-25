// Settings → Appearance: the colour theme, dark unless chosen. `auto` is a CHOICE to follow the
// device and not the absence of one, so all three are stored; the inline script in index.html
// applies the stored one before the first paint.

import { el, storage } from "/static/lib/util.js";

const THEME_KEY = "rsched_theme";
const THEMES = [["auto", "follow this device's light or dark setting, on this browser"],
                ["light", "always light, on this browser"], ["dark", "always dark, on this browser"]];

/** The three-way switch; a choice applies at once and is remembered on this browser. */
export function themeChoice() {
  const host = el("div", { class: "theme-toggle", role: "group", "aria-label": "colour theme" });
  const current = () => document.documentElement.dataset.theme || "dark";
  const paint = () => {
    host.replaceChildren(...THEMES.map(([name, why]) => el("button", {
      type: "button", title: why, "aria-pressed": String(current() === name),
      onclick: () => {
        document.documentElement.dataset.theme = name;
        storage.set(THEME_KEY, name);
        paint();
      },
    }, name)));
  };
  paint();
  return host;
}
