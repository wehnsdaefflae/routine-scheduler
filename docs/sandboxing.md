# Sandboxing — the trust boundary around code execution

A run executes code in three ways: a **global util** from the shared library, a **script** of its
own (`scripts/<name>.py`), and the one-off **`shell` action** behind the `shell` capability. All
three are real subprocesses, and without a boundary of their own each would hold the daemon user's
whole filesystem and network, whatever the engine's file actions refuse. So every such command
runs in a **Landlock jail** scoped to the run's permissions, with only the secrets it declared.

Landlock is the kernel's unprivileged sandbox, and every descendant inherits it: a util that
shells out to `gu <sibling>` stays jailed. "Util" below names the common case; scripts and shell
commands follow the same rules except where the text says otherwise.

| | A library util | A script | A `shell` command |
|---|---|---|---|
| Folders | its `fs:` line, intersected with the run's roots | the run's roots | the run's roots |
| Network | its `net:` line | its `net:` line | open |
| The scheduler's code | none | its `uses: rsched-api` line: the engine's own `rsched` package, read-only | none |
| Secrets | its `secrets:` line, transitively | its `secrets:` line and its `calls:` utils' | none |
| Micro-VM | when its profile selects it | never | never |

## Where it lives

| Module | What it decides |
|---|---|
| `rsched/sandbox/sandbox.py` | the policy: which paths this call sees, and what `sandbox:` does when the kernel cannot jail |
| `rsched/sandbox/landlock.py` | the kernel binding and the wrapper process that closes the jail and execs the command |
| `rsched/sandbox/ownseal.py`, `rsched/sandbox/rootseal.py`, `rsched/sandbox/sealtable.py` | how the routine's own directory is mounted, how a write root over a routine is, and the one table of sealed paths |
| `rsched/permissions/rundepth.py` | which of the routine's earlier runs are readable |
| `rsched/permissions/fsroots.py` | the credential stores no routine may be granted |
| `rsched/sandbox/jailnotes.py` | what the jail decided, as fields on the call's observation |
| `rsched/sandbox/sandboxprofile.py`, `rsched/sandbox/microvm/` | the micro-VM selection and launch |
| `rsched/execution/utils_run.py`, `rsched/execution/scripts.py`, `rsched/execution/shellrun.py` | the three callers: each composes its own jail |
| `rsched/execution/process.py` | `run_jailed`, the one process seam all three go through |
| `rsched/execution/childenv.py` | the command's environment |

The wrapper runs as `python landlock.py '<spec>' -- <command>`. It is always strict: if the jail
cannot be closed it exits 97 and the command never runs. The observation then says the call did not run
and why, and a util is not charged with a failure. Whether to run unjailed is decided in the
daemon's own process, never in the child.

### The engine's own imports

**No scheduler process outside the jail may import from a folder a run can write.** The engine works in the
routine's directory, so the daemon starts it with `python -P`, which leaves the working directory off the
import path (`daemon/engine_process.py`). A run-gate child starts with `-I`. A routine's script does import
the modules beside it, inside the jail.

**No jailed command may change a file the scheduler executes**: its interpreter, its installed packages, its
source, or the uv cache its next package comes from (`sandbox/owncode.py`).

- **Python**: `~/.local/share/uv`, where a host install keeps the Python uv downloaded, is read-only in
  every jail. The image's Python is root's, in `/usr/local`.
- **uv's cache**: jailed commands build their environments in a cache of their own, `~/.cache/rsched-uv`,
  which also holds the Pythons they download. On a host install the scheduler was installed from
  `~/.cache/uv`, so a jail reads that folder and cannot write it. `~/.cache` is then writable entry by
  entry, and a jailed command cannot add a folder directly in it: a tool that wants a new one there needs
  it created once, by hand.
- **Packages**: `link-mode = "copy"` in `pyproject.toml` gives the scheduler files of its own. With uv's
  default they are hard links, which any other environment on the disk could share, a routine's
  `scripts/.venv` included. An environment installed before that setting keeps its links until
  `uv sync --reinstall`.
- **The image**: `/opt/rsched-venv` belongs to the user `rsched-venv`, and the entrypoint installs into it
  as that user, so a run cannot write it even where no jail engages. Its cache is outside HOME, and
  `~/.cache` stays one writable folder.

