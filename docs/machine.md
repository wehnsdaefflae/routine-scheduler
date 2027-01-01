# The machine — one virtual machine for commands and screens

An instance can run one virtual machine beside the engine. It serves two purposes, and a routine or
conversation can have either, both or neither:

- **Its commands run there** (`isolation: vm`), so that code it installs or downloads never shares the
  host's kernel.
- **It has a screen there** (the `desktop-sessions` permission), for work that exists only as a graphical
  application.

There is one machine, not one per routine. Each routine, conversation or background task that uses it is a
Linux user of its own in it, with its own home disk, processes and folders. The machine starts when somebody
needs it and is suspended to disk when nobody does.

The screens' Firefox holds none of your logins. For those, see [browser sessions](browser-sessions.md).

## Setting it up

`deploy/DOCKER.md` ("The machine") has the host's side: hardware virtualization, the AppArmor profile, the
`machine` compose profile and the build. Then, in the console:

1. **To see screens**, set `machine_view_url` (Settings → Server, *machine screen (noVNC) URL*) to
   `http://172.30.7.21:6080/vnc.html`. While it is blank, the console says what the machine does and can show
   no screen.
2. **To let commands reach anything**, open the Machine page's network rule. As installed it lets
   them reach nothing.
3. On a routine's page, choose where its commands run, and give it a screen if it needs one.

There is no token to create. The broker makes a key at its first start, and the engine and the console read
it from the folder they share with it. No run can.

## Where a routine's commands run

`isolation:` in `routine.yaml` says where a routine's commands run; a conversation has the same setting.

| `isolation:` | The routine's commands run |
|---|---|
| `landlock` (default) | on the host, in the jail that [sandboxing](sandboxing.md) describes |
| `vm` | in the machine, as the routine's own Linux user |

Every command of a `vm` routine runs there: utils and their installs, scripts and their environments, `shell`,
selftests, document conversions, exit checks, `outcome.py` and `admit.py`. The engine itself stays on the host,
and so do a run gate's declarative checks, which are the engine's code. The `desktop` util, and whatever
`calls:` it, runs in the machine for every routine, because the screen is there. `sandbox:`
does not apply to a command that goes there; a wrapper in the machine closes the same jail around it.

A command there differs from one on the host in this:

- It sees the run's folders at their real paths, and no folder that is reached through a symbolic link.
- `HOME` is a disk of the routine's own. No login of the host is in it, unless the util's `fs:` line names the
  folder and the routine was granted it.
- `/tmp` is not the host's, and `mnt/<machine>/` shares are not visible. File actions reach them. A
  command's temporary files go to the machine's own `/tmp`, never to the run's scratch folder on the host.
- File locks do not reach across, so a database that a process on the host also writes is not protected.
  A lock held on one side is invisible on the other: both writers believe they hold it, and one of the two
  writes is lost. The files this could reach are therefore settled, each on ONE side:

  | What | Written on the host by | In the machine |
  |---|---|---|
  | `<routine>/.git` | the run-end autocommit, a settings commit, a migration — under `.git/rsched-commit.lock` | readable, never writable. The `git` util inside would take its own copy of the same lock |
  | `<routine>/inbox` | the daemon and the console, filing messages under `inbox/.lock` while the run works | readable, never writable |
  | `<routine>/.jobs` | the `job` action, under `.git/rsched-jobs.lock` | readable, never writable; a command that needs the job store has the action |
  | a store two routines may write | — | the run does not start at all (`rsched/runs/isolation.py`) |
  | the engine's own databases | the engine | never shown to a command |

  The rest of `state/` stays writable: a folder that merely holds one of those files is shown as a list with
  its other entries writable. Three overlaps are allowed, and nothing
  keeps the two sides from writing one file at the same time, so one of the two changes could be lost:
  - **A folder granted to a run that is under way.** The card that asks for it names the routines on the other
    side that write there too. A permission granted forever is checked at the run's next start.
  - **Two conversations or background tasks on opposite sides.** Nothing looks for this one.
  - **A routine outside the machine that may write in all routines' folders**, such as one that maintains the
    others. Only granted write roots are compared, never a routine's own folder, so it runs while a routine
    in the machine works, and may write in that routine's folder. The files both sides write by themselves
    are the ones in the table. A shared store is a granted root: while such a routine may write in all of
    `~/routines`, a routine in the machine that names a store there does not start.
