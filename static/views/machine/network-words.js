// What a network rule means, in sentences. Every fact in them comes from the server's reading of the
// rule (`reach`); nothing here judges an entry.

import { plural } from "/static/lib/format.js";

const NAMED = 6;           // entries a sentence names before it only counts the rest

export const MODES = {
  allow: { title: "Allow only what is listed",
    means: "Commands reach the entries in the list and nothing else. With an empty list they reach "
      + "nothing at all." },
  block: { title: "Block what is listed",
    means: "Commands reach everything except the entries in the list: the internet, and the home "
      + "network with every service in it." },
};

function names(entries) {
  const some = entries.slice(0, NAMED);
  const rest = entries.length - some.length;
  if (rest) return `${some.join(", ")} and ${rest} more`;
  return some.length < 2 ? some.join("") : `${some.slice(0, -1).join(", ")} and ${some.at(-1)}`;
}

/** The preview: what a routine in the machine can and cannot reach. */
export function reachSentence({ mode, effective, nothing, everything }) {
  if (nothing) return "With this rule a routine in the machine can reach nothing at all: no website, no "
    + "model and no service in the home network.";
  if (everything) return "With this rule a routine in the machine can reach everything: the internet, and "
    + "the home network with every service in it, this console included.";
  return mode === "allow"
    ? `With this rule a routine in the machine can reach ${names(effective)}, and cannot reach anything `
      + "else, neither on the internet nor in the home network."
    : "With this rule a routine in the machine can reach the internet and the home network, this console "
      + `included, and cannot reach ${names(effective)}.`;
}

const GATEWAY = {
  reachable: "can be reached",
  unreachable: "cannot be reached",
  undecided: "depends on the address its name has when the rule is applied",
};

/** One model gateway under the rule. */
export const gatewayWords = (gateway) =>
  `${gateway.name} (${gateway.entry}) ${GATEWAY[gateway.verdict]}${gateway.warning
    ? `: ${gateway.warning}` : ""}`;

/** What a switch to `mode` changes for this list, asked before it is made. */
export function switchQuestion(mode, entries) {
  const listed = entries.length ? names(entries) : "";
  const change = mode === "block"
    ? "Becomes reachable: everything that is not listed, which is the internet and the home network with "
      + `every service in it, this console included. ${listed ? `Becomes unreachable: ${listed}.`
        : "The list is empty, so nothing stays blocked."}`
    : `${listed ? `Becomes reachable: ${listed}. ` : ""}Becomes unreachable: everything that is not `
      + `listed, on the internet and in the home network.${listed ? ""
        : " The list is empty, so nothing at all can be reached."}`;
  return `Switch to “${MODES[mode].title.toLowerCase()}”? ${change} Nothing changes in the machine until `
    + "you save the rule.";
}

/** What the machine itself says it applies, beside the rule that is saved: `{ tone, text }`. */
export function inForce(machine, saved) {
  const net = machine.network;
  if (machine.state === "unknown" || !net) {
    return { tone: "warn", text: "What the machine applies right now is unknown: "
      + `${machine.error || "it did not say"}.` };
  }
  const why = net.error || machine.settings_error;
  if (why) return { tone: "err", text: `The machine cannot apply a rule, so its commands reach nothing: ${why}` };
  if (!net.applied) return { tone: "", text: "The machine has not applied a rule yet. It does so when it is "
    + "next used, and reaches nothing before that." };
  const rule = `“${(MODES[net.mode]?.title || net.mode).toLowerCase()}” with ${plural(net.entries, "entry", "entries")}`;
  if (net.mode !== saved.mode || net.entries !== saved.entries.length) {
    return { tone: "warn", text: `The machine still applies another rule: ${rule}.` };
  }
  const unresolved = net.unresolved || [];
  return unresolved.length
    ? { tone: "warn", text: `The machine applies ${rule}. No address was found for ${names(unresolved)}, so `
        + `${unresolved.length === 1 ? "that entry does" : "those entries do"} nothing right now.` }
    : { tone: "", text: `The machine applies ${rule}.` };
}
