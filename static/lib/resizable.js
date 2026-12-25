// The console's sidebars: drag to resize, click to hide or show, remembered per browser.
//
// THE INVARIANT that keeps the responsive layouts intact: a sidebar's width is written ONLY as a
// CSS custom property and its hidden state ONLY as a class, never as inline geometry, which would
// win over a media query. Each stylesheet reads the property in its WIDE layout alone, so the
// phone's bottom bar and the narrow icon rail stay in charge of themselves.

import { el, storage } from "/static/lib/util.js";

const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const DRAG_THRESHOLD = 3;   // px of movement that turns a click into a drag
const KEY_STEP = 16;        // px per arrow press

/**
 * Make `grip` — the element on a sidebar's moving border — resize the sidebar on a drag or
 * Left/Right, and hide or show it on a click or Enter/Space; both are stored. Applies the stored
 * state at once.
 *   key          the storage identity
 *   cssVar       the width custom property the stylesheet reads, written on <html>
 *   hiddenClass  the class on <html> while hidden
 *   edge         "right" when the sidebar is left of the grip, "left" when it is right of it
 *   min, max     px bounds of the width
 *   measure      () => the sidebar's rendered width, which a drag starts from
 */
function wireSidebar(grip, { key, cssVar, hiddenClass, edge, min, max, measure }) {
  const root = document.documentElement;
  const wKey = `rsched_sb_${key}_w`;
  const hKey = `rsched_sb_${key}_hidden`;
  const setWidth = (px) => root.style.setProperty(cssVar, `${Math.round(px)}px`);
  const curWidth = () => {
    const v = parseInt(getComputedStyle(root).getPropertyValue(cssVar), 10);
    return Number.isNaN(v) ? measure() : v;
  };
  const isHidden = () => root.classList.contains(hiddenClass);

  function setHidden(hidden) {
    root.classList.toggle(hiddenClass, hidden);
    storage.set(hKey, hidden ? "1" : "0");
    grip.setAttribute("aria-expanded", String(!hidden));
  }

  function persistWidth() {
    storage.set(wKey, String(clamp(curWidth(), min, max)));
  }

  // The drag is tracked on the window, so a fast one that leaves the narrow grip still follows.
  let drag = null;
  function onMove(e) {
    if (!drag) return;
    if (Math.abs(e.clientX - drag.startX) > DRAG_THRESHOLD) drag.moved = true;
    if (isHidden()) return;                     // a hidden rail is not resized, only re-shown
    const d = edge === "right" ? e.clientX - drag.startX : drag.startX - e.clientX;
    setWidth(clamp(drag.startW + d, min, max));
  }
  function onUp() {
    window.removeEventListener("pointermove", onMove);
    const moved = drag && drag.moved;
    drag = null;
    document.body.classList.remove("sb-dragging");
    if (moved && !isHidden()) persistWidth();
    else if (!moved) setHidden(!isHidden());
  }
  grip.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    drag = { startX: e.clientX, startW: measure(), moved: false };
    document.body.classList.add("sb-dragging");
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
    e.preventDefault();
  });

  grip.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { setHidden(!isHidden()); e.preventDefault(); return; }
    if (isHidden()) return;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      const dir = e.key === "ArrowRight" ? 1 : -1;
      const signed = edge === "right" ? dir : -dir;
      setWidth(clamp(curWidth() + signed * KEY_STEP, min, max));
      persistWidth();
      e.preventDefault();
    }
  });

  grip.setAttribute("role", "separator");
  grip.setAttribute("aria-orientation", "vertical");
  grip.setAttribute("aria-label", "resize sidebar — drag, or click to hide and show");
  grip.tabIndex = 0;

  const savedW = parseInt(storage.get(wKey) || "", 10);
  if (!Number.isNaN(savedW)) setWidth(clamp(savedW, min, max));
  setHidden(storage.get(hKey) === "1");
}

// Each sidebar is configured in exactly ONE place, beside the behaviour, so a stylesheet and its
// writer cannot drift apart. A grip is never its sidebar's child: a rail is its own scroll
// container and clips what sits on its border, and outside it the grip holds its place when the
// sidebar is hidden, which is what brings it back.

function gripFor(sidebar, cls, title, opts, place = (grip) => sidebar.after(grip)) {
  const grip = el("div", { class: `sb-grip ${cls}`, title });
  place(grip);
  wireSidebar(grip, { ...opts, measure: () => sidebar.getBoundingClientRect().width });
}

/** The main navigation. Its grip shows, and its width is read, in the wide layout only; it sits at
 *  the end of the page, so it is the last tab stop rather than one before every view. */
export function wireMainNav(topbar) {
  gripFor(topbar, "rail", "drag to resize the navigation · click to hide or show it",
    { key: "rail", cssVar: "--rail-w-set", hiddenClass: "sb-hidden-rail", edge: "right",
      min: 168, max: 340 },
    (grip) => document.body.append(grip));
}

/** A run's or a conversation's side rail (a <details>): `side` is "left" for the index, "right"
 *  for phases and artifacts. Below the width its stylesheet makes columns at, a rail stacks in the
 *  page flow above what it annotates, so there it opens closed. */
export function wireRunRail(rail, side) {
  if (!window.matchMedia("(min-width: 760px)").matches) rail.open = false;
  const left = side === "left";
  gripFor(rail, left ? "runrail-l" : "runrail-r",
    "drag to resize this rail · click to hide or show it",
    { key: left ? "runrail-left" : "runrail-right",
      cssVar: left ? "--runrail-l-set" : "--runrail-r-set",
      hiddenClass: left ? "sb-hidden-runrail-l" : "sb-hidden-runrail-r",
      edge: left ? "right" : "left", min: 180, max: 330 });
}

/** The recipe's file-tree column on a routine's page. */
export function wireRecipeNav(navcol) {
  gripFor(navcol, "pagenav", "drag to resize the file tree · click to hide or show it",
    { key: "pagenav", cssVar: "--pagenav-w-set", hiddenClass: "sb-hidden-pagenav", edge: "right",
      min: 170, max: 420 });
}
