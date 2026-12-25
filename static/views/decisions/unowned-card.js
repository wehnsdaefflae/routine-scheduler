// A report no routine would act on: addressed to nobody, or to a routine that starts no run. Give
// it to a routine — the likely owners are offered, any slug may be typed — or close it.

import { api } from "/static/data/api.js";
import { bandAction, cardHead } from "/static/views/decisions/band-card.js";
import { el, toast, when } from "/static/lib/util.js";

export const UNOWNED = "unowned-report";

export function unownedCard(rec, band) {
  const f = rec.fields || {};
  const pick = el("select", { class: "small", "aria-label": "routine to give it to" },
    ...(f.suggest || []).map((s) => el("option", { value: s }, s)),
    el("option", { value: "" }, "another routine…"));
  const other = el("input", { class: "small mono", placeholder: "routine slug" });
  const syncOther = () => { other.hidden = pick.value !== ""; };
  pick.onchange = syncOther;
  syncOther();
  const route = el("button", { class: "btn small primary" }, "give it to");
  const close = el("button", { class: "btn small" }, "close it");
  const decide = (body, said) => bandAction([route, close], async () => {
    await api(`/api/pending-creations/${rec.id}/materialize`, { method: "POST", body });
    toast(said, 5000);
  }, { ...band, gone: "that report" });
  route.onclick = () => {
    const to = pick.value || other.value.trim();
    if (to) decide({ choice: "route", to }, `${f.report} is ${to}'s now`);
  };
  close.onclick = () => decide({ choice: "close" }, `${f.report} closed`);
  return el("div", { class: "card mt", "data-unowned": f.report || "" },
    cardHead([el("strong", {}, f.report || "?"), ` · no owner for ${f.days} days`],
      route, pick, other, close),
    el("div", { class: "small mt" }, f.title || ""),
    el("div", { class: "faint small" },
      `filed by ${f.from || "?"}`,
      f.to ? ` · addressed to ${f.to}, which starts no run` : " · addressed to nobody",
      " · ", when(rec.created_at), " · ", el("a", { href: "#/items" }, "the items")));
}
