// The run states the console groups by. A view that needs one of these groups imports it here.

/** The run is over: nothing live to tail. */
export const TERMINAL = new Set(["finished", "failed", "aborted"]);

/** The engine is producing turns, or about to: the reader sees "busy". */
export const WORKING = new Set(["running", "starting", "queued"]);
