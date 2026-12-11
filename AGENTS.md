# Docker Images Monorepo

This repo builds multiarch Docker images for `ghcr.io/zewelor`. Optimize for simple, obvious maintenance over clever automation or maximum image-size reduction.

## What Matters Here

- Keep each image easy to understand from its own directory.
- Keep build contexts minimal with a `.dockerignore` next to every `Dockerfile`.
- Do not bake secrets into images.
- Prefer fresh upstream packages and base images over pinned reproducibility.
- Preserve local-first workflows: `just` should build images locally, and smoke tests should be executable outside CI.
- Keep CI routing explicit with workflow path filters and a static build matrix.

## Image Defaults

- Images are multiarch: `linux/amd64` and `linux/arm64`.
- Alpine-based images use Docker Hardened Images from `dhi.io/alpine-base`.
- Ruby uses the upstream `ruby:<version>-slim-trixie` base plus a distroless variant on `gcr.io/distroless/base-debian13`.
- The Ruby `RUBY_VERSION` ARG must pin the Debian codename explicitly (e.g. `-slim-trixie`) so it stays aligned with `DISTROLESS_DEBIAN_VERSION`. A bare `-slim` tag is not acceptable: it currently tracks trixie, but the distroless stage must not be allowed to drift when upstream rolls `-slim` to the next stable release. Keep both values on the same Debian major.
- The Ruby base image owns process supervision with `catatonit` as its `ENTRYPOINT` in both slim and distroless variants. Derived application images must put their default application process in `CMD` and must not replace the inherited `ENTRYPOINT`; retain an explicit application `ENTRYPOINT` only when it is a real wrapper with startup side effects.
- Package versions are intentionally not pinned unless a specific breakage requires it.
- Base image tags live in the Dockerfiles or workflow inputs. Do not reintroduce central version parsing unless there is a clear operational need.
- Images may default to root when that is the practical contract. For example, `tftp` uses root so it can bind `69/udp`.

## Local Builds

Use the repo's `just` entrypoints:

```bash
cd <image-dir> && just
just build-all
```

Image-local `justfile`s should stay thin and import `../common.just`. Put shared local build behavior in `common.just`.

## Dockerfile Style

- Use multi-stage builds when they keep the runtime small without making maintenance painful.
- For DHI images, install packages only in `-dev` build stages when using a minimal runtime stage.
- Copy only the runtime files and shared libraries needed by the final image.
- Use a simpler larger runtime only when dependency copying becomes too fragile or too costly to maintain.
- Add comments only for decisions that are not obvious from the Dockerfile itself.
- Keep `hadolint` ignores narrow and close to the reason.

Current patterns:

- Alpine minimal runtime: `sqlite3`, `tftp`, `rsync`, `nut`.
- Ruby slim plus distroless: `ruby`.

## Build Contexts

Every image directory must have a `.dockerignore`.

Default to whitelist-style contexts:

```dockerignore
*
!Dockerfile
!.dockerignore
```

Only opt in extra files when the Dockerfile actually copies them, such as `nut/entrypoint.sh`.

## Smoke Tests

Every image has an executable `smoke-test.sh` in its image directory.

Rules:

- Use `#!/usr/bin/env bash` and `set -euo pipefail`.
- Require explicit image tag arguments. Fail if the tag is missing.
- Keep runtime assertions in the script, not in workflow YAML.
- Keep the assertion small: run the binary, print `--version` or equivalent, and fail on non-zero exit.

Reusable workflows build the local test image, call the smoke script with the test tag, and only publish after smoke passes.

## CI Model

Keep path filters and image selection explicit. Each `image-<name>.yml` handles changes to its image, caller, shared workflow files for its image family, and `droast.toml`, with the existing Markdown and image-local `justfile` exclusions. `image.yml` runs the full matrix on a schedule or by manual dispatch. For matrix changes, dispatch `image.yml` on the change branch to verify the full matrix before merging.

- Use [the Borgmatic caller](.github/workflows/image-borgmatic.yml) as the standard example and [the Ruby caller](.github/workflows/image-ruby.yml) for Ruby. Route same-repository PRs, Renovate branch pushes, and off-main manual runs to the read-only reusable workflow. Skip fork PRs before passing DHI credentials. Pass only the named DHI pull secrets for images that need them.
- Route trusted pushes, scheduled rebuilds, and manual dispatches on `main` to the publishing wrapper. The publisher must depend on read-only smoke tests for the same image and commit. Preserve the exact-branch check before the write-enabled runner, the per-package lock, the freshness check, and the GitHub build provenance attestation for the published digest.
- When changing a caller or its path filters, trace the jobs selected by a single-image change, a shared workflow change, and a change that matches both. Keep verification and publication eligibility explicit.

When adding a standard image:

1. Create `<name>/Dockerfile`.
2. Create `<name>/.dockerignore` with a minimal whitelist.
3. Create executable `<name>/smoke-test.sh` with explicit image tag arguments.
4. Add `<name>/justfile` importing `../common.just`.
5. Add a thin `.github/workflows/image-<name>.yml` caller.
6. Add the image to the static matrix in `image.yml`.

For non-standard image families, add or extend a reusable workflow only when the existing Alpine or Ruby reusable workflow does not fit.

## Registry And Publishing

- DHI and GHCR logins should be retried; transient registry failures are expected.

## `setup-project-ruby` Releases

Treat merging or pushing changes under `.github/actions/setup-project-ruby/`
to `main` as publication. The [release procedure](.github/actions/setup-project-ruby/README.md#release-the-action)
describes the workflow that tests and tags the commit.

## Maintenance Bias

- Prefer a small amount of explicit YAML over dynamic discovery.
- Prefer one clear pattern per image family over a generic abstraction that hides behavior.
- Avoid broad refactors when touching one image.
- If a change affects shared workflow behavior, run `actionlint` before pushing.
- If CI fails, inspect the exact job logs before changing code. Registry timeouts can be transient; workflow syntax and smoke failures are not.

## Renovate Configuration

For version ARGs that Renovate's built-in managers do not detect, use the shared
regex manager in `.github/renovate.json`. Put `# renovate: datasource=<datasource> depName=<package>`
immediately before `ARG <NAME>_VERSION=<version>`. Optional `versioning=<scheme>`
and then `extractVersion=<regex>` may follow `depName` on the same comment line.
See `codex/Dockerfile` for a working release-tag normalization example.

- Use `extractVersion` when upstream tags need normalization; the ARG must already contain the normalized value. The regex must capture a named `version` group.
- Keep extraction metadata beside the ARG. Use `packageRules` for update policy such as schedules, release-age delays and automerge.
- After adding or changing a comment, verify its extracted dependency, current value and version lookup against the current files with Renovate `--platform=local`. Use a temporary indexed copy for untracked files; keep the working repository's index unchanged. A dry-run cloning GitHub does not validate uncommitted changes.

When modifying the Renovate configuration (located at `.github/renovate.json`), you **MUST** validate and dry-run the changes locally before committing. This is critical.

### 1. Validate Config Syntax

Run the official Renovate configuration validator:

```bash
npx --yes --package renovate renovate-config-validator
```

### 2. Run Local Dry-Run

To check if Renovate can successfully clone, parse, and extract dependencies using the new configuration, run a dry-run using your GitHub token:

```bash
RENOVATE_TOKEN=$(gh auth token) npx --yes renovate --dry-run=local zewelor/docker-images
```