- A granted READ root that contains other routines' directories is bound whole, their `.memory/` and old runs
  included — as the host's jail grants it too. Only the run's own chain is decomposed entry by entry.

**A routine that cannot have the machine does not start**, and says why (`rsched/runs/isolation.py`): no
broker, a machine that failed, a network rule that cannot be read, or a folder that a routine on the other
side may write too. It never runs in the jail instead, because the setting is a security measure. For the
same reason a value that is neither word fails the load of the file, where any other bad key reads as its
default. A change applies from the next run, and a pattern never carries the setting. A run can only
propose a change of its own, which you decide.

`sandbox.wrap` alone makes the choice (`rsched/sandbox/machine/`). It returns a small client command, which
hands the real one to the broker and relays its output, exit status and stop signal. When the broker does
not take a command, it was not run, and the call says why. When the connection breaks after it was taken,
the exit code is 98 and what it did is unknown; nothing reruns it by itself.

## Starting and suspending

A run holds the machine from before its first turn until after `outcome.py`, and gives it back while it waits
for a person or is paused. A command outside a run, such as a gate, holds it for its own duration, and an open
screen holds it for as long as somebody has it open.

When nobody holds it, the machine is suspended after a few minutes and its memory goes back to the host. The
next use resumes it, or starts it clean when the suspended system is too old, of another size, or
of another image. Its settings are on the Machine page, in `config.yaml`, and at `GET` and `PUT
/api/settings/machine`, which take the operator's token. No `config_patch` may name them.

The users who are logged in divide seven eighths of the machine's memory equally; one alone may take three
quarters of the whole. So a program that asks for too much is ended by its own user's limit and never
costs another routine a process. The price: while two routines work, neither gets more than its half, also
when the other is idle. What a user holds already at another's log-in it keeps; if too little is left for the
newcomer, its log-in is refused with that reason.

| Key | Default | |
|---|---|---|
| `machine_memory_mb` | 4096 | the machine's memory |
| `machine_idle_suspend_min` | 5 | minutes without use before it is suspended |
| `machine_max_screens` | 3 | screens open at once; one more closes the one unused for longest, and is refused while all are in use |
| `machine_fresh_boot_h` | 24 | hours after which the next use starts a clean system |
| `machine_network` | `{mode: allow, entries: []}` | what the commands may reach |

## The network

Under `mode: allow` the commands reach only the entries, so the default reaches nothing. Under `mode: block`
they reach everything except the entries. An entry is a single address (`192.0.2.7`), a range in CIDR form
(`192.0.2.0/24`) or a host name (`example.org`). It is one rule for every routine in the machine, enforced
outside it, where nothing running in it can change it. Under `allow` the commands can look up only the host
names listed, and what lies below them: a question about any other name would carry data out.

The rule is taken whole or not at all: a malformed entry is named and refused, never dropped, because a
shorter list under `block` opens what the entry closed. While the file holds a rule that cannot be read,
nothing runs in the machine. The same holds under `block` while no name server answers for a host name
in the rule: its address is unknown then, and would be open.

The screens have a link of their own. It reaches the internet and never a private address, so the
home network, the other containers and the signed-in browser are out of reach. That cannot be changed.

**Every routine has its own `localhost`**, and its screen has another. A server that a command starts there is
reached by the commands of the same routine alone: not by another routine, and not by the browser on the
routine's own screen. No routine reaches another's address in the machine either. The commands of one routine,
its child runs included, share one network.

