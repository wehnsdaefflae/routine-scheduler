// Scroll-follow: a live view sticks to its newest message until the reader scrolls up.

/** Call `pause` when the reader scrolls UP and away from the bottom, `resume` when they are back
 *  within `margin` px of it; returns the teardown. Only an upward move pauses: growing content
 *  pushes the bottom away with no scroll of the reader's, and must not read as one. */
export function followScroll({ margin = 80, pause, resume }) {
  let lastY = window.scrollY;
  const onScroll = () => {
    const y = window.scrollY;
    const up = y < lastY - 1;
    lastY = y;
    const atBottom = window.innerHeight + y >= document.body.scrollHeight - margin;
    if (up && !atBottom) pause();
    else if (atBottom) resume();
  };
  window.addEventListener("scroll", onScroll);
  return () => window.removeEventListener("scroll", onScroll);
}
