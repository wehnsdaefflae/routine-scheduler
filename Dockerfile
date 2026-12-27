# rsched runtime image — the ENGINE ENVIRONMENT only. No app code, no state and no secrets are baked
# in: the source repo, config, ~/.credentials, ~/routines and the library repo are bind-mounted
# (docker-compose.yml), so the container is disposable. Rebuild on any dependency or tooling change.
#
# EVERY IMAGE THIS BUILD READS IS PINNED BY DIGEST, its tag kept beside it for the reader: a tag
# moves, and two builds of one commit must not differ. Each digest names the image INDEX, so a build
# still resolves this host's own architecture. deploy/DOCKER.md, "The image", says how to bump one.
# The images this build only copies from are stages of their own, so that no COPY names an unpinned
# image (tests/deploy/test_deploy_image.py).
#
# Node 24 LTS, copied out below: the nodejs.org release build, whose signed checksum the official
# image verified — no third-party apt repository and no `curl | bash` installer.
FROM node:24-trixie-slim@sha256:83079001d4ca6bf276035aa1c7b819b9542fc87a858a4fdc52ccc014bbf92143 AS node-dist
# uv — runs the daemon and each util's inline-dependency script, so its version is a dependency like
# any other.
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv-dist
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# The claude CLI's version, pinned for the same reason. Read what the running container has
# (`claude --version`) before choosing the next value.
ARG CLAUDE_CODE_VERSION=2.1.287

