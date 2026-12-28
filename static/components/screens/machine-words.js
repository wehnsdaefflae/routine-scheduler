// The virtual machine in words, for the dock and its page: its states, whose a user is, and why a
// screen cannot be shown now.

/** Whose user this is: the routine's slug, or the conversation's / background task's with what it is. */
export function ownerLabel({ owner, user }) {
  if (owner?.kind === "conversation") return `${owner.slug} · conversation`;
  if (owner?.kind === "background") return `${owner.slug} · background task`;
  return owner?.slug || user || "";
}

/** The reason there is no picture of `row`'s screen, "" when there is one to connect to. */
export function whyNoScreen(machine, row) {
  switch (machine.state) {
    case "running": break;
    case "off": return "The machine is off. It starts when a run needs it, or when a screen is opened.";
    case "starting": return "The machine is starting. The screen can be shown once it is up.";
    case "suspending": return "The machine is being suspended: nobody needs it right now.";
    case "suspended": return "The machine is suspended, because nobody needs it right now. Opening the "
      + "screen wakes it.";
    case "failed": return `The machine failed${machine.last_error ? `: ${machine.last_error}` : ""}`;
    default: return `The machine's state is unknown${machine.error ? `: ${machine.error}` : ""}`;
  }
  if (!machine.viewable) return "Screens cannot be shown: the address they are served from is not set "
    + "(Settings, Server, machine screen (noVNC) URL).";
  return row.screen ? "" : `${ownerLabel(row)} has no screen open right now.`;
}