**What the rule blocks is named.** A blocked connection is refused at once instead of waiting for a timeout, and
the output of the command ends with a line that names what was blocked, host names and addresses. The network
page of the console lists the last day's, with the routine that tried, and puts one into the draft of the rule
by a click. The rule itself changes only when you save it. The list starts empty when the machine's container
starts, and what a screen may not reach is not in it.

The `remote` util of a routine that runs in the machine runs there too, so it reaches a remote machine only
when the rule lets it.

## A screen

The `desktop-sessions` permission gives a routine a Debian + XFCE session under its own user, driven with the
`desktop` util. It is open while the run works. When the run ends, or stops to wait for a person, every
program on it closes; what was saved in the home folder stays.

The util offers three ways to point at something, to be used in this order:

1. **By element.** `tree` and `find TEXT` list the widgets the applications expose, each with a role,
   a name, a state and a number. `click --el N` clicks one, `act N` calls its own action, `read N`
   returns its text and `set-text N` replaces it.
2. **By mark.** `shot --marks` draws the same numbers onto the screenshot.
3. **By pixel**, for what has no name, such as a canvas. `shot --grid` draws a ruler in screen
   coordinates, and `zoom X Y` returns an enlarged close-up, to correct the guess before clicking.

None of them calls another model: the run looks and decides in its own turns, where the transcript
shows it. An acting command waits for the screen to settle and saves a screenshot, by default to
`state/desktop-view.png`.

Programs on the screen see none of the run's folders by themselves. `mount FOLDER` shows one that the run
holds at `~/mnt/<name>`, read-only unless `--rw` is given; a routine's own root is never shown writable, because
nothing in a run may write `routine.yaml`. `put` and `get` copy a single file in or out. Only the
run's commands can ask for this; a program on the screen cannot. At most 32 folders are shown at once.

The util needs no token. It runs in the machine as the routine's user, and only that user can open
the socket of that screen's agent.

## The console

The **Machine** page (`#/machine`) appears with the first routine or conversation that uses the machine. It says
what the machine is doing and for whom, lists every user with its folders, opens a screen, ends one, and powers
the machine off after naming everybody it hits. Typing on an open screen is typing on the routine's desktop.
A broker that does not answer reads as *unknown*, never as an empty machine.

The **machine dock**, bottom right, is a read-only view of one screen. Looking holds nothing: it neither
wakes the machine nor keeps it awake.

Screens come through the same relay as the browser's, at `/machine-view/…` with a pass cookie of their own
([browser sessions](browser-sessions.md), "How the console carries the screen"). The relay shows the
broker's key at the door in front of them. A run's API token is refused `/api/machine` and every relay path.

## Disks

Everything is under `~/machine` on the host:

| path | content |
|---|---|
| `homes/<home>--<slug>.img` | one user's home disk; kept |
| `users.json` | which Linux user each routine is; a number is never given twice |
| `vm/` | the running system's own disk and logs, made new at every clean start |
| `snapshot/` | the suspended system, memory included |

Only a home carries changes over; the system itself starts from the image. A home disk is sparse and belongs
to its user: one written under another number is handed over whole at its first log-in. Deleting a
conversation deletes its home with it. Neither the backup nor the bundle carries any of this: the disks
are large files that change with every use, and the suspended memory may hold secrets of the commands that
ran.

## Where the code is

| path | what it is |
|---|---|
| `rsched/sandbox/machine/` | the engine's side: which commands go there, the client that carries them, the run's lease |
| `src/rsched/web/machine/` | the console's side |
| `deploy/machine/PROTOCOL.md` | the contract between all of them |
| `deploy/machine/broker/` | the broker and its root helper: the hypervisor, users, folders, network and suspension |
| `deploy/machine/guest/` | the supervisor in the guest, the screens' session and their agent |
| `deploy/Dockerfile.machine` | the guest's disk image, built from the engine's image, and the container around it |

The broker's log is `docker logs rsched-machine`.
