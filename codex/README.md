# Codex with SSH and Remote Control

Both variants include native Codex, Herdr Core, Git, Python with pip
and venv, uv/uvx, Node.js with npm/npx, jq, unzip, curl and OpenSSH client.
They run as `codex` (UID/GID `1000:1000`) with Bash and key-only Dropbear SSH
on port `2222`.

| GHCR tag | Base | Purpose |
| --- | --- | --- |
| `latest` | Python slim on Debian | Everyday work with prebuilt dependencies |
| `latest-full` | [Docker Sandbox Shell](https://hub.docker.com/r/sbx/shell-image) on Ubuntu | C/C++ builds, Make, pkg-config, Go, JDK, GitHub CLI, Docker CLI, Compose and Buildx |

The full variant uses the base image's own Python, Node.js and uv versions.
It replaces the upstream sudo user with the unprivileged Codex account.
Docker CLI needs a separate daemon. The image provides no daemon or socket.
Both variants clear APT lists after installation. Removing files inherited from
a base layer does not reduce the bytes downloaded for that layer.

Tool versions and base image tags are defined in the [Dockerfile](Dockerfile).

Connection logs omit TCP connect/disconnect noise before authentication. Successful
logins, authentication failures and server errors remain on stderr. The Bash/sed
wrapper forwards shutdown signals and drains logs before returning the server status.

## Automatic updates

[Renovate](../.github/renovate.json) groups all dependencies declared in this image's
[Dockerfile](Dockerfile) into one update branch, including Codex, Herdr Core and base
images. Renovate opens branches on the 1st–2nd and 15th–16th of each month in
Europe/Lisbon. Existing branches can be updated and automerged outside those
windows once checks pass. The repository's seven-day release-age delay applies.

Codex remains part of the [shared weekly rebuild](../.github/workflows/image.yml).
Source changes, shared workflow changes and manual builds continue to run immediately;
the Renovate schedule does not delay operator fixes. Each build uses the pinned tool
versions from the Dockerfile rather than fetching the latest tool releases at startup.

## Package decisions

- Copy all of `/opt/codex` recursively, preserving metadata and future upstream files.
  A binary allowlist previously omitted `codex-code-mode-host` and broke desktop tools.
- Exclude only `codex-resources/voice`, before copying to the runtime image.
  Its host audio runtime has no required use in this deployment; ordinary SSH does
  not forward laptop audio devices. Restore it only for a concrete use case.
- Symlink `codex`, `codex-code-mode-host` and upstream `rg` into `/usr/local/bin`
  for shell `PATH` access. Do not install a second ripgrep from Debian.
- Keep `codex-resources/bwrap` and `codex-resources/zsh/bin/zsh` in place.
  Codex discovers them through the package layout. The bundled zsh serves internal
  execution; SSH login uses Bash already provided by the base image.
- `codex-code-mode-host` embeds V8; it needs no separate JavaScript installation.
- In the default variant, copy the Node binary and npm from the official Node slim image; expose npm
  and npx in `PATH` for JavaScript projects and local MCP servers launched by npx.
  Node development headers and Yarn are omitted from this variant.
- Python is available as both `python` and `python3`. Create project environments
  with `python -m venv .venv` and install dependencies with `.venv/bin/pip`.
- `HERDR_CORE_VERSION` tracks upstream GitHub tags through Renovate. The build
  downloads the Linux archive for its architecture from the versioned release
  manifest and verifies its SHA-256 checksum. The CLI is available as `hc`.

The desktop starts `codex app-server` over SSH; no separate service or port is
needed. For terminal use, run `codex --no-daemon`. The managed daemon requires
process-tracking tools omitted from the default variant.

Over SSH, run `hc run --bg --name work` to start a shell, `hc ls` to list
terminals and `hc attach work` to reattach. When SSH is enabled, the entrypoint
starts Herdr Core with the container environment so its terminals can use the
MCP credential. Its processes survive SSH disconnects and end when the container
stops. If the core is stopped, run `hc server start` from SSH before launching
terminals to pick up the SSH environment.

## Runtime setup

The default command is `/usr/local/bin/codex-entrypoint`. It prepares the mounted
home and starts the services selected by two independent environment variables:

| `SSH_ENABLED` | `CODEX_REMOTE_CONTROL_ENABLED` | Services |
| --- | --- | --- |
| `true` (default) | `false` (default) | SSH only |
| `false` | `true` | Remote Control only |
| `true` | `true` | SSH and Remote Control in one container |
| `false` | `false` | Configuration error |

Only the literal values `true` and `false` are accepted; invalid values fail before
initialization. These flags are read at startup, so changing them requires replacing
the container and ends its processes. The entrypoint forwards shutdown to the selected
services. In SSH-only or Remote Control-only mode, the container exits with a nonzero
status if the selected service exits. When both are enabled, SSH failure stops the
container, while Remote Control failure is logged and retried every 30 seconds with
SSH still available. A running container therefore does not prove Remote Control is
connected; check its logs and verify a connection. After a login expires, use SSH to
run `codex logout` and `codex login --device-auth`; a retry uses the renewed login.
Remote Control runs in the foreground with the existing Codex login stored in home;
the image neither creates nor copies operator credentials.

Supply these paths; operator credentials and settings belong in the runtime:

| Path | Requirement |
| --- | --- |
| `/home/codex` | Writable by UID 1000; persist to retain projects, credentials and sessions. |
| `/home/codex/.ssh/authorized_keys` | Read-only public keys, readable by UID 1000, no group/other write permission. |
| `/etc/dropbear` | Writable by UID 1000; persist to retain SSH host keys. |

Keep home and `.ssh` writable only by their owner. Protect credential storage and backups.

The entrypoint creates missing home directories, sets home permissions to `0700`, and
sets `.ssh` to `0700` if it is writable by group or others. Already-safe `.ssh` directories
retain their permissions, including root-owned or read-only mounts with readable keys.
An unsafe directory that cannot be secured stops startup. SSH inputs are required and
prepared only when SSH is enabled.
It reuses an existing host key and generates one only when missing; preserve its storage to retain
the trusted fingerprint. No host key or authorized operator key is baked into the image.

| Environment variable | Default and contract |
| --- | --- |
| `SSH_LISTEN` | `2222`; accepts Dropbear's `[address:]port`. Use `127.0.0.1:2222` for access exclusively through a Pod port-forward. |
| `SSH_HOST_KEY` | `/etc/dropbear/dropbear_ed25519_host_key`; requires writable persistent storage. For a home-only PVC, select `/home/codex/.ssh/dropbear_ed25519_host_key`. |
| `SSH_AUTHORIZED_KEYS_FILE` | `/home/codex/.ssh/authorized_keys`; an existing readable, nonempty public-key file with SSH-compatible ownership and permissions. A different source is copied into home with mode `0600`, supporting a read-only ConfigMap mount. |
| `CODEX_AGENTS_FILE` | Unset; when supplied, must name a readable file and manages the `/home/codex/.codex/AGENTS.md` symlink. Otherwise existing instructions are preserved. |

SSH passes the container environment to authenticated sessions, including an optional
MCP credential. Treat SSH users as having the container's application identity and do not print
the environment or token during validation. The runtime owns the listener exposure and credentials.

Herdr Core reads `/home/codex/.config/herdr-core/config.toml` by default.
Existing Herdr TUI settings, plugin files and sessions are separate from Herdr Core.

When the container runtime supplies isolation, set `~/.codex/config.toml`:

```toml
sandbox_mode = "danger-full-access"
```

Codex does not disable its sandbox automatically. Bundled Bubblewrap requires
compatible kernel/namespace permissions. The desktop session's permissions must
also allow this mode. `approval_policy` defaults to `on-request`.
See [isolation guidance](https://learn.chatgpt.com/docs/agent-approvals-security).

## Desktop connection

```sshconfig
Host codex-remote
    HostName YOUR_HOST
    Port 2222
    User codex
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
```

```bash
ssh codex-remote 'codex --version'
ssh -t codex-remote 'codex login --device-auth'
```

Enable [device authentication](https://learn.chatgpt.com/docs/auth#login-on-headless-devices)
for the account/workspace, then add the SSH host under **Settings > Connections**
and select a remote project folder. See [desktop SSH setup](https://learn.chatgpt.com/docs/remote-connections#connect-to-an-ssh-host).

## Build and test

```bash
cd codex && just
./smoke-test.sh codex
just full
VARIANT=full ./smoke-test.sh codex:latest-full
```

Smoke requires Docker, `ssh-keygen` and Python 3 on the test host. It checks SSH
access restrictions, the Bash login shell, Python/pip/venv, curl and Node/npm/npx over
SSH, app-server command execution and
`codex-code-mode-host --help` over SSH. It also checks home/state/host-key
persistence across replacement, filtered TCP probes, startup errors and shutdown
with an active SSH session. It installs a local npm package and runs its CLI with
npx as UID 1000, without registry access.
It checks access to the synthetic MCP credential in a Herdr Core terminal and
verifies that a terminal stays available after reconnecting over SSH. Test
resources are cleaned up.

`CODEX_VERSION` in the Dockerfile owns the version. CI lints the Dockerfile once
and runs smoke tests for both variants. Both must pass before CI publishes
amd64/arm64 images with build provenance. The default image gets
`latest`, `<version>` and `<sha>`. The development image gets `latest-full`,
`<version>-full` and `<sha>-full`. Weekly rebuilds refresh OS packages.
