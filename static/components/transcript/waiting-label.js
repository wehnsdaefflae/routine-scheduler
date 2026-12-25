// What a run is waiting on, in words. Between a turn's action and its observation it waits on the
// ACTION — a util, a child run, a file — and saying "the model" there would tell the reader the
// wrong thing about where the time goes.

/** The sentence for the action in flight; none in flight means the model has the turn. */
export function waitingLabel(pending) {
  const p = pending;
  if (!p?.kind) return "waiting for the model…";
  if (p.kind === "util") return p.name ? `running util ${p.name}…` : "running a util…";
  if (p.kind === "llm") return "running an LLM subcall…";
  if (["child", "detach", "wait"].includes(p.kind)) return "waiting on child runs…";
  if (p.kind === "ask_user") return "waiting for your answer…";
  return `executing ${p.kind}…`;
}
