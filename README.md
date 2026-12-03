# Monorepo with multiarch docker images
[![Build and push](https://github.com/zewelor/docker-images/actions/workflows/image.yml/badge.svg)](https://github.com/zewelor/docker-images/actions/workflows/image.yml)

This repo intentionally optimizes for simplicity.

[`codex`](codex/README.md) provides a native Codex binary with non-root, key-only SSH
for terminal use and desktop remote connections. Renovate maintains its Dockerfile dependencies as a single twice-monthly group;
see the [Codex update policy](codex/README.md#automatic-updates).

- Package versions are not pinned on purpose.
- Base images and GitHub Actions are not pinned on purpose.
- Alpine-based images track the previous stable Alpine release, not the latest stable release.
- Ruby images track the latest stable Ruby release.
- Images default to root unless a specific image already has a stronger opinion, such as the distroless Ruby variant.
- Alpine runtime images aim to avoid shipping `apk`; `sqlite3`, `tftp`, and `rsync` follow that pattern.
- `tftp` runs as `USER 0` (root) in its runtime image to bind to the standard `69/udp` port, dropping privileges internally after binding.

Because the repo prefers freshness over reproducibility, local builds and CI always pull the latest matching base image tags before building.

## Ruby image workspace

Both Ruby variants default to `/` and provide no `APP_DIR` or `/app` directory.
Derived application Dockerfiles must declare their own `WORKDIR` and directory
ownership. Development containers choose the mounted workspace through Compose
or Dev Container configuration. The slim image retains the `app` user; the
distroless image retains its `nonroot` user.

## CI behavior

CI uses thin workflows for image changes and a static matrix for batch rebuilds.

- `.github/workflows/image-<name>.yml` - The per-image workflow. It watches that image directory and its own workflow file, ignoring Markdown and image-local `justfile` edits, then calls the appropriate reusable build/publish workflow.
- `.github/workflows/image.yml` - The full rebuild workflow for manual runs, the weekly schedule, and changes to `image.yml` or the shared `droast.toml` lint configuration.
- `.github/workflows/image-standard.yml` - Changes to this workflow or `reusable-build-image.yml` run the standard image matrix from `image.yml`.
- `.github/workflows/reusable-build-image.yml` - The shared lint, smoke, build, tag, publish, and attestation logic for standard Docker images. Builds use the Dockerfile defaults.
- `.github/workflows/reusable-ruby-image.yml` - The shared lint, smoke, build, tag, publish, and attestation logic for Ruby-based images.

A commit changing both batch and per-image inputs can trigger both workflows for
the affected image.

Renovate branches run lint, build, and smoke checks on `push` so branch automerge
can work before any PR is created. PR jobs are skipped only when the PR comes
from this repository's `renovate/**` branches, was created by `renovate[bot]`, and
the run was initiated by `renovate[bot]`. These automated PR runs do not separately
test the merge result. Human-created PRs and human-triggered PR events still run,
including updates and reopening of a bot's PR. Fork PR builds remain disabled.

Manual verification remains available on any ref. Re-running an existing run
retains its original commit; update the branch first when verification against
the latest `main` is needed.

Reusable workflows serialize publication per image across all callers. Active runs
finish, and up to 100 runs can wait per image. Different images can still build
in parallel, and non-publishing runs use separate queues per ref.

Publishing runs lint and smoke tests before pushing the image with its tags
(with BuildKit inline provenance disabled to avoid duplicate attestations),
then generates GitHub build provenance for the pushed digest. An attestation
failure fails the workflow; the pushed image and tags remain available.
Publication requires the run's commit to match the current tip of `main` when
checked under the image's lock before the push; if `main` has moved on, the
check fails before pushing (`exit 1`) instead of silently skipping. Each Ruby
variant checks independently, so a newer commit between variants fails the
distroless job before it pushes. Manual runs on other refs verify the build. To
recover or rebuild from a newer `main` commit, start a manual `workflow_dispatch`
run on `main` or wait for the next weekly rebuild.

### Published tags

Standard images publish `latest` and the full Git commit SHA. Codex and Hermes
also publish the upstream component version from their Dockerfiles as a moving
alias, for example `0.167.0` or `v0.23.1`. GitOps pins digests using these aliases.

Ruby publishes `latest-slim` and `latest-<debian-codename>-distroless`, plus the
full commit SHA for slim and `<sha>-distroless` for distroless. It also updates
the upstream Ruby version aliases `<ruby-version>-slim` and
`<ruby-version>-<debian-codename>-distroless`. `ruby_base`, `ps_events`, and
`dottales` pin digests using these aliases. `dottales` also reads the Ruby
version from the slim tag in its Dockerfile to set up CI.

This repository publishes images without creating project releases. Rebuilds
can move the version aliases and commit SHA tags because they pull current base
images and packages. Pin the image digest for a reproducible reference.

### Ruby rebuilds

Both variants build when a qualifying push changes `ruby/**` (excluding Markdown
and `ruby/justfile`), `image-ruby.yml`, or `reusable-ruby-image.yml`. The full
workflow also builds them when `image.yml` or `droast.toml` changes, and every
Sunday at 00:00 UTC. Either workflow can be dispatched manually on `main` to
refresh both variants.

Each Ruby run looks up the latest stable upstream Ruby release and uses the
Debian codename from `ruby/Dockerfile`. These runs pick up upstream releases.
If a newer `main` commit causes a variant to fail the freshness check before
publication, start a manual `workflow_dispatch` run on `main` or wait for the
next weekly rebuild to refresh both variants.

## Local workflow checks

[pre-commit](.pre-commit-config.yaml) runs actionlint only for staged YAML files
under `.github/workflows/`; unrelated changes are skipped. It installs the pinned
actionlint version in an isolated Go environment, so actionlint does not need a
separate system installation.

Enable the Git hook once per checkout, then check all workflows when needed:

```sh
pre-commit install
pre-commit run actionlint --all-files
```

## Adding or changing images

- **Standard Alpine/Debian-based Images**: To add a new image:
  1. Create the image directory (e.g. `my-app/`).
  2. Add a `Dockerfile` and a `.dockerignore` to keep the build context minimal.
  3. Write a `smoke-test.sh` script (using `#!/usr/bin/env bash` and `set -euo pipefail`) that requires an explicit image tag argument and verifies basic runtime execution (e.g., executing the binary with `--version` flags). Make sure to make it executable locally.
  4. Add a thin `.github/workflows/image-<name>.yml` caller that routes to the right reusable workflow.
- **Specialized/Base Images**: If adding a custom base or non-standard runtime pattern (such as Ruby), keep any special local smoke build setup inside the appropriate reusable workflow instead of duplicating assertions in per-image callers.
