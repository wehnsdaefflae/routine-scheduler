// Re-read when a RUN FINISHES, and on nothing else the bus carries: what the development views read
// moves only when a run's usage record lands, which is at its finish. `llm_task` and `llm_process`
// fire several times a second while a run works and can change none of it.

const DEBOUNCE_MS = 3000;   // a lane chain finishing three members in a row costs one read

/** Call `reload` after a run finishes — only `slug`'s own, when given — and after the stream was
 *  down, when a finish may have been missed. Returns the disposer for the view's teardown: after it
 *  no timer and no listener remain. */
export function onRunFinished(reload, { slug = "" } = {}) {
  let timer = null;
  const onBus = (e) => {
    const ev = e?.detail || {};
    if (ev.event !== "run_finished" && ev.event !== "reconnect") return;
    if (slug && ev.event === "run_finished" && !String(ev.run_id || "").startsWith(`${slug}:`)) return;
    clearTimeout(timer);
    timer = setTimeout(reload, DEBOUNCE_MS);
  };
  window.addEventListener("rsched-bus", onBus);
  return () => { window.removeEventListener("rsched-bus", onBus); clearTimeout(timer); };
}
