# renovate: datasource=github-releases depName=LedFx/LedFx versioning=pep440
ARG LEDFX_VERSION=v3.0.0rc2
ARG PYTHON_VERSION=3.13-debian13
ARG NODE_VERSION=24-debian13
# renovate: datasource=docker depName=ghcr.io/astral-sh/uv
ARG UV_VERSION=0.13.13

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# Build the static web UI on the host architecture so arm64 builds avoid Node under QEMU.
FROM --platform=$BUILDPLATFORM dhi.io/node:${NODE_VERSION}-dev AS ui

ARG LEDFX_VERSION

ADD https://github.com/LedFx/LedFx.git#${LEDFX_VERSION} /app
WORKDIR /app/ui

RUN --mount=type=cache,id=npm-cache,target=/root/.npm,sharing=locked \
    npm ci --no-audit --no-fund \
    && npm run build

# Build on the -dev variant of the runtime image so the copied venv matches its interpreter.
FROM dhi.io/python:${PYTHON_VERSION}-dev AS build

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG LEDFX_VERSION
ARG TARGETARCH

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0

# hadolint ignore=DL3008
RUN --mount=type=cache,id=apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=apt-lib-${TARGETARCH},target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends \
        cmake g++ gcc libasound2-dev libc6-dev pkg-config portaudio19-dev

ADD https://github.com/LedFx/LedFx.git#${LEDFX_VERSION} /app
# Keep the private Ambilight device alongside the upstream devices in the wheel.
COPY jointspace.py /app/ledfx/jointspace.py
COPY philips_ambilight.py /app/ledfx/devices/philips_ambilight.py
COPY --from=ui /app/ledfx/web /app/ledfx/web
WORKDIR /app

# Local module edits leave upstream package metadata unchanged, so refresh its cached wheel.
RUN --mount=type=cache,id=uv-cache-${TARGETARCH},target=/root/.cache/uv \
    uv sync --frozen --no-editable --extra hue --refresh-package ledfx \
    # Drop test suites and type stubs that are never imported at runtime.
    && find .venv -type d \( -name tests -o -name test \) -prune -exec rm -rf {} + \
    && find .venv -name '*.pyi' -delete \
    # LedFx's own native extension ships with debug info (32 MB -> ~3 MB).
    && find .venv/lib -path '*/ledfx*' -name '*.so' -exec strip --strip-unneeded {} +

# Collect the one shared library the runtime needs; the runtime image has no apt.
# hadolint ignore=DL3008
RUN --mount=type=cache,id=apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=apt-lib-${TARGETARCH},target=/var/lib/apt,sharing=locked \
    apt-get install -y --no-install-recommends libasound2t64 \
    && mkdir /alsa /ledfx-config \
    && { dpkg -L libasound2t64 libasound2-data | while read -r f; do [ -f "$f" ] || [ -L "$f" ] && echo "$f"; done; } \
        | xargs cp --parents -a -t /alsa

FROM dhi.io/python:${PYTHON_VERSION} AS runtime

ARG LEDFX_VERSION

LABEL org.opencontainers.image.source="https://github.com/zewelor/docker-images" \
      org.opencontainers.image.description="LedFx in Sendspin-only mode (no PulseAudio or PortAudio)" \
      org.opencontainers.image.version="${LEDFX_VERSION}"

# LedFx cannot detect a container by itself (ledfx/installation.py).
ENV LEDFX_INSTALLATION=docker \
    LEDFX_SENDSPIN_ONLY=1 \
    LEDFX_HTTP_ADDRESS_FILE=/home/nonroot/ledfx-config/.http-address \
    HOME=/home/nonroot \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# The Launchpad plugin imports RtMidi at startup even without audio devices.
COPY --from=build /alsa/ /
COPY --from=build /app/.venv /app/.venv
# An empty, nonroot-owned config dir so a new volume inherits the right owner.
COPY --from=build --chown=65532:65532 /ledfx-config /home/nonroot/ledfx-config
WORKDIR /home/nonroot
USER 65532

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD ["python", "-c", "import json,os,urllib.request as r; a=open(os.environ['LEDFX_HTTP_ADDRESS_FILE']).read(); o=r.build_opener(r.ProxyHandler({})); raise SystemExit(not json.load(o.open(f'http://{a}/api/info', timeout=4))['features']['sendspin'])"]

EXPOSE 8888/tcp
# LedFx handles KeyboardInterrupt for graceful shutdown when running as PID 1.
STOPSIGNAL SIGINT
ENTRYPOINT ["ledfx", "-c", "/home/nonroot/ledfx-config"]
