# Desktop sessions — a computer of its own for each routine

Some work exists only as a graphical application: a program with no API, a settings dialog, a web app
that has to be clicked through. The `desktop` compose service gives each routine that needs one **a
desktop computer of its own**: a Cloud Hypervisor microVM running Debian with XFCE, driven with the
`desktop` util. The operator can watch every desktop from the console and take any of them over.

A desktop's Firefox holds none of the operator's logins. For those, see
[browser sessions](browser-sessions.md).

## Setting it up

The host needs hardware virtualization; `deploy/DOCKER.md` ("The agent desktops") has the
requirements.

1. Put two DIFFERENT values in `.env`, and the same values in the Secrets store under the same names:
   `DESKTOP_VM_TOKEN` (the routines') and `DESKTOP_OPERATOR_TOKEN` (the console's). The container
   refuses to start without both, or with the two equal.
2. Add `desktop` to `COMPOSE_PROFILES` in `.env`, then run `docker compose up -d desktop`.
3. In Settings → Server, set `desktop_broker_url` to `http://172.30.7.20:8790` and
   `desktop_view_url` to `http://172.30.7.20:6080/vnc.html`. While either is blank the console shows
   no desktops.
4. Grant the routine the `desktop-sessions` permission, which reserves the `desktop` util, and the
   `DESKTOP_VM_TOKEN` secret. **Never grant `DESKTOP_OPERATOR_TOKEN`**: it opens every screen.

## One VM per routine

A desktop has one pointer and one keyboard focus, and whatever is mounted into it is visible to
everyone using it. So each routine, conversation and background task gets its own VM, home disk and
folders. Child runs share their routine's.

A desktop starts on its routine's first `desktop` command and stops when it has been idle, or at once
with `gu desktop stop`. Memory is the limit, so only a fixed number run at once. A routine that asks
while every slot is held is told who holds them and carries on without a screen; a run never waits
for a slot.

| `.env` variable | default | meaning |
|---|---|---|
| `RSCHED_DESKTOP_MAX_VMS` | 2 | desktops running at once |
| `RSCHED_DESKTOP_CPUS` | 2 | CPUs of each |
| `RSCHED_DESKTOP_MEM_MB` | 3072 | memory of each |
| `RSCHED_DESKTOP_IDLE_MIN` | 20 | minutes without a command before it stops |
| `RSCHED_DESKTOP_HOME_GB` | 16 | the most a new home disk may grow to |
| `RSCHED_DESKTOP_ROOT_GB` | 12 | the size in GB of the running system's own disk, discarded when it stops |
| `RSCHED_DESKTOP_VNC_PORT` | 6082 | the screen's port on the host's loopback |

Three choices behind it:

- **A VM, not a container**, because an agent installs programs and opens arbitrary pages in it, and
  a VM does not share the host's kernel.
- **X11 with XFCE, not Wayland**, because X11 gives synthetic input that every application accepts,
  and an accessibility tree in screen coordinates.
- **No display device.** Xvnc renders into memory inside the guest and serves the picture as VNC.

## Driving it: names first, pixels last

The util offers three ways to point at something. Use them in this order:

1. **By element.** `tree` and `find TEXT` list the widgets the applications expose, each with a role,
   a name, a state and a number. `click --el N` clicks one, `act N` calls its own action, `read N`
   returns its text and `set-text N` replaces it. The walk is bounded, and says when it stopped
   early.
2. **By mark.** `shot --marks` draws the same numbers onto the screenshot.
3. **By pixel**, for what has no name, such as a canvas. `shot --grid` draws a ruler in screen
   coordinates, and `zoom X Y` returns an enlarged close-up with a crosshair, to correct the guess
   before clicking.

None of them calls another model: the run looks and decides in its own turns, where the transcript
shows it.

The other verbs cover input (`move`, `drag`, `scroll`, `type`, `key`, `focus`), windows (`windows`,
`window`, `workspace`), `clipboard` and `launch`. An acting command waits for the screen to settle
and saves a screenshot, by default to `state/desktop-view.png`.

## Folders

