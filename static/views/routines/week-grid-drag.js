// Dragging a bar of the week strip (week-grid.js). One gesture, four moves, told apart by where it is
// dropped:
//   on a sibling bar of its row   → reorder the lane, before or after by the half of the bar
//   on another lane's row         → join that lane, leaving the present one
//   on the strip below            → leave the lane
//   along its own row             → re-time: the LANE's schedule on a scheduled lane's row, otherwise
//                                   the routine's own
// Every one is a change of timing alone. This module owns the gesture; what a move does is the
// caller's (week-drops.js).
//
// From the press on, the strip holds its redraws (`active()`): the gesture names its row by index, and
// a redraw could put another row there.

import { fmtWeekdayTime } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const DRAG_MIN_PX = 5;        // pointer travel before a press becomes a drag (below: a click)
const SNAP_MS = 5 * 60_000;   // a re-timed fire snaps to 5 minutes
const BAR_PAD = 4;            // a skinny bar is a wider target than it is drawn (svg px)

/**
 * Wire the gesture into `host`. `handlers` is { reorder(lane, slug, targetSlug, after),
 * join(lane, slug, fromLane), leave(lane, slug), reschedule(slug, when), rescheduleLane(lane, when) };
 * `onSettle()` follows every gesture, dropped or not. Returns `setLayout(layout)`, to be called with
 * each drawing ({ svg, rows: [{ row, y, rowbg }], hits, span, W, headH, rowH }), and `active()`.
 */