# Every RUN below is bash with pipefail (hadolint DL4006): /bin/sh judges a pipeline by its LAST
# command alone, so a failed download piped into another program would pass.
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Runtime tools the routines + setup need:
#   git       — the library + routines are git repos; git-sync / git-restore / pytest-run utils
#   gh        — GitHub CLI: users run `gh auth login` at setup to clone/pull/push their (private) repos
#   curl/ca-certificates/gnupg — uv download, apt keys, HTTPS to OpenRouter/Anthropic; curl is
#     also the probe of the rsched service's healthcheck (docker-compose.yml)
#   sshfs     — mount a bound remote machine's `share` into a routine (docs/remote-machines.md);
#     needs the fuse device + CAP_SYS_ADMIN at RUN time (see docker-compose.yml)
#   rsync     — deploy/backup.sh runs on the HOST, but its tests (tests/deploy/test_backup_snapshots.py)
#     drive the real script, and the gate that ships a release runs INSIDE this container: without
#     rsync they would all skip, and a skipped backup test reads like a passing one
#   lib*/fonts-* — Chromium's system libraries, so the page-fetch util's Playwright browser RUNS
#     here (the ~170 MB browser itself is user-level: downloaded once by the util into the
#     bind-mounted ~/.cache/ms-playwright — image carries the stable root-owned libs only)
#   xvfb/xauth — virtual X display so a browser util can run HEADFUL Chrome on this headless
#     host when a site defeats headless mode; opt-in per util via xvfb-run, no global DISPLAY
#   wngerman/wswiss/wamerican — system word lists at /usr/share/dict/, which a routine writing
#     German prose checks its output against
#   build-essential — a C toolchain for util dependency installs: uv builds a util's declared
#     dependencies at call time, and a package with no wheel for this platform needs a compiler
#     right there. The full chain, because some need g++ or make
#   virtiofsd — serves a run's granted roots into its micro-VM guest. It runs where the hypervisor
#     runs, in this container: virtio-fs is a GUEST kernel driver, so the host needs KVM alone
#   iproute2 iptables dnsmasq-base — the micro-VM guests' network links (deploy/microvm/
#     net-setup.sh): a tap per slot, NAT out, DNS forwarded — the desktop sidecar's own trio
#   cpio xz-utils — the guest build below packs the initramfs and unpacks the kernel's modules
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates gnupg sshfs rsync build-essential virtiofsd \
        iproute2 iptables dnsmasq-base cpio xz-utils \
    # GitHub CLI apt repo
    && mkdir -p -m 755 /etc/apt/keyrings \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    # …and read the repo just added
    && apt-get update \
    && apt-get install -y --no-install-recommends gh gosu \
        libasound2 libatk-bridge2.0-0 libatk1.0-0 libatspi2.0-0 libcairo2 libcups2 \
        libdbus-1-3 libdrm2 libgbm1 libglib2.0-0 libnspr4 libnss3 libpango-1.0-0 \
        libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 \
        libxkbcommon0 libxrandr2 libfontconfig1 libfreetype6 \
        fonts-liberation fonts-noto-color-emoji fonts-unifont \
        wngerman wswiss wamerican \
        xvfb xauth \
    && rm -rf /var/lib/apt/lists/*

# cloud-hypervisor — boots the micro-VM a selected util call runs in (docs/sandboxing.md § Micro-VM
# isolation). Static binaries from the project's own GitHub release, verified against a pinned sha256.
# The version and checksums are the same as deploy/Dockerfile.desktop's, bumped in both files
# together (tests/deploy/test_deploy_image.py): one hypervisor across the deployment. ch-remote asks a
# running VM to shut down. /dev/kvm reaches this service through the host's
# docker-compose.override.yml, never the tracked file: a device the host lacks stops the container
# from starting.
ARG CH_VERSION=v53.0
RUN base="https://github.com/cloud-hypervisor/cloud-hypervisor/releases/download/${CH_VERSION}" \
    && curl -fsSL -o /usr/local/bin/cloud-hypervisor "$base/cloud-hypervisor-static" \
    && curl -fsSL -o /usr/local/bin/ch-remote "$base/ch-remote-static" \
    && printf '%s\n' \
        '448af3d4e59b22c2987f7df94c213ad40fb53a10d437e42b5ee6c4fce7c29ecc  /usr/local/bin/cloud-hypervisor' \
        '13f32ba952e6791fd901f2279be2055fbacc64005f96c42a8e90d58860df84a7  /usr/local/bin/ch-remote' \
        | sha256sum -c - \
    && chmod +x /usr/local/bin/cloud-hypervisor /usr/local/bin/ch-remote \
    && cloud-hypervisor --version

# virtiofsd on PATH beside the hypervisor it serves (Debian installs it under /usr/libexec). Running
# it makes a broken package fail the build rather than the first shared root, inside a run.
RUN ln -s /usr/libexec/virtiofsd /usr/local/bin/virtiofsd && virtiofsd --version

# The micro-VM GUEST: Debian's own cloud kernel and an initramfs of a static busybox, the guest init
# and four modules. Fetched through apt, so the kernel is the distribution's signed package rather
# than a URL that disappears when the mirror moves on. Everything the call runs is this image's own
# tree, shared read-only per call. net-setup.sh rides along for the entrypoint.
COPY deploy/microvm/ /opt/rsched-vm/src/
RUN apt-get update \
    && sh /opt/rsched-vm/src/build-guest.sh /opt/rsched-vm /opt/rsched-vm/src/init \
    && rm -rf /var/lib/apt/lists/* && ls -l /opt/rsched-vm

# Node 24 LTS (the `node-dist` stage) for what runs on Node in this container:
#   the claude CLI's install — `@anthropic-ai/claude-code` is a native binary placed by its npm
#     postinstall, and the package needs Node >= 22. The library's `claude` util runs it; scheduler
#     models go through the model gateway, not this CLI
#   `node --check` — the JS syntax gates of library utils (`code-search sym check`, `html js-check`)
#   what a run starts itself: a routine's own JS test harnesses and npm builds
# Not Playwright: its Python wheel carries its own Node driver.
# Laid out exactly as the node image lays it out. npm, npx and corepack are RELATIVE symlinks
# into lib/node_modules, made again here because COPY dereferences a symlink it is handed — an
# npm-cli.js copied into bin/ cannot find its own lib/. The headers let node-gyp build a native
# addon against build-essential above instead of downloading them first.
COPY --from=node-dist /usr/local/bin/node /usr/local/bin/node
COPY --from=node-dist /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=node-dist /usr/local/include/node /usr/local/include/node
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && ln -s ../lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack \
    && node --version && npm --version \
    # The postinstall is allowed by name: it is what turns the package into a working CLI, and npm
    # announces a default that blocks install scripts it was not told about.
    && npm install -g --allow-scripts=@anthropic-ai/claude-code \
       "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
    && npm cache clean --force \
    # The postinstall can fail with exit 0 and leave the package's stub in place; running the CLI
    # turns that into a failed build rather than a `claude` util that fails at its first call.
    && claude --version

# uv, from its pinned stage
COPY --from=uv-dist /uv /uvx /bin/

# /etc/localtime as a FILE of its own. The base has a symlink to the zone database's Etc/UTC, and
# Docker follows a symlink at a bind mount's destination: compose's mount of the host's local time
# would land on that entry and make `UTC` mean the host's zone. After the last apt-get, because
# installing tzdata makes the symlink again.
RUN rm -f /etc/localtime && cp /usr/share/zoneinfo/Etc/UTC /etc/localtime

# A non-root user whose uid/gid match the host owner of the bind mounts (default 1000), so the
# engine's commits + run files stay host-owned and the claude CLI never runs as root. Its name and
# home are compose's RSCHED_CONTAINER_USER and RSCHED_CONTAINER_HOME, baked here because `gosu` takes
# both from /etc/passwd. /etc/rsched-user is where every script of the image reads the name.
# groupmod first: Debian has a system group `operator` already, under a gid of its own.
ARG UID=1000
ARG GID=1000
ARG CONTAINER_USER=operator
ARG CONTAINER_HOME=/home/operator
RUN { groupmod -g "${GID}" "${CONTAINER_USER}" || groupadd -g "${GID}" "${CONTAINER_USER}" || true; } 2>/dev/null \
    && useradd -m -d "${CONTAINER_HOME}" -u "${UID}" -g "${GID}" -s /bin/bash "${CONTAINER_USER}" \
    && echo "${CONTAINER_USER}" > /etc/rsched-user

ENV HOME=${CONTAINER_HOME} \
    UV_PROJECT_ENVIRONMENT=/opt/rsched-venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    RSCHED_BIND=0.0.0.0

# git identity + trust the bind-mounted repos (git refuses "dubious ownership" otherwise)
RUN git config --system user.name "routine-scheduler" \
    && git config --system user.email "noreply@routine-scheduler.local" \
    && git config --system --add safe.directory '*'

# The scheduler's environment belongs to a user of its own, never to the run user: every run works as
# that one, and what a run could write here the unjailed daemon would execute. The entrypoint installs
# into it as this user at each start, from a cache only this user writes. Its group may write too, for
# the `uitest` container (docker-compose.yml), which has a copy of its own; the run user is not in it.
RUN groupadd --system --gid 970 rsched-venv \
    && useradd --system --uid 970 --gid 970 --groups "${GID}" --no-create-home \
        --home-dir /var/cache/rsched-uv --shell /usr/sbin/nologin rsched-venv

WORKDIR ${HOME}/git-repos/routine-scheduler

# Pre-bake the daemon's dependencies (incl. dev → pytest, for self-audit's test gate) from the
# lockfile alone (as root; handed over after). The package itself installs editable from the
# bind-mounted source at each start, when the entrypoint also picks up a changed lockfile.
COPY pyproject.toml uv.lock ./
# --locked, not --frozen: `--frozen` never checks the lock against pyproject.toml, so a dependency
# added without a re-lock would build a green image that lacks the package.
# ~/.cache is made here because Docker would make it root's, as the parent of the browser cache's
# mount point, and `uitest` starts without the entrypoint that repairs it.
RUN UV_CACHE_DIR=/var/cache/rsched-uv uv sync --locked --no-install-project \
    && chown -R rsched-venv:rsched-venv /opt/rsched-venv /var/cache/rsched-uv \
    && chmod -R g+w /opt/rsched-venv \
    && mkdir -p "${HOME}/.cache" \
    && chown -R "${CONTAINER_USER}:" "${HOME}" && chmod g+rx "${HOME}"

# The image stamps WHICH IMAGE IT IS, so /api/status can say whether the container still matches the
# checkout: it carries no app code, so it outlives the Dockerfile it was built from with nothing else
# to say so. The Dockerfile is copied in and hashed here, so the value comes from the bytes that built
# the image; the copy stays because the digest is only meaningful beside what it is over.
# `web/system/skew.py` reads it and compares it with the checkout's Dockerfile — with this file alone:
# a changed entrypoint or micro-VM file needs a rebuild that the stamp does not report.
COPY Dockerfile /opt/rsched-image/Dockerfile
RUN printf 'sha256:%.12s\n' "$(sha256sum /opt/rsched-image/Dockerfile | cut -d' ' -f1)" \
        > /opt/rsched-image/dockerfile.sha256 \
    && cat /opt/rsched-image/dockerfile.sha256

# Entrypoint runs as ROOT to make bind mounts writable (Docker creates missing ones root-owned),
# syncs the environment as `rsched-venv`, then drops to the run user and starts the daemon (which
# generates config+token on a fresh deploy).
COPY deploy/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["rsched", "daemon"]
