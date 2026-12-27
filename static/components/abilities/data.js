// The abilities panel's vocabulary: the options of every dial and the words for every capability.
//
// A dial's options are the SERVER's levels for its key, value for value and in its order
// (permissions/capabilities.py, permissions/configdial.py), each with its one line of help: an option
// the server refuses is a save that fails, and a held value without an option is a dial that cannot
// show what the routine holds. An option marked `heldOnly` is shown while held and never offered.

export const CONFIRM_OPTIONS = [
  ["always", "on — every create/revise asks you"],
  ["creations", "on — new utils ask; revisions are autonomous"],
  ["never", "on — fully autonomous (selftest-gated)"],
];
export const RULE_CONFIRM_OPTIONS = [
  ["always", "on — every rule change asks you"],
  ["creations", "on — new rules ask, and any that performs an action"],
  ["never", "on — only a rule that performs an action asks"],
];
// A run reads its last run whatever this says, so `none` would change nothing.
export const RUNS_OPTIONS = [
  ["none", "none — the same as last: its previous run", { heldOnly: true }],
  ["last", "last — its previous run only"],
  ["all", "all — every run it keeps (longitudinal work)"],
];
export const REMINDER_OPTIONS = [
  ["none", "none — off: no reminder holds an action"],
  ["local", "local — leaves its own; heeds the shared ones"],
  ["global", "global — as curator: writes the shared ones, and retires a dead row in another routine's store (tally kept)"],
];
export const JOB_OPTIONS = [
  ["off", "off — one recipe, no job list"],
  ["on", "on — keeps jobs; every due job is processed before a run ends"],
];
export const REMIND_CONFIRM_OPTIONS = [
  ["always", "on — every shared reminder it writes asks you"],
  ["creations", "on — new ones ask; revising or deleting doesn't"],
  ["never", "on — fully autonomous (regex-checked)"],
];
// `own_fields` is the knobs whose reach is the routine's own run; `never` adds every field that is not
// sealed. The sealed ones (its authority, models, grants, bindings, claim screen and root check) ask
// at every level.
export const CONFIG_CONFIRM_OPTIONS = [
  ["always", "on — every config change it proposes is your decision"],
  ["own_fields", "on — it applies its OWN budgets, efforts, effort level, retention & the "
    + "ladder's two turn numbers; the rest asks"],
  ["never", "on — it applies any unsealed field of its own config (schedule and outcome included)"],
];

// What the server writes for a setting a saved mapping leaves out.
export const SETTING_DEFAULTS = {
  confirm: "always", rule_confirm: "always", remind_confirm: "always",
  config_confirm: "always",
  runs: "none", reminders: "none", jobs: "off",
};

// What a gated capability MEANS, with an example: a bare action kind tells a reader nothing.
export const ACTION_HELP = {
  write_util: "create or revise the shared global utils every routine can call — e.g. write a "
    + "`pdf-stamp` script once and every routine can sign PDFs from then on",
  remove_util: "retire a global util from the shared library (refused while another util still "
    + "calls it) — e.g. delete a scraper after its site shut down",
  revise_util: "change an existing global util in place, without being able to create new ones",
  memory_read: "read the routine's .memory/ notebook — facts earlier runs paid to learn, "
    + "e.g. \"the API rejects requests without a language header\"",
  memory_write: "add or revise .memory/ notes when reality contradicts an assumption",
  detach: "start a long background job that outlives the current reply — e.g. kick off a "
    + "two-hour bulk conversion, keep chatting, and the result is delivered back when it finishes",
  schedule_run: "arm a one-shot future run of this or a sibling routine — e.g. \"re-check the "
    + "parcel status in 3 days\" instead of waiting for the next scheduled fire",
  write_rule: "author or revise a general rule in the shared library — the text every routine "
    + "holding that rule follows from its next run",
  script: "run the routine's own persistent scripts/<name>.py helpers",
  shell: "run one arbitrary command on the host — the escape hatch around the util library, "
    + "e.g. a quick `git log` no util covers. It runs in the same sandbox a util does; "
    + "anything the routine does twice should become a proper util instead",
  write_recipe: "rewrite this routine's OWN instructions — main.md, stages/ and tuning.yaml. "
    + "Its config (routine.yaml) stays sealed either way. Hold it where refining the recipe "
    + "IS the job; an ordinary routine reports a wrong instruction instead of rewording it",
};
export const UTIL_HELP = {
  discord: "the phone channel: blocking questions mirror to Discord and are answerable in one "
    + "reply — e.g. \"apply to this project? approve / decline\" reaches you away from the console",
  remote: "act on a bound remote machine over SSH — e.g. fetch a file from the NAS or restart "
    + "a service on another box",
};

// The note on a required util the library does not have: its row would otherwise read as satisfied.
export const ABSENT_UTIL = "no util by that name is in the library — every call fails. Only a run "
  + "writes a util, so the act here is unticking this ability.";
// The kind column's word for an entity class, where it is not the class itself.
export const KIND_LABEL = { "fs-write": "write root", "fs-read": "read root", "permission": "conduct" };

