# routine-scheduler

A self-hosted console for **routines**: recurring tasks an LLM agent carries out on a schedule,
with a web UI to manage them, watch every run as a conversation, and step in mid-run.

A **routine** is a task, a workflow and a schedule. It lives in its own git repository under
`~/routines/<slug>`: `routine.yaml` is its configuration, `main.md` and `stages/*.md` are its
recipe, and `state/` is what one run leaves for the next. It is bound by general **rules** it
holds by slug (one library copy each) and by the **permissions** and capabilities its operator
grants it.

**The workflow is the harness.** A run executes on a provider-agnostic engine: the model reads
the routine's recipe and acts only by returning JSON actions, one per turn or a few independent
ones chained in one reply and run in order. There is no second agent loop anywhere in the path.
Endpoints are model transports only, of two kinds: any OpenAI-compatible API, and the Anthropic
Messages API ([docs/endpoints.md](docs/endpoints.md), [docs/model-gateway.md](docs/model-gateway.md)).

A routine runs code through a **global util**, a selftested script in a library every routine
shares, or through one of its own `scripts/`. Every util, script and `shell` command runs in a
Landlock jail scoped to the run's granted folders, declared secrets and declared network need
([docs/sandboxing.md](docs/sandboxing.md)), on the host or in one virtual
machine ([docs/machine.md](docs/machine.md)). `shell` is the escape hatch for a one-off command and
is off unless the operator grants it. A run can also read and write files, start child runs,
keep memory notes, ask the operator a question, file a report to another routine, and finish.

## First run

The supported deployment is Docker. [deploy/DOCKER.md](deploy/DOCKER.md) is the full guide
(images, bind mounts, backups, migration) and [deploy/SETUP.md](deploy/SETUP.md) walks the first
launch. The short form, from the checkout's root:

```bash
[ -f .env ] || { printf 'BROWSER_CDP_TOKEN=%s\n' "$(openssl rand -hex 32)" > .env; chmod 600 .env; }
docker compose build
docker compose up -d
docker exec rsched sh -c "grep '^token:' ~/.config/routine-scheduler/config.yaml"
```

- The compose file refuses every command until `.env` holds `BROWSER_CDP_TOKEN`, the one
  credential in front of the browser sidecar's ports. Store the same value under the same name in
  Settings → Secrets once the console is up.
- Data lies under your own home on the host and `/home/operator` in the containers; `RSCHED_HOME`
  and `RSCHED_CONTAINER_HOME` in `.env` move them, and `RSCHED_CONTAINER_USER` names the containers'
  account. Check that `/mnt` and `/srv` exist on your host, and put your own extra paths in a
  `docker-compose.override.yml` (deploy/DOCKER.md, Project workspaces).
- The daemon writes `~/.config/routine-scheduler/config.yaml` on its first boot from
  `config/config.example.yaml`, with both bearer tokens replaced by random ones. Never copy the
  example by hand.
- Open `http://<host>:8321` and paste the token the last command printed. The console lands on
  **Settings** until setup is finished: add a model endpoint and a model, pick the system model,
  fill the Secrets store, connect GitHub, set the source remote, then press *finish setup*.

Without Docker, `uv sync` followed by `uv run rsched daemon` runs the scheduler and the web UI in
one process on `127.0.0.1:8321`; `RSCHED_BIND` and `RSCHED_PORT` override the address.

`docker compose up -d` never reloads code. To deploy a new version, run `rsched drain` before
the restart, then `rsched drain --resume` to lift the pause it leaves and `rsched postdeploy` to
check the live instance (deploy/DOCKER.md, Rebuilding, has the commands as the container runs
them).

## The console

| Page | What it is for |
|---|---|
| **Conversations** | The landing page: interactive sessions on the same engine. A new routine is designed here. |
| **Decisions** | Everything the system asks of you: blocking questions, deferred ones, approvals and proposals. |
| **Messages** | What routines told you: finish summaries, the maintenance items behind them, the hook and activity streams. |
| **Routines** | The fleet: each routine's state, schedule and run history; a routine's page holds its settings, recipe, messages and runs. |
| **Browser**, **Machine** | The shared signed-in browser, and the virtual machine with its screens, shown where an instance uses them. |
| **Changes** | Whether a change to a routine, a model, a rule or the engine helped, judged on the runs before and after. |
| **Stats** | Spend and token flow per routine, model and util. |
| **Library** | The shared workflow patterns, rules, permissions, playbooks, settings patterns, reminders and utils. |
| **Settings** | Endpoints and models, secrets, GitHub, connections, machines, the source repository, notifications. |
| **Help** | The guides under `docs/`, rendered from the running source. |

A search box in the header covers run transcripts, finish reports, decisions, ledgers, memory
notes and recipes ([docs/search.md](docs/search.md)).

The Help page holds no text of its own. At boot the daemon renders every `docs/*.md` into a
self-contained page (`src/rsched/web/system/guides.py`) and `static/views/help.js` frames them,
so the documents in `docs/` are the in-console help. Start with
[docs/getting-started.md](docs/getting-started.md) and [docs/examples.md](docs/examples.md).

## Creating a routine

A routine is created from a conversation. Say what the routine should do; the agent asks what it
cannot infer as numbered questions, shows a draft, and creates the routine on your confirmation.
[docs/getting-started.md](docs/getting-started.md) walks the sequence.

From the shell, against a configured instance:

```bash
uv run rsched scaffold my-routine --workflow general-task --cron "0 7 * * 1" \
    --instruction-file instruction.md
uv run rsched validate my-routine
uv run rsched run-once my-routine
```

