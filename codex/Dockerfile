# Use a fixed build epoch across local builds and CI.
ARG SOURCE_DATE_EPOCH=0

FROM node:26-trixie-slim AS node

FROM debian:trixie-slim AS download

# renovate: datasource=github-releases depName=openai/codex extractVersion=^rust-v(?<version>\d+\.\d+\.\d+)$
ARG CODEX_VERSION=0.172.0
# renovate: datasource=github-tags depName=herdrdev/herdr-core extractVersion=^v(?<version>\d+\.\d+\.\d+)$
ARG HERDR_CORE_VERSION=0.1.23
# renovate: datasource=custom.k3sStable depName=k3s-io/k3s versioning=semver extractVersion=^v(?<version>\d+\.\d+\.\d+)\+k3s\d+$
ARG KUBECTL_VERSION=1.37.3
ARG TARGETARCH

# Package versions intentionally track Debian updates.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl jq \
    && rm -rf /var/lib/apt/lists/*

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
    rm -rf /opt/codex/codex-resources/voice

RUN set -eu; \
    curl -fsSL --retry 3 -o /usr/local/bin/kubectl \
        "https://dl.k8s.io/release/v${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl"; \
    curl -fsSL --retry 3 -o /tmp/kubectl.sha256 \
        "https://dl.k8s.io/release/v${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl.sha256"; \
    printf '%s  /usr/local/bin/kubectl\n' "$(cat /tmp/kubectl.sha256)" > /tmp/kubectl.checksum; \
    sha256sum -c /tmp/kubectl.checksum; \
    chmod +x /usr/local/bin/kubectl; \
    rm /tmp/kubectl.sha256 /tmp/kubectl.checksum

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
    tar -xzf /tmp/herdr-core.tar.gz -C /usr/local/bin herdr-core

FROM python:3-slim-trixie

# Package versions intentionally track Debian updates.
# Copied Node needs libstdc++ and, on arm64, libatomic.
# Drop install logs and the regenerable ldconfig aux-cache for stable rebuilds.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl dropbear-bin git libatomic1 libstdc++6 openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /var/log/apt/history.log /var/log/apt/term.log /var/log/dpkg.log /var/cache/ldconfig/aux-cache

COPY --from=download /opt/codex /opt/codex
COPY --from=download /usr/local/bin/kubectl /usr/local/bin/kubectl
COPY --from=download /usr/local/bin/herdr-core /usr/local/bin/herdr-core
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm

# Pass the build epoch through to useradd for a stable shadow entry.
ARG SOURCE_DATE_EPOCH
RUN useradd --create-home --uid 1000 --user-group --shell /bin/bash codex \
    && mkdir -p /home/codex/.ssh /home/codex/.codex /etc/dropbear \
    && chmod 700 /home/codex/.ssh /etc/dropbear \
    && chown -R codex:codex /home/codex /etc/dropbear \
    && ln -s /opt/codex/bin/codex /usr/local/bin/codex \
    && ln -s /opt/codex/bin/codex-code-mode-host /usr/local/bin/codex-code-mode-host \
    && ln -s /opt/codex/codex-path/rg /usr/local/bin/rg \
    && ln -s herdr-core /usr/local/bin/hc \
    && ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

COPY --chmod=755 dropbear-entrypoint.sh /usr/local/bin/dropbear-entrypoint
COPY --chmod=755 entrypoint.sh /usr/local/bin/codex-entrypoint

ENV HOME=/home/codex \
    SHELL=/bin/bash

USER 1000:1000
WORKDIR /home/codex
EXPOSE 2222

CMD ["/usr/local/bin/codex-entrypoint"]
