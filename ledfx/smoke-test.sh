#!/usr/bin/env bash
set -euo pipefail

image_tag="${1:?Usage: $0 <image-tag>}"

docker run --rm --network none --entrypoint ledfx "${image_tag}" --version
docker run --rm --network none --entrypoint python "${image_tag}" -c "import os; raise SystemExit(os.getuid() == 0)"
docker run --rm --read-only --tmpfs /tmp --tmpfs /home/nonroot/ledfx-config:uid=65532,gid=65532 --network none \
    "${image_tag}" --crash-reports no --check-for-updates no --ci-smoke-test