| verb | effect |
|---|---|
| `mount FOLDER [--rw] [--name N]` | shows the folder live at `~/mnt/<name>` in the running desktop |
| `unmount NAME`, `mounts` | removes one, lists them |
| `put`, `get` | copy a single file in or out |

A mount is read-only unless `--rw` is given, and the serving daemon enforces it: not even root in the
guest can write through it. Stopping the desktop ends every mount.

**A run can mount exactly what its sandbox lets it touch**; there is no separate grant. The util
proves access from inside the run's jail: for a read-write mount it writes a one-time file into the
folder, for a read-only mount it sends a digest of the folder's listing. An empty folder has no
listing to prove, so it can only be mounted read-write.

The broker refuses two things itself: a read-write mount that would contain a routine's root, because
nothing in a run may write `routine.yaml` (mount a subfolder such as `artifacts/`), and any folder
outside `DESKTOP_SHARE_ROOTS`, the homes the container mirrors from the engine.

## Who is calling

Every routine with the permission holds the same token, so the token cannot say which one is calling.
The jail can: only that routine's run can write its directory. Each call therefore writes a one-time
file into its working directory and names it; the broker reads it there, compares it, deletes it, and
takes the identity from the directory. A run cannot claim another routine's desktop, because its jail
does not open that directory.

## Security

- **Two doors, two tokens.** The broker port answers `DESKTOP_VM_TOKEN`. The screens and the list of
  all desktops need `DESKTOP_OPERATOR_TOKEN`, since the routines' token could otherwise open another
  routine's screen. Each screen is additionally addressed by a random token made at every boot.
- **A guest reaches the internet and nothing private.** The firewall drops its traffic to every
  private range, so the home network, the other containers, the signed-in browser and other
  desktops are out of reach.
- **The agent in the guest refuses requests made by a web page.** A page in the desktop's Firefox can
  reach the agent's address, so a request must be `application/json` and carry no `Origin` header.

## The console

The **Desktops** page (`#/desktops`) shows a card per desktop: its owner, idle time and mounted
folders, a Stop that asks first, and the interactive screen. Typing there is typing on the routine's
desktop. The **Desktop** dock is a read-only view of the most recently active one.

Screens come through the same relay as the browser's, at `/desktop-view/…` with a pass cookie of
their own ([browser sessions](browser-sessions.md), "How the console carries the screen").
`GET /api/desktops` lists the desktops and `POST /api/desktops/{name}/stop` stops one. A run's API
token is refused all of these.

**A desktop without a screen.** With `DESKTOP_HEADLESS=1` in the util's environment, a desktop boots
with Xvfb instead of Xvnc: the same applications, elements and screenshots, but nothing to watch or
take over. The mode is fixed at boot, and `status` reports it as `headless`. Watched is the default,
because a desktop nobody can open is one nobody can supervise.

## Disks

Everything is under `~/desktop-vm` on the host:

| path | content |
|---|---|
| `homes/<name>.img` | a routine's home disk; kept between boots |
| `run/<name>/` | the running VM's system overlay, sockets and logs; removed when it stops |
| `logs/` | the last console and VMM log of each desktop, for a boot that failed |

Every boot starts from the image's own system, so only the home disk carries changes over. A home
disk is sparse, 16 GB at most unless `RSCHED_DESKTOP_HOME_GB` says otherwise. Neither the backup nor the bundle
carries any of this: a home disk is one large file that changes with every use. To start a routine's
desktop over, stop it and delete its home image.

## Where the code is

| path | what it is |
|---|---|
| `deploy/Dockerfile.desktop` | builds the guest's disk image and the container around it |
| `deploy/desktop-entrypoint.sh` | network, firewall and DNS, then the token proxies, noVNC and the broker |
| `deploy/desktop-broker/` | `broker.py` (the HTTP door), `proof.py` (identity and folder proofs), `vms.py` (slots, boot, idle stop), `shares.py` (live folders) |
| `deploy/desktop-guest/agent/` | the agent in the guest: `xctl.py` (input, windows), `a11y.py` (elements), `screen.py` (capture), `agent.py` (its HTTP door) |
| `util-seed/utils/desktop` | the client a routine calls |

The broker's log is `docker logs rsched-desktop`.
