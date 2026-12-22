# Use a fixed build epoch across local builds and CI.
ARG SOURCE_DATE_EPOCH=0
ARG VARIANT=lean

FROM node:26-trixie-slim AS node
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM --platform=$BUILDPLATFORM debian:trixie-slim AS download

# Package versions intentionally track Debian updates.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl jq \
    && rm -rf /var/lib/apt/lists/*

ARG TARGETARCH

FROM download AS codex-download
# renovate: datasource=github-releases depName=openai/codex extractVersion=^rust-v(?<version>\d+\.\d+\.\d+)$
ARG CODEX_VERSION=0.175.0
RUN set -eu; \
    case "$TARGETARCH" in \
        amd64) target=x86_64-unknown-linux-musl ;; \
        arm64) target=aarch64-unknown-linux-musl ;; \
        *) echo "Unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fLsS --retry 3 \
        "https://github.com/openai/codex/releases/download/rust-v${CODEX_VERSION}/codex-package-${target}.tar.gz" \
        -o /tmp/codex.tar.gz; \
    mkdir -p /opt/codex; \
    tar -xzf /tmp/codex.tar.gz -C /opt/codex; \
    rm -rf /tmp/codex.tar.gz /opt/codex/codex-resources/voice

FROM download AS herdr-download
# renovate: datasource=github-tags depName=herdrdev/herdr-core extractVersion=^v(?<version>\d+\.\d+\.\d+)$
ARG HERDR_CORE_VERSION=0.1.23
RUN set -eu; \
    case "$TARGETARCH" in \
        amd64) arch=x86_64 ;; \
        arm64) arch=aarch64 ;; \
        *) echo "Unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o /tmp/herdr-core.json \
        "https://releases.herdr.dev/core/${HERDR_CORE_VERSION}/manifest.json"; \
    url="$(jq -er --arg target "linux-${arch}" '.targets[$target].url' /tmp/herdr-core.json)"; \
    sha256="$(jq -er --arg target "linux-${arch}" '.targets[$target].sha256' /tmp/herdr-core.json)"; \
    curl -fsSL --retry 3 -o /tmp/herdr-core.tar.gz "$url"; \
    printf '%s  /tmp/herdr-core.tar.gz\n' "$sha256" > /tmp/herdr-core.sha256; \
    sha256sum -c /tmp/herdr-core.sha256; \
    tar -xzf /tmp/herdr-core.tar.gz -C /usr/local/bin herdr-core; \
    rm /tmp/herdr-core.*

FROM python:3-slim-trixie AS lean

# Package versions intentionally track Debian updates.
# Copied Node needs libstdc++ and, on arm64, libatomic.
# Drop install logs and the regenerable ldconfig aux-cache for stable rebuilds.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl dropbear-bin git jq libatomic1 libstdc++6 openssh-client unzip \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /var/log/apt/history.log /var/log/apt/term.log /var/log/dpkg.log /var/cache/ldconfig/aux-cache

COPY --from=uv /uv /usr/local/bin/
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

FROM sbx/shell-image:latest@sha256:9477dd6ebd832741bca7ee16e28dbbf7091062652b3f956ba85479dbb75c0448 AS full
# Only the installation stage needs root. The shared runtime sets UID 1000.
# hadolint ignore=DL3002
USER root
WORKDIR /
# Replace the sandbox-specific sudo user with the same unprivileged user as lean.
ENV BASH_ENV="" PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# hadolint ignore=DL3008
RUN userdel agent \
    && rm -f /etc/sudoers.d/agent \
    && apt-get update \
    && apt-get install -y --no-install-recommends dropbear-bin python-is-python3 python3-venv pkg-config \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /var/log/apt/history.log /var/log/apt/term.log /var/log/dpkg.log /var/cache/ldconfig/aux-cache

FROM ${VARIANT} AS runtime
ENTRYPOINT []
COPY --from=uv /uvx /usr/local/bin/
COPY --link --from=codex-download /opt/codex /opt/codex
COPY --link --from=herdr-download /usr/local/bin/herdr-core /usr/local/bin/herdr-core

# Pass the build epoch through to useradd for a stable shadow entry.
ARG SOURCE_DATE_EPOCH
RUN useradd --create-home --uid 1000 --user-group --shell /bin/bash codex \
    && mkdir -p /home/codex/.ssh /home/codex/.codex /etc/dropbear \
    && chmod 700 /home/codex/.ssh /etc/dropbear \
    && chown -R codex:codex /home/codex /etc/dropbear \
    && ln -s /opt/codex/bin/codex /usr/local/bin/codex \
    && ln -s /opt/codex/bin/codex-code-mode-host /usr/local/bin/codex-code-mode-host \
    && ln -s /opt/codex/codex-path/rg /usr/local/bin/rg \
    && ln -s herdr-core /usr/local/bin/hc

COPY --chmod=755 dropbear-entrypoint.sh /usr/local/bin/dropbear-entrypoint
COPY --chmod=755 entrypoint.sh /usr/local/bin/codex-entrypoint

ENV HOME=/home/codex \
    SHELL=/bin/bash

USER 1000:1000
WORKDIR /home/codex
EXPOSE 2222

CMD ["/usr/local/bin/codex-entrypoint"]
