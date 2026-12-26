// The answer boxes of the open cards in reading order: what ↑ and ↓ move through, and where the
// focus goes once one is answered.

/** An empty order. Every move is relative to the box itself, never to a remembered position: an
 *  answered box leaves the order and shifts the ones after it. A box whose card was settled another way
 *  — declined, deferred, its change applied — is no longer in the document, and is passed over. */
export function answerOrder() {
  let boxes = [];
  const places = new WeakMap();   // box -> where it stood when it was added
  const drop = () => { boxes = boxes.filter((b) => b.isConnected); };
  const focusAt = (i) => {
    const box = boxes[Math.max(0, Math.min(boxes.length - 1, i))];
    if (box) { box.focus(); box.scrollIntoView({ block: "center", behavior: "smooth" }); }
  };
  return {
    clear() { boxes = []; },
    add(box) { places.set(box, boxes.length); boxes.push(box); },
    first() { focusAt(0); },
    move(box, step) { drop(); focusAt(boxes.indexOf(box) + step); },
    /** Take an answered box out and go on to the one after it. A repaint while the answer was in
     *  flight has replaced it by another box of the same draft key, or settled its card: the place
     *  it had is then where the next one stands. */
    leave(box) {
      const found = boxes.findIndex((b) => b.dataset.persist === box.dataset.persist);
      const at = found >= 0 ? found : places.get(box);
      if (found >= 0) boxes.splice(found, 1);
      const gone = boxes.slice(0, at).filter((b) => !b.isConnected).length;
      drop();
      focusAt(at - gone);
    },
  };
}
