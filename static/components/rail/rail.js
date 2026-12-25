// The side rail of the run view and the conversation view: named sections, each a caption that folds
// the bodies under it. The fold is remembered per browser under the section's name alone, so a
// section folded in one view is folded in the other.

import { asButton, el, storage } from "/static/lib/util.js";

const foldKey = (name) => `rail:${name}`;

/** An empty rail in `container`. A section named in `closedByDefault` starts folded until the reader
 *  folds or unfolds it. */
export function createRail(container, { closedByDefault = [] } = {}) {
  const sections = new Map();   // name → { caption, bodies, hidden }

  function isClosed(name) {
    const kept = storage.get(foldKey(name));
    return kept ? kept === "closed" : closedByDefault.includes(name);
  }

  function paint(name) {
    const { caption, bodies, hidden } = sections.get(name);
    const closed = isClosed(name);
    caption.classList.toggle("closed", closed);
    caption.hidden = hidden;
    for (const body of bodies) body.hidden = closed || hidden;
  }

  return {
    has: (name) => sections.has(name),

    /** Append a section; returns its body, or its bodies when there are several. A body that is
     *  already in the document moves under its caption. */
    add(name, ...bodies) {
      const flip = () => {
        storage.set(foldKey(name), isClosed(name) ? "open" : "closed");
        paint(name);
      };
      const caption = el("div", { class: "rail-cap", "data-rail": name, title: "collapse / expand",
                                  onclick: flip, ...asButton(flip) }, name);
      sections.set(name, { caption, bodies, hidden: false });
      container.append(caption, ...bodies);
      paint(name);
      return bodies.length === 1 ? bodies[0] : bodies;
    },

    /** Show or hide a whole section, for one that appears only while it holds something. */
    toggle(name, visible) {
      const section = sections.get(name);
      if (!section) return;
      section.hidden = !visible;
      paint(name);
    },

    /** Move a section to the head of the rail, for one added late that should lead. */
    lead(name) {
      const section = sections.get(name);
      const first = container.querySelector(":scope > .rail-cap");
      if (section && first && first !== section.caption) {
        first.before(section.caption, ...section.bodies);
      }
    },
  };
}
