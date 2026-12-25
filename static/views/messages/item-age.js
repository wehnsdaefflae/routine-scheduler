// The age line on an item's card: how long the instance has known the item, from the server's
// `first_seen` stamp (items/firstseen.py). The card's origin line cannot say it — for a finding or a
// decision that date is the report's, which every self-audit run rewrites.

import { el } from "/static/lib/util.js";

const DAY_MS = 86400000;

/** Whole days since `iso`, or null when it names no date. */
function ageDays(iso) {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : Math.max(0, Math.floor((Date.now() - t) / DAY_MS));
}

/** `14d` / `3mo` / `2.1y`: an age at the scale a backlog is read at. */
function ageLabel(days) {
  if (days < 60) return `${days}d`;
  if (days < 730) return `${Math.round(days / 30)}mo`;
  return `${(days / 365).toFixed(1)}y`;
}

/** The line, or null for an item without a stamp: "0d" would claim it arrived today. An item that
 *  already existed when stamping began (`first_seen_or_earlier`) has only a FLOOR, and both the age
 *  and the date say so. */
export function itemAge(item) {
  const iso = String(item.first_seen || "");
  const days = ageDays(iso);
  if (days === null) return null;
  const floor = Boolean(item.first_seen_or_earlier);
  const date = iso.slice(0, 10);
  return el("div", {
    class: "faint small mt",
    style: "display:flex;gap:8px;flex-wrap:wrap",
    "data-first-seen": iso,
    "data-first-seen-floor": floor ? "1" : "0",
    title: floor
      ? `first seen on or before ${iso} — this item already existed when the instance began `
        + "stamping items, so its true first sight is unknown and this is the oldest date it "
        + "can be proven to predate"
      : `first seen ${iso} — the instance watched this item arrive`,
  },
    el("span", {}, "age"),
    el("strong", {}, `${ageLabel(days)} old${floor ? " or more" : ""}`),
    el("span", { class: "faint" }, floor ? `since ${date} or earlier` : `since ${date}`));
}