`rsched postdeploy` reports what is left open as `scheduler-code`. Two things are outside this: a routine
granted the scheduler's checkout may change it, which is what such a grant is for, and where the jail does
not engage a host install's files are only as safe as the user they belong to.

## What a command can see

The policy is rebuilt for every call from the run's effective roots, which are the configured
`fs_read_roots` and `fs_write_roots` plus what was granted for this run. A folder granted while a run
is live therefore applies from its next call.

- **Read and write**: the granted write roots (as the `fs:` line admits them), `/tmp`,
  `/var/tmp`, `/dev`, the unsealed parts of the routine's own directory, and tool state under HOME
  (`~/.cache` without the scheduler's own uv cache, `~/.local/state`, `~/.claude`, `~/.claude.json`).
- **Read and execute**: the granted read roots, the util library, the system trees (`/usr`, `/bin`,
  `/sbin`, `/lib*`, `/etc`, `/opt`, `/run`, `/sys`, `/proc`, `/var/log`), the daemon's Python, and under
  HOME `~/.local/bin`, `~/.local/share/claude`, `~/.local/share/uv`, `~/.gitconfig`, `~/.config/git` and `~/.config/gh`.
- **Shared assets**: where a call gets the run's roots, it also reads the asset directory the operator
  staged for every run (`.control/nopecha-extension` under the routines home), when it exists.
- **Nothing else.** The rest of HOME is invisible: the config directory with its secrets store,
  `~/.credentials`, `~/.ssh`, browser profiles, other programs' data.

Two exposures are accepted. `/proc` is readable because headless Chromium needs it, so keep secrets out
of the daemon's own environment. The GitHub CLI and Claude CLI state is readable because git
and CLI utils need it, so treat those logins as belonging to the toolchain, not to one routine.

### Credential stores cannot be granted

The jail knows no forbidden names: it mounts what the run was granted. What keeps a credential
store out is that no grant may name one. `fsroots` refuses `secrets.env`, `secrets.d/`,
`connections.json`, the push key and `.mounts/` in the config directory, `~/.credentials`, `~/.ssh`,
and any folder containing one of them. `config.yaml` alone may be granted, since it holds
settings and no credential.

- The routine page and an access request **refuse** such a root.
- A `routine.yaml` that already lists one is **reported** by the loader, on the routine's page and in
  `rsched validate`, and the root stays mounted. Removing it silently would break a routine
  with nothing naming the cause.
- A root that reaches a store **only through a symlink** is dropped, with a logged warning, when
  the jail is composed: the link may have been planted after the approval.

### Roots that cannot be read

A dead network mount must not take down calls that never needed it. A **read** root the kernel
cannot stat is dropped from the call. A **write** root it cannot stat refuses the call, because
otherwise a write would land nowhere it was meant to. Both are named on the observation as
`dead_fs_roots`. A write root that merely does not exist is created.

### What the observation says

Landlock gives no reason for a refusal; the command sees a bare permission error. So the
observation adds `run_depth` when earlier runs were withheld, `dead_fs_roots`, and, on a
failed call, `blocked_paths`: paths the call named that exist on the host and that no mounted root
covers, and `carved_roots`: write roots mounted entry by entry (below), when the call printed a permission error. File actions also name the absolute path whenever a relative one resolved outside the working
directory (`engine/actions/pathecho.py`), because a util would resolve the same string elsewhere.

## The `fs:` line

A library util's header says which folders it needs. An undeclared line means none, and a util
without the line is refused at save.

| Declaration | What it mounts |
|---|---|
| `fs: none` | nothing beyond the base above and the routine's own directory |
| `fs: roots` | the run's granted roots, minus every private store |
| `fs: ro <path>`, `fs: rw <path>` | a private store the util reaches by itself, such as a messenger's session directory |

Entries combine (`fs: roots, rw $SIGNAL_SESSION_DIR`) and resolve transitively over `calls:`. `~` and
`$VAR` are resolved from the daemon's environment, never the run's: a run that could set the variable
could aim the mount.

**A declaration only subtracts.** A named path is mounted only when a root the run already holds
covers it, compared with symlinks resolved; `rw` needs a write root. A util declaring
`rw ~/.ssh` therefore mounts nothing. This is what makes it safe for a routine to write utils.

**A private store is withheld from every other util.** Signal, Telegram and WhatsApp
keep a signed-in session on disk, and that directory is the credential. Any path a library
util names with `ro` or `rw` is removed from the wholesale `roots` mount of every util that did
not claim it, so granting a messenger its session directory does not hand the account to the rest of
the run's utils. A script and a `shell` command lose those stores too; a script gets back the ones
its `calls:` utils claim.

The removal matches the granted root itself, not what lies beneath it. A granted root **above** a store
is mounted whole, store included, so grant a messenger exactly its session directory and never a folder
that contains one.

**`uses: rsched-api` adds the engine's code to a script's jail**: the package folder of the running engine
(`sandbox.engine_package`), read-only, and the names in its parent folder, which Python lists to find it.
The script starts through `execution/apistart.py`, so it imports that package and not another `rsched`
its interpreter may have installed.
No data comes with it: `rsched.api` runs under the same rules as the script that imports it
([authoring](authoring.md) § What a script may use of the scheduler).

A `calls:` line is a permission question as well: a call that reaches a gated util the routine does not
hold is refused ([rules and permissions](rules-permissions.md) § The gate follows `calls:` too).

## The `net:` line

`net: outbound` leaves TCP open. `net: none`, which is also what an undeclared line means, denies all
TCP bind and connect. A util whose `calls:` tree contains an outbound util is outbound itself.

The boundary has three limits:

- It covers **TCP only**. Landlock restricts neither UDP nor ICMP.
- It names **no destination**. `outbound` means every address, so a capability that must leave a
  particular way, such as [darknet](darknet.md), enforces that in the util's own code.
- It therefore does not protect **neighbouring containers**. Any outbound util and any `shell`
  command can open a socket to the browser and desktop sidecars, so those ports carry their own
  protection ([browser sessions](browser-sessions.md), [desktop sessions](desktop-sessions.md)).

The engine may narrow the network for a call it makes itself and never widens it. Document
conversion for `read_file` runs with TCP denied, although `doc-read` can reach an outbound util.

## The routine's own directory

Every command sees the routine's own directory whatever its `fs:` line says, because it is the
working directory. It is not mounted as one tree. Landlock has no deny rule and rights only add up
going down, so the directory itself is mounted **list-only** and its children are mounted one by one:
readable, writable unless sealed, and `runs/` only as deep as the run may read.

Two consequences follow. A command that creates a **new top-level entry** gets a bare permission
error; create it with `write_file`, and the next call can use it. And names stay listable
even where content is refused: `ls runs/` shows every run, and opening one fails.

### `routine.yaml` is sealed at the action layer and in the jail

A run never writes its own configuration. The file actions and the jail both read one table of
sealed paths, `rsched/sandbox/sealtable.py`:

| Path in the routine's directory | File actions | The jail |
|---|---|---|
| `routine.yaml` | refused | read-only |
| `LEDGER.md`, `.ledger/` | refused | read-only |
| `.memory/` | refused, reading too; use the `memory_*` actions | read-only |
| `runs/`, `.util_outputs/`, `.doc_cache/` | refused | read-only |
| `main.md`, `stages/`, `tuning.yaml` | refused without the recipe-authoring permission | read-only without it |
| `state/finish-line.json`, `state/obligations.json` | refused | **writable** |
| `state/jobs.json`, and a job's own `.memory/`, `main.md` and `stages/` | refused | **writable** |

The jail works on top-level names, so the nested files in the last two rows are protected only from
the file actions. Withholding a file inside `state/` would mean mounting `state/` child by child, and then
no command could create a file there.

**A write root does not reopen the seal.** A granted root at or above a routine's directory is mounted
child by child, as the directory itself is, and the sealed entries are left out
(`rsched/sandbox/rootseal.py`). What is sealed follows the file actions:

| Under a write root | Sealed in the jail |
|---|---|
| the run's own routine | every row above that the jail holds |
| the routine of a [child run](child-runs.md) | the same rows; the child's own workspace stays writable as a whole, its copy of `main.md` included |
| any other routine's, conversation's or background task's directory, archived ones (`.archive/`) included | `routine.yaml` only |
| a folder of runs itself (the routines, conversations and background homes, and `.archive/`) | its own level, even while it is empty |

Where such a root is expanded, a command loses three things it has under an ordinary root:

- **No new entry, and no removal or replacement, in an expanded directory itself**: the root, each directory between it and a
  routine, and the top level of each routine there. `mkdir ~/routines/new` fails, and so does
  replacing another routine's `main.md` by renaming a new file over it. Writing into the existing file works, and so
  does everything inside an existing folder such as `state/`.
- **No write through a symlink** met inside the root, unless its target has a rule of its own. The same holds for
  a symlink at the top level of the routine's own directory, for reading too.
- **No git command that replaces a file at a routine's top level.** `git status`, `add` and `commit` work.
  `reset --hard`, `checkout -- routine.yaml` and `stash` exit non-zero, naming the file they could not replace.
  Switching to another revision prints the same error but exits 0. None of them is undone: git has by
  then replaced the files inside the folders, a switch has moved `HEAD`, and a stash has been recorded.
  A recipe should therefore never run `git reset --hard`, `git stash` or `git checkout <rev>` from a command in a
  routine's directory: commit the work instead, or use a worktree outside the run homes.

Reading under a root above a routine's directory is unchanged: it stays readable as a whole. A write root that is
the routine's own directory does not widen reading: runs beyond the history depth stay closed. Mounting entry by entry
costs one rule per entry on every call, so a root over many run directories makes each call slower; grant
the narrowest root that does the job. A call whose rules take more than 1 MiB, more than 50,000
entries, is refused with a message naming the root and its largest folder.

**What cannot be judged is not opened.** If such a folder of runs, or a level of the root above it, cannot be listed, the
call is refused with a message naming it; a routine whose folder cannot be searched gets no write rule.
Every path is resolved once, when the jail is composed, and opened without following a link, for reading and for
writing. A folder replaced by a link in between refuses the call instead of opening the link's target.

A failed command that printed a permission error under such a root gets a `[note]` in its observation, naming
the root and saying what to do instead.

These limits remain:

- **The seal holds only where the jail engages.** Under `sandbox: off`, or on a kernel without Landlock, no
  write is prevented.
- **Mount each run home at one path only.** The jail compares paths, so a bind mount showing a home at a second
  path inside a write root is not recognised.
- **A hard link is a second name of the same file.** One made before the call, outside the sealed names, stays writable.
- **Inside a child's workspace the jail is wider than the file actions.** A child of a child can write
  its parent child's `main.md`, which the file actions refuse. They do allow it the parent child's transcript and
  `state/`, and its siblings' files there.
- **A run home inside a routine's own directory is not looked for.** The own directory's folders are mounted whole,
  so a home placed in, say, its `state/` is open to its commands; keep the homes apart.
- **A linked run directory is found through its home.** If a home holds a link to a directory elsewhere, a write root
  over that place alone does not seal it; `.archive` being a link is recognised.
- **A directory counts as a run's only once it holds a `routine.yaml`**, directly under a run home or in its
  `.archive/`. The file actions refuse that file name anywhere; a command can still create one in an
  existing directory that has none, such as a folder in `.control/` or in a routine's `state/`. That starts no
  routine: only a visible directory directly under the home is one, and a command can neither create nor move one
  there. The exception is such a directory that already stands there without a `routine.yaml`.

`run_jailed` also compares the `routine.yaml` of the command's own directory before and after each call and,
when it changed, says so on the call's stderr and in the daemon log. Where the jail does not engage, this is the
whole mechanism. It does not revert the change, because the operator's own edit is a legitimate concurrent
writer. For a child run the compared directory is its workspace, so a change to the routine's file is
not noticed.

### A `shell` write is marked

Which files a shell line writes cannot be decided in general, so nothing tries to refuse one by
reading it — and reading the command's text to GUESS proved no better: seven rounds of narrowing the
shapes left most rows naming commands that only read. So `engine/actions/shellwrite.py` observes instead.
The trees a command of this run may write — its granted write roots and the routine's own directory — are
walked before the command and after it, and the observation carries `ungated_write` when any path was
added, removed or rewritten. The first such command of a run also files one `ungated_write` health event
naming the routine, the run, the turn and what was written. Nothing was blocked, so it does not count as
blocked work. Writes a util or a script makes carry no such mark.

Two bounds follow from observing rather than guessing. A write to jail scratch (`/tmp`, `/var/tmp`) is not
marked, because no grant covers it and no audit opens a run over it; and with the jail off a command can
write outside every known tree, where the walk does not see it — the jail is what closes that. A tree too
large to walk within the scan's entry cap degrades that command's marker to "may have written", which the
row says in those words.

### How far back a run may read its own runs

`capabilities.runs` (`none`, `last` or `all`) is enforced by the file actions and by the jail, both
from `rundepth`. Under `runs/` the jail mounts only the directories the depth allows, plus the current
run's own tree, which is always readable. A granted root that contains the routine's
directory is mounted whole, so the depth does not hold inside it; the observation names that root as
`run_depth.not_enforced_under`.

### An engine call obeys the same seal

`read_file` caches a converted document under `.doc_cache/`, which the converting util may not write.
So the util writes into a private temporary directory and the engine moves the result into the store.
Any engine call that needs a file inside a sealed directory works the same way.

## The run's own `.git`

A routine's directory is a git repository, and a command may write everything under its `.git`:
`git commit`, `git config` and `git remote add` work in the jail. The daemon and the engine also run git on
that repository, **outside** the jail, and git executes what a repository's config and hooks name. So
those calls never read either (`rsched/git/ownview.py`).

For each repository the engine keeps a **view** in the config directory, under `git-views/`, where no run
can be granted a folder. Git is told that the view is the repository's common directory. It holds the
engine's own `config` and links to the repository's HEAD, index, objects and refs. Because the
repository's config is never consulted, there is no check that a concurrent command could outrun.

| What a run can plant | What an engine-side git does |
|---|---|
| a hook, or `core.hooksPath` | runs `deploy/post-commit` and no other hook |
| a setting that names a command, an include, `config.worktree`, `commondir` | does not read it |
| a filter, diff or merge driver named in `.gitattributes` | finds no such driver, so the name does nothing |
| another `origin`, `pushurl` or `insteadOf` | pushes to the origin the engine was given, and files `git_setting_ignored` for a changed `origin` |
| a repository inside the work tree | records its commit and starts no git in it (`rsched/git/guard/git`) |
| a `.git` that is a symbolic link, or a `.git` file naming another repository | refuses, and files `commit_failed` |
| a symbolic link where git writes, such as `.git/COMMIT_EDITMSG` or anywhere under `refs` and `logs` | refuses, and files `commit_failed` |

What a run changes in `.git` therefore applies to the git its own commands start, with the run's rights. A hook
of its own still runs for a jailed `git commit`. Nothing pushes such a commit at once: it goes to origin
with the engine's next one.

A view whose repository's directory was deleted is dropped when the daemon starts, its origin with it.
Under a disk that is not mounted nothing is dropped.

**The origin is the operator's.** It is set by the instance config or under Settings. When one is added or
changed by hand in a repository, the health event names the command that accepts it, which writes the view's
`config`. A push to a directory on this machine runs none of that repository's hooks.

Four limits remain:

- The check for symbolic links comes before the call. A command running at that instant could swap one in and have git
  overwrite a file with a commit id, an index or a commit message. It could not have anything executed.
- Settings in the daemon user's own `~/.gitconfig` still apply. The jail mounts it read-only.
- This covers `libgit` and the nightly packing in `deploy/backup/trim.sh`. A git that a person starts by hand in a
  routine's repository reads that repository's config and runs its hooks.
- The merge tool and its gate (`deploy/merge-to-main.py`, `deploy/gate/`) read the scheduler checkout's own config and
  hooks. A view would add no boundary there: a routine granted that folder can already rewrite the tool itself and
  the code the daemon runs. Whoever may write the scheduler's checkout is trusted with the instance.

## Secrets

Only declared secrets reach a command, in every `sandbox:` mode, because this layer needs no
kernel support. A command starts from the daemon's environment. `childenv` removes from it every name
the instance stores and every name shaped like a credential (`…_TOKEN`, `…_KEY`, `…_PASSWORD` and the
like, `childenv.credential_name`), and adds back only those on the `secrets:` lines of the util and of
the utils it calls. Any other variable whose value is a URL with a user or password in it
(`HTTPS_PROXY=http://user:password@proxy`, `DATABASE_URL`) keeps the URL without them, unless it is declared. Installing a util's or a script's dependencies gets none.

- `NAME@verb` is injected only while that verb runs. The verb is the call's first argument, and a call
  that names none gets none. The observation reports what was withheld.
- `NAME?` is optional: when it is not granted it is withheld without a question.
- The provider billing keys, the SSH agent variables and the [admin token](admin.md)
  (`childenv.STRIP_VARS`) never pass, declared or not. A forwarded agent would route around the per-routine machine binding.

The engine adds its own values through the same gate, so each arrives only where it is declared:

| Value | Variables |
|---|---|
| the routine's own secrets, which shadow a central secret of the same name | their own names |
| [connection](oauth-connections.md) tokens | `<PROVIDER>_ACCESS_TOKEN` |
| bound [machines](remote-machines.md) | `RSCHED_MACHINES`, `RSCHED_MACHINE_KEYS` |
| the routine's model endpoints | `RSCHED_LLM`, `RSCHED_LLM_KEYS` |
| its decision models | `RSCHED_DECISIONS`, `RSCHED_DECISIONS_KEYS` |
| the read-only console token | `RSCHED_API_TOKEN` |
| the calling routine's slug, which the caller cannot forge | `RSCHED_ROUTINE` |

Which central secrets a routine may use is the operator's decision per routine, asked for on
first use ([rules and permissions](rules-permissions.md)). A declined secret is withheld and the call
runs without it: a decline protects the credential, and forbidding a util is a different grant. The rule
for the engine's own calls differs (D213): the engine refuses for calls IT chose to make and withholds for
calls the RUN chose. So the vision fallback behind `view_image` is refused when its key was declined, while a
util the run called comes back degraded with the reason beside it.

Every command also gets `PATH`. Utils and `shell` commands get `GLOBAL_UTILS_HOME`, as does a script with a
`calls:` line. Utils and scripts get `RSCHED_UTIL_TIMEOUT_S`, the call's deadline
([authoring](authoring.md) § Utils — how routines run code).

### Redaction

A secret handed to a util or script does not come back through its output: each injected value of eight
characters or more is replaced by `[secret NAME redacted]` in both streams, before any copy is
stored, and so is the password inside an injected URL. This is a backstop for the accidental print. A value the util transformed first, for example
into base64, is not caught, so declared-only injection is what limits exposure.

The text of a command is screened separately (`redaction/commandscreen.py`). The recorded copy of a
`shell` command and of a util's or script's arguments has every credential this instance stores
replaced the same way. The command that runs is never altered, so a redacted record cannot be
replayed. A credential the instance does not hold stays verbatim.

The jail cannot see what a command writes into files. `GET /api/credential-screen` compares named files
with the stored credentials, and the library export uses it to withhold a file that carries one
([architecture](architecture.md), Libraries & seeds). It has the same limits: unknown, short or
transformed values pass.

## The process seam

`process.run_jailed` runs every jailed command in its own process group, with no standard input and up to
1,000,000 characters of each stream kept.

| Ending | Exit code |
|---|---|
| the deadline passed | 124 |
| the run was aborted | 130 |
| a person cancelled this one call | 125 |

Each of these ends the whole group: SIGTERM first, so that git can remove its lock, then SIGKILL after
30 seconds. A helper outside the group delivers the kill even if the engine dies first. What the command had
printed is kept.

**Never run `gu` or a routine in the container as root.** `docker exec` defaults to root, and one such call can
leave root-owned directories in `~/.cache/rsched-uv` that the daemon's user cannot write, after which every util call fails.
Use `docker exec -u 1000:1000`. The entrypoint repairs the ownership at start.

## The mode — `sandbox:` in `config.yaml`

| Value | Where the kernel can jail | Where it cannot |
|---|---|---|
| `permissive` (default) | jailed | warns once in the daemon log and runs the command unjailed |
| `strict` | jailed | refuses the call |
| `off` | not jailed | not jailed |

The filesystem jail needs Linux 5.13. Denying TCP needs Landlock ABI 4 (Linux 6.7); on an older kernel a
`net: none` util is refused under `strict` and runs with TCP open under `permissive`. Set the mode under
**Settings → Server**, which applies from the next call, or in the file. `off` may be written bare or
quoted.

## Micro-VM isolation

The jail is the default for every call. Above it, `vm_isolation:` lets selected library util calls run in
a virtual machine of their own, which adds a kernel boundary the jail does not have. A boot costs far more than
closing a jail, so only two profiles are selected (`sandboxprofile.py`):

- **`untrusted-input`**: a util that opens the network and holds no credential of any kind, resolved over its
  `calls:` tree. An optional secret counts as a credential, and so does a private `fs:` path, since a
  messenger's session is a file.
- **`model-authored-code`**: the selftest of a util a run is writing, because that code was written
  moments earlier and has never run.

| `vm_isolation:` | When a selected call cannot get a machine |
|---|---|
| `off` (default) | no call is selected |
| `permissive` | runs in the jail, and the call's stderr says why |
| `strict` | the call is refused |

Any other value reads as `off`, so a typo never switches the escalation on. A machine needs
`cloud-hypervisor`, `virtiofsd`, access to `/dev/kvm`, the guest image and a guest network link. The Stats
page shows which utils are selected and whether isolation is in force.

### What the guest gets

The guest runs the same jailed command under the same Landlock spec, so it never widens a right. What
differs is what exists there:

| In the jail's spec | In the guest |
|---|---|
| a root: a system tree, the library, a granted folder | shared at its own path, read-only unless the spec grants writing |
| `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/var/tmp`, `/var/log` | the guest's own |
| `~/.claude`, `~/.claude.json`, `~/.config/gh` | **withheld** |
| `~/.cache`, `~/.local/state` | readable; writes stay in guest memory, so a call cannot plant code for a later one |
| the routine's own directory, and a write root mounted child by child | one writable share each, narrowed by the guest's own Landlock |

A util that needs a withheld login therefore fails inside the guest. When a guest call exits non-zero, its stderr
begins with an `[isolation]` line naming the stores this call would have had in the jail. A deadline, an abort or
a cancel carries no such line.

A call gets no guest when the jail itself is not in force, when a write root is a file, when its
working directory is not among the shared roots, or when it needs more than 29 shares. A call that never started
in the guest falls back as the table above says. One that started and then lost its guest exits 1 and is **never
run a second time**.

### How it is launched

`microvm.run` composes the shares and a control directory under `~/.local/share/rsched-vm/`, readable only by
the daemon's user, holding the command, its environment and its results; it is removed when the call
returns. `launch.py` starts one `virtiofsd` per share and the hypervisor, inside the call's process group, so a
deadline or an abort ends them all. `guest.py` runs the command in the guest as the engine's user, not
as root. Each guest has 2 CPUs and 1 GB of memory.

Each shared folder is checked against the composed path when its `virtiofsd` starts, and a replaced one means no
guest. The daemon opens the path again when the guest mounts it, so a **parent** folder replaced by a link
between those two moments is still followed on the host. A write root spelled through a link exists in the guest only at its real path.

The guest image is built into the engine image by `deploy/microvm/build-guest.sh`. Its kernel is
Debian's cloud kernel, and everything the call executes is the engine image's own tree, shared
read-only. `deploy/microvm/net-setup.sh` creates the network links as root when the container starts. A guest
reaches the internet and the neighbouring containers, as a jailed util does, but on the engine container only
DNS, and no other guest.

## What the console serves

The daemon is not jailed, so its file route is bounded by policy instead. `GET /api/runs/{id}/file` serves the
run's directory, the routine's directory and the routine's configured read roots: what the routine may read,
the console may show.

- The roots are read from `routine.yaml` on every call, so revoking one stops the serving at once.
- A write-only root is not served, and neither is a folder granted for one run.
- Containment is proven on the opened file, not on its path, because the path could change in between.
- One predicate (`web/files/servable.py`) decides both the route and the link in a run's file
  list. For a file on a network share the link shows a verdict computed in the background; the route
  still checks for itself.

The routine token reads no wider than the routine's own sandbox.

## Testing a util before it is installed

`write_util` stages a candidate in the library under a throwaway `staging--` name, runs its selftest there and
installs it only when the test passes (`execution/utils_stage.py`). No routine reaches an untested script, and
the selftest still sees its real siblings.

## Never recreate a user-deleted util

Deleting a util is the operator's decision, and it outranks a run's convenience. `write_util` for a name whose
deletion is in the library's git history is refused before it costs a turn. The run may ask for
`recreate:<slug>`; an approval holds for that run only and has no "forever", so a later deletion always
wins. The boot-time seed sync never restores a deleted util either.
