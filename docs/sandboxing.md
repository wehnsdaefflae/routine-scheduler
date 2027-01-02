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

## Where it lives

| Module | What it decides |
|---|---|
| `rsched/sandbox/sandbox.py` | the policy: which paths this call sees, and what `sandbox:` does when the kernel cannot jail |
| `rsched/sandbox/landlock.py` | the kernel binding and the wrapper process that closes the jail and execs the command |
| `rsched/sandbox/ownseal.py`, `rsched/sandbox/rootseal.py`, `rsched/sandbox/sealtable.py` | how the routine's own directory is mounted, how a write root over a routine is, and the one table of sealed paths |
| `rsched/permissions/rundepth.py` | which of the routine's earlier runs are readable |
| `rsched/permissions/fsroots.py` | the credential stores no routine may be granted |
| `rsched/sandbox/jailnotes.py` | what the jail decided, as fields on the call's observation |
| `rsched/sandbox/machine/` | the virtual machine: which commands go there, the client that carries them, the run's lease |
| `rsched/sandbox/grantroots.py` | the granted roots at the moment of a call: a dead mount, a missing one, a planted link |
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

## Where a command keeps temporary files

A run's commands do not have the host's `/tmp` or `/var/tmp`. They have the run's **scratch folder**,
`.scratch/<token>/` in the home the routine lies in (`core/scratch.py`), for two reasons. A host may keep
`/tmp` in memory, and where the daemon's container shares it a large file there is charged to the daemon:
the kernel then ends every run, and goes on ending them for as long as the file stays. And a folder of one
run can be removed when that run is over, which a shared one cannot.

- **A short path.** The folder's name is a twelve-digit digest of the routine's and the run's names, so
  the path does not grow with them: a program that puts a socket in its temporary folder has about a
  hundred characters for the whole path, and a browser refuses to start where it is longer. Every leg of
  a run finds the same folder, and no two runs share one.
- **In force for the whole run.** `run_routine` enters the folder before the first command is composed.
  From then on it is `TMPDIR`, `TEMP` and `TMP` of the engine and of everything it starts, so a tool that
  asks for a temporary file lands there without the run naming a path.
- **What the jail opens.** `sandbox.toolchain` opens the folder where it opened `/tmp` and `/var/tmp`, and
  no other run's. Two files of `/tmp` stay open, `sandbox.HOST_LOCKS`: the gate's and the merge's box-wide
  locks, which a routine that works on the scheduler takes from inside its jail. A command with no run
  behind it (a selftest, a gate check) has the host's temporary folders as they are.
- **In the virtual machine** a command has the machine's own `/tmp`, on the machine's disk. The scratch
  folder is a path of the host's, so the machine is neither shown it nor sent it as `TMPDIR`.
- **What the run is told.** The CAPABILITIES section names the folder, and the run's file actions reach
  it. A command that was refused a path under `/tmp` gets `closed_tmp` on its observation, with the
  folder, and is not told to ask for a grant.
- **When it goes.** The engine removes the folder of a routine run that ended `ok` or `partial`. Every
  other ending can be resumed, and a conversation's finish is one reply of many, so those keep it. The
  daemon removes what nobody came back for (`daemon/watches/scratch.py`): a folder a day after its run
  last took up work. A live run's folder is never touched.
- **What it is not.** It is no store: nothing in it is kept, a backup leaves it out, and it has no size
  cap of its own. What keeps a run from filling the disk with it is the disk floor, below. With the jail
  off the folder is still where `TMPDIR` points, and nothing is closed.

## The disk floor

A command may write as much as its run's folders have room for, and a download does not know how much
that is. Left alone it fills the disk, and a full disk fails every run on it and the daemon's own writes
too. So `process.run_jailed` watches the disk while a run's command is running (`core/diskfloor.py`).

- **What is watched.** The filesystem the run's scratch folder is on, which is the one its routine lies
  on, and the filesystem of the directory the command starts in. Each is measured when the command
  begins and every two seconds after.
- **The floor** of a filesystem is 5 GB of free space, or 5% of its size where that is less, so a small
  disk is not closed by a figure meant for a large one.
- **When a command is ended.** When a watched filesystem has less free than its floor AND at least
  64 MB less than when the command began. The whole process group ends, as at a deadline.
- **The way out stays open.** Under the floor a command that frees space, or that writes next to
  nothing, runs to its end. A run can therefore always delete what it wrote, and is only kept from
  writing more.
- **What the run is told.** The call exits 122 (`process.DISK_EXIT`), its own code, because a run told
  "timed out" tries again. Its stderr says what the disk has free, that a second try ends the same way,
  and where the run's temporary files are. The observation carries `disk_floor`, and a util or script
  ended this way gets no usage line and no repair hint: it did nothing wrong.
- **What the operator is told.** One `disk_floor` health event per command ended, with the routine, the
  run and what the disk has free.
- **What it does not do.** It measures the disk, not the run: on a disk another program is filling, a
  command that writes little can be ended with the one that writes much. A filesystem that cannot be
  measured gives no verdict. A command with no run behind it is not watched, nor is a granted folder on
  a third filesystem, nor what a command writes inside the virtual machine ([limits](limits.md)).

## What a routine holds

The floor ends a command at the last moment. Long before that, the daemon says which routine the disk
went to (`daemon/watches/data_held.py`, `readmodels/data_held.py`).