export function weekDrag(host, handlers, onSettle) {
  let layout = null;
  let gesture = null;         // the press (and, past the threshold, the drag); null when idle
  let suppressClick = false;  // a drag's own release must not fire the bar's <a> navigation

  const tip = el("div", { class: "wg-dragtip", hidden: true });
  const zone = el("div", { class: "wg-dropzone", hidden: true },
    "⏏ drop here to remove from its lane");

  // A drag that ends on an <a>-wrapped bar would also navigate — swallow that one click.
  host.addEventListener("click", (e) => {
    if (!suppressClick) return;
    suppressClick = false;
    e.preventDefault();
    e.stopPropagation();
  }, true);

  // That click comes in the same task as the pointerup, on the nearest common ancestor of press and
  // release — outside this strip when the release is, where the listener above never sees it. The flag
  // lives for that dispatch alone, or it would swallow the next real click.
  function swallowReleaseClick() {
    suppressClick = true;
    setTimeout(() => { suppressClick = false; });
  }

  function setLayout(l) {
    layout = l;
    host.append(tip, zone);   // the redraw dropped them
    l.svg.addEventListener("pointerdown", down);
  }

  const toSvg = (e) => {
    const r = layout.svg.getBoundingClientRect();
    const k = layout.W / r.width;   // uniform scale (viewBox width ↔ css width)
    return { sx: (e.clientX - r.left) * k, sy: (e.clientY - r.top) * k };
  };
  const geom = (h) => ({ x: parseFloat(h.rect.getAttribute("x")),
                         w: parseFloat(h.rect.getAttribute("width")),
                         h: parseFloat(h.rect.getAttribute("height")) });
  const rowAt = (sy) => {
    const i = Math.floor((sy - layout.headH) / layout.rowH);
    return i >= 0 && i < layout.rows.length ? i : -1;
  };
  const barUnder = (rowIdx, sx, notSlug) => {
    let best = null, bestD = Infinity;
    for (const h of layout.hits) {
      if (h.rowIdx !== rowIdx || h.slug === notSlug) continue;
      const g = geom(h);
      if (sx < g.x - BAR_PAD || sx > g.x + g.w + BAR_PAD) continue;
      const d = Math.abs(sx - (g.x + g.w / 2));
      if (d < bestD) { bestD = d; best = h; }
    }
    return best;
  };
  const snap = (ms) => Math.round(ms / SNAP_MS) * SNAP_MS;

  function down(e) {
    if (e.button !== 0 || gesture || !layout) return;
    const hit = layout.hits.find((h) => h.rect === e.target);
    if (!hit) return;
    const { sx, sy } = toSvg(e);
    gesture = { hit, x0: e.clientX, y0: e.clientY, sx0: sx, sy0: sy, live: false, action: null };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cleanup);   // no click follows a cancelled pointer
    window.addEventListener("keydown", key);
  }

  function begin() {
    const { hit } = gesture;
    gesture.live = true;
    host.classList.add("wg-dragging");
    gesture.ghost = hit.rect.cloneNode(false);
    gesture.ghost.classList.add("wg-ghost");
    layout.svg.append(gesture.ghost);
    tip.hidden = false;
    const from = layout.rows[hit.rowIdx].row.lane;
    if (from) {   // leaving is only meaningful for a bar that is IN a lane
      const hostR = host.getBoundingClientRect(), svgR = layout.svg.getBoundingClientRect();
      zone.style.top = `${svgR.bottom - hostR.top}px`;
      zone.style.height = `${Math.max(28, hostR.bottom - svgR.bottom)}px`;
      zone.hidden = false;
    }
  }

  // What would dropping HERE do? One resolver feeds both the live tip and the drop itself.
  function resolve(e) {
    const { hit } = gesture;
    const src = layout.rows[hit.rowIdx].row;
    if (!zone.hidden) {
      const zr = zone.getBoundingClientRect();
      if (e.clientY >= zr.top && e.clientY <= zr.bottom && e.clientX >= zr.left && e.clientX <= zr.right)
        return { type: "leave", lane: src.lane,
                 tip: `${hit.name} → leave ⛓ ${src.lane.name}` };
    }
    const { sx, sy } = toSvg(e);
    const t = rowAt(sy);
    if (t < 0) return { type: "none", tip: "✕" };
    const target = layout.rows[t].row;
    if (t !== hit.rowIdx) {
      if (target.lane && !target.lane.members.includes(hit.slug))
        return { type: "join", lane: target.lane, from: src.lane,
                 tip: `${hit.name} → join ⛓ ${target.lane.name}` };
      return { type: "none", tip: "✕" };
    }
    const sib = src.lane ? barUnder(t, sx, hit.slug) : null;
    if (sib) {
      const g = geom(sib);
      const after = sx > g.x + g.w / 2;
      return { type: "reorder", lane: src.lane, targetSlug: sib.slug, after,
               tip: `${hit.name} → ${after ? "after" : "before"} ${sib.name} in ⛓ ${src.lane.name}` };
    }
    const moved = ((sx - gesture.sx0) / layout.W) * layout.span;
    const when = new Date(snap(hit.start + moved));
    if (src.lane?.cron) {
      return { type: "reschedule-lane", lane: src.lane, when,
               tip: `⛓ ${src.lane.name} → ${fmtWeekdayTime(when)}` };
    }
    return { type: "reschedule", when, tip: `${hit.name} → ${fmtWeekdayTime(when)}` };
  }

  function move(e) {
    if (!gesture) return;
    // No button held any more: the release happened where no pointerup reached this page (over
    // another window, under a context menu). The gesture is over — left open, it would hold
    // every re-render of the strip until a reload.
    if (!e.buttons) { cleanup(); return; }
    if (!gesture.live) {
      if (Math.hypot(e.clientX - gesture.x0, e.clientY - gesture.y0) < DRAG_MIN_PX) return;
      begin();
    }
    e.preventDefault();
    const action = gesture.action = resolve(e);
    // ghost: follows time along the own row, snaps onto the target row for membership moves
    const { sx, sy } = toSvg(e);
    const g0 = geom(gesture.hit);
    gesture.ghost.setAttribute("x", sx - (gesture.sx0 - g0.x));
    const t = rowAt(sy);
    const rowY = t >= 0 ? layout.rows[t].y : layout.rows[gesture.hit.rowIdx].y;
    gesture.ghost.setAttribute("y", rowY + layout.rowH / 2 - g0.h / 2);
    for (const r of layout.rows)
      r.rowbg.classList.toggle("wg-drop-ok",
        (action.type === "join" && r.row.lane === action.lane)
        || (action.type === "reorder" && r.row === layout.rows[gesture.hit.rowIdx].row));
    zone.classList.toggle("armed", action.type === "leave");
    tip.textContent = action.tip;
    const hostR = host.getBoundingClientRect();
    tip.style.left = `${e.clientX - hostR.left + 14}px`;
    tip.style.top = `${e.clientY - hostR.top - 26}px`;
  }

  function up() {
    if (!gesture) return;
    const { live, action, hit } = gesture;
    cleanup();
    if (!live) return;            // a plain click — let the bar's link do its thing
    swallowReleaseClick();
    if (!action || action.type === "none") return;
    const { type, lane, when } = action;
    if (type === "reorder") handlers.reorder(lane, hit.slug, action.targetSlug, action.after);
    else if (type === "join") handlers.join(lane, hit.slug, action.from);
    else if (type === "leave") handlers.leave(lane, hit.slug);
    else if (type === "reschedule-lane") handlers.rescheduleLane(lane, when);
    else handlers.reschedule(hit.slug, when);
  }

  // Escape abandons a drag with the button still down; the release, whenever it comes, still
  // ends a drag and must not navigate.
  function key(e) {
    if (e.key !== "Escape" || !gesture) return;
    if (gesture.live) {
      window.addEventListener("pointerup", swallowReleaseClick, { once: true, capture: true });
    }
    cleanup();
  }

  function cleanup() {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", cleanup);
    window.removeEventListener("keydown", key);
    gesture?.ghost?.remove();
    for (const r of layout?.rows || []) r.rowbg.classList.remove("wg-drop-ok");
    host.classList.remove("wg-dragging");
    tip.hidden = true;
    zone.hidden = true;
    zone.classList.remove("armed");
    gesture = null;
    // never inside the release's dispatch: a redraw there detaches the bar its click is for
    setTimeout(onSettle);
  }

  return { setLayout, active: () => !!gesture };
}