`scaffold` asks the system model to turn the workflow pattern and the instruction into the
routine's recipe. With no system model configured it writes the pattern itself as `main.md` and
says so in the routine's `LEDGER.md`. `validate` then lists what the routine still needs before
it can run as configured. `run-once` needs a model.

## Stepping in

Every run is a conversation you can read while it happens. From the run's page you can inject a
message (read at the next turn), pause and resume, abort, and switch the model. Questions a run
asks appear on the Decisions page; an answer to a deferred question reaches the routine's next
run. The console is the only decision surface. Opt-in browser push carries open decisions to
your phone ([docs/notifications.md](docs/notifications.md)).

## What a routine can be given

Each of these is off until the operator grants it on the routine's page:

| Capability | Guide |
|---|---|
| Fire on an external event through a webhook URL | [docs/triggers.md](docs/triggers.md) |
| Act on a third-party account connected by OAuth | [docs/oauth-connections.md](docs/oauth-connections.md) |
| Run commands and jobs on a remote SSH machine | [docs/remote-machines.md](docs/remote-machines.md) |
| Drive the shared signed-in browser | [docs/browser-sessions.md](docs/browser-sessions.md) |
| Work at a screen of its own, or run its commands in a virtual machine | [docs/machine.md](docs/machine.md) |
| Read Tor hidden services | [docs/darknet.md](docs/darknet.md) |
| Read and post to Usenet | [docs/usenet.md](docs/usenet.md) |
| Message the operator on a channel | [docs/notifications.md](docs/notifications.md) |

## Command line

`uv run rsched --help` lists every command.

| Command | What it does |
|---|---|
| `daemon` | The scheduler and the web UI in one process; what the container runs. |
| `run-once <slug>` | One run now, with its event stream. `--model role=name` and `--effort role=level` override a model role; `--quiet` drops the stream. |
| `scaffold <slug> --workflow <pattern>` | Create a routine directory from a library workflow pattern. |
| `validate [<slug>]` | Check the server config and each routine's config, recipe and setup. |
| `lint [<target>]` | Lint the shared library: workflow patterns, rules, permissions, reminders, settings patterns and playbooks. |
| `abort <slug>[:<ts>]` | Abort a run. |
| `drain`, `postdeploy` | Pause scheduling and wait for running runs before a restart (`drain --resume` lifts that pause, never your own; `drain --status` says who holds it); check the live instance after it. |
| `reports --wrongly-settled` | List the reports a routine other than their owner disposed of. Read-only. |
| `census` | What the instance uses, and never uses, of its action kinds, side fields, config keys and health events. Read-only. |
| `gate-replay <slug>` | Replay reminder patterns, stage exit checks and rule assists over a routine's archived runs. Read-only. |
| `rule-replay <rule> <candidate> --points FILE` | Re-decide past turns with a candidate rule text in force. `--dry-run` spends nothing. |
| `judge-evals collect\|score\|sample` | The claim judge measured on its own past calls. |
| `engine-run` | Internal: the daemon starts every engine process with it. |

## Development

`uv sync` builds the environment on the Python version `.python-version` pins. The gates:

| Command | Gate |
|---|---|
| `uv run pytest -q` | The fast suite: offline and parallel. `RSCHED_LIVE_TESTS=1` adds live endpoint tests. |
| `uv run ruff check` | Lint with `select = ALL`; every ignore in `pyproject.toml` carries its reason. |
| `uv run mypy` | Strict type check of `src/rsched`. |
| `uv run pre-commit install` | Runs ruff, mypy and the release and interpreter-pin checks (`tests/policy/test_policy.py`, `test_python_pin.py`) on the commits that touch what each reads. |
| `docker compose exec uitest /opt/rsched-venv/bin/python -m pytest -q -m ui` | The browser suite, in the `uitest` container and never beside the daemon. |

`uv run pytest -q -m ""` selects everything, which is what ships a release.
[docs/testing.md](docs/testing.md) describes the suites and the floors they keep, among them the
500-line cap on files under `src/` and `static/`, and the ratchet that keeps history out of
source prose.

`CLAUDE.md` holds the working conventions and the core contracts.
[docs/architecture.md](docs/architecture.md) is the reference for every subsystem, and
[docs/contracts.md](docs/contracts.md) the long form of each contract.

## Layout

| Path | Holds |
|---|---|
| `src/rsched/` | The scheduler: 32 packages in one import order ([docs/architecture.md](docs/architecture.md), Packages). |
| `static/` | The console: no-build ES modules in `lib/`, `data/`, `components/`, `views/` and `styles/`. |
| `docs/` | The guides, which are also the console's Help page. |
| `library-seed/`, `util-seed/` | What a new library starts with: workflow patterns, rules, permissions, playbooks, settings patterns, curated reminders and the seeded utils with the `gu` dispatcher. |
| `config/config.example.yaml` | The config a first boot writes, with every key and its default. |
| `deploy/` | The compose sidecars' images, backup and migration scripts, the merge path and the gates. |
| `vendor/` | Third-party browser code, pinned in `vendor/SOURCES.md`. |
| `tests/` | The suites, in folders named after what they test; browser tests under `tests/ui/`, shared builders in `tests/support/`. |

The library lives outside the checkout, as one git repository at
`~/.local/share/routine-scheduler-libraries`. The daemon creates it and adds what the seed holds
and the library lacks at every boot, never overwriting an edit. Routines are never seeded: each
is created on the instance.