- **What is measured.** Once an hour, for every routine and conversation: its own directory and the
  scratch folders of its runs, in blocks on disk. A file with two names counts once, a link is not
  followed, and the walk stays on the directory's own filesystem.
- **The bar** is 10 GB, or 5% of the filesystem where that is less.
- **What the operator is told.** One `data_heavy` health event per routine per day while it holds more
  than its bar, with what it holds and its three largest parts. It is a standing row of the blocked-work
  panel and counts in the rail's badge, because no run removes what an earlier one left. The row is
  over once the hourly reading finds the routine under its bar.
- **What it does not do.** It removes nothing: what a routine keeps is its own or the person's. A
  routine that could not be measured within a minute is unknown, never heavy, and the rest of its
  home is left for the next hour. A shared store and a granted folder outside the routine are not
  counted ([limits](limits.md)).

## What a command can see

The policy is rebuilt for every call from the run's effective roots, which are the configured
`fs_read_roots` and `fs_write_roots` plus what was granted for this run. A folder granted while a run
is live therefore applies from its next call.

- **Read and write**: the granted write roots (as the `fs:` line admits them), the run's scratch
  folder, `/dev`, the unsealed parts of the routine's own directory, and tool state under HOME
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
the virtual machine's control directory with its key, and any folder containing one of them. `config.yaml` alone may be granted, since it holds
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
covers, and `carved_roots`: write roots mounted entry by entry (below), when the call printed a permission error.
A path under the host's `/tmp` that was refused is answered with `closed_tmp` and the run's scratch folder (above).
A failed call that declared no outbound network and whose own diagnostics name a connection is
told `net_denied`: the refusal was the jail, and the repair is a `net: outbound` line in the
callable's module docstring, not a credential or a host. The flag comes from the caller that
composed the jail, so a call which HAD the network is never sent after that repair, and `shell`
— which always has it — is asked nothing.
A command that missed a login in the virtual machine is told so (`machine_logins`). File actions also name the absolute path whenever a relative one resolved outside the working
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
  command can open a socket to the browser's container and to the machine's, so those ports carry their
  own protection ([browser sessions](browser-sessions.md), [the machine](machine.md)).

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
| `.jobs/` | refused; use the `job` action | read-only |
| `runs/`, `.util_outputs/`, `.doc_cache/` | refused | read-only |
| `main.md`, `stages/`, `tuning.yaml` | refused without the recipe-authoring permission | read-only without it |
| `state/finish-line.json`, `state/obligations.json` | refused | **writable** |
| a job's own `.memory/`, `main.md` and `stages/` | refused | **writable** |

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

Two bounds follow from observing rather than guessing. A write to the run's scratch folder is not
marked, because no grant covers it and no audit opens a run over it; and with the jail off a command can
write outside every known tree, where the walk does not see it — the jail is what closes that. A tree that
cannot be walked within the scan's entry cap and three seconds — a granted folder on a network mount,
where one listing can take longer than the command — is not looked at again in that leg of the run, and
degrades the marker to "may have written", which the row says in those words, naming the folder.

### How far back a run may read its own runs

`capabilities.runs` (`none`, `last` or `all`) is enforced by the file actions and by the jail, both
from `rundepth`. Under `runs/` the jail mounts only the directories the depth allows, plus the current
run's own tree, which is always readable. A granted root that contains the routine's
directory is mounted whole, so the depth does not hold inside it; the observation names that root as
`run_depth.not_enforced_under`.

### An engine call obeys the same seal

`read_file` caches a converted document under `.doc_cache/`, which the converting util may not write.
So the util writes into a folder made for the call under `.exchange/` and the engine moves the result into the store.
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

### What a command leaves running

A command can leave a process running after it returns: a util that keeps a server for its later calls
(`mcp start`, `browser-session start`), or a `shell` command with `nohup`. Such a process is in a session
of its own, so no signal to the command's group reaches it. It lasts as long as the run's engine and no
longer:

| What ends it | How it finds the process | When |
|---|---|---|
| the run guard (`core/runguard.py`) | lineage: the guard is the engine's parent and the child subreaper, so every orphan of the run is re-parented to it | when the engine process exits, however it ended |
| the daemon (`runner_reap.end_leftovers`) | the run mark: `RSCHED_RUN` in the environment of every jailed command, inherited by what it starts | once the engine process is gone and before the run's slot is freed, for an engine that was killed together with its guard |

Each leftover gets SIGTERM, five seconds, then SIGKILL, and is named in the daemon's log: the guard's line
arrives with the engine's output (`the run left N process(es) running and they were ended`), the daemon's
reads `leftover_processes routine=… run=… ended=N`. Either line means a recipe or a util did not stop what
it started.

A run that is resumed, after a restart or after its engine was killed, starts with none of its earlier
processes. A **conversation** is exempt: each reply is an engine process of its own, and a session opened
in one reply is used in the next. `rsched run-once` and the commands of an `isolation: vm` routine are not
covered ([limits](limits.md)).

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

## Where a routine's commands run

All of the above describes `isolation: landlock`, the default. Under `isolation: vm` every command of a routine
runs in the instance's one virtual machine instead, as a Linux user of its own, with the same jail closed around it
there. The `desktop` util runs there for every routine. A routine that cannot have the machine does not start; it
never falls back to this jail. [The machine](machine.md) describes it.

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
