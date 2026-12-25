// The answer boxes of the open cards in reading order: what ↑ and ↓ move through, and where the
// focus goes once one is answered.

/** An empty order. Every move is relative to the box itself, never to a remembered position: an
 *  answered box leaves the order and shifts the ones after it. */
export function answerOrder() {
  let boxes = [];
  const places = new WeakMap();   // box -> where it stood when it was added
  const focusAt = (i) => {
    const box = boxes[Math.max(0, Math.min(boxes.length - 1, i))];
    if (box) { box.focus(); box.scrollIntoView({ block: "center", behavior: "smooth" }); }
  };
  return {
    clear() { boxes = []; },
    add(box) { places.set(box, boxes.length); boxes.push(box); },
    first() { focusAt(0); },
    move(box, step) { focusAt(boxes.indexOf(box) + step); },
    /** Take an answered box out and go on to the one after it. A repaint while the answer was in
     *  flight has replaced it by another box of the same draft key, or settled its card: the place
     *  it had is then where the next one stands. */
    leave(box) {
      const at = boxes.findIndex((b) => b.dataset.persist === box.dataset.persist);
      if (at >= 0) boxes.splice(at, 1);
      focusAt(at >= 0 ? at : places.get(box));
    },
  };
}
