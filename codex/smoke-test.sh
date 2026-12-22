#!/usr/bin/env bash
set -euo pipefail

image_tag="${1:?Usage: $0 <image-tag>}"
test_dir="$(mktemp -d)"
container=""
home_volume=""
host_keys_volume=""
ssh_directory_volume=""

cleanup() {
    status=$?
    if [[ -n "$container" ]]; then
        if (( status != 0 )); then docker logs "$container" >&2 || true; fi
        docker rm -f "$container" >/dev/null || true
    fi
    for volume in "$home_volume" "$host_keys_volume" "$ssh_directory_volume"; do
        if [[ -n "$volume" ]]; then docker volume rm "$volume" >/dev/null || true; fi
    done
    rm -rf "$test_dir"
}
trap cleanup EXIT

# Exercise the exact packaged entrypoint, with synthetic services and credentials.
docker run --rm --network none "$image_tag" cat /usr/local/bin/codex-entrypoint > "$test_dir/entrypoint.sh"
python3 "$(dirname "$0")/entrypoint-test.py" "$test_dir/entrypoint.sh"
docker run --rm --network none "$image_tag" codex --version
docker run --rm --network none "$image_tag" codex remote-control --no-daemon --help >/dev/null
docker run --rm --network none "$image_tag" hc --version

ssh-keygen -q -t ed25519 -N '' -f "$test_dir/client"
ssh-keygen -q -t ed25519 -N '' -f "$test_dir/untrusted"
chmod 644 "$test_dir/client.pub"
home_volume="$(docker volume create)"
host_keys_volume="$(docker volume create)"

# Populate home before startup, as on an existing Kubernetes PVC; skip image seeding.
docker run --rm --network none --user 0:0 \
    --mount "type=volume,src=$home_volume,dst=/home,volume-nocopy" \
    "$image_tag" sh -ec '
    mkdir -p /home/codex/.codex
    chown -R 1000:1000 /home/codex
    chmod 700 /home/codex
    mkdir -m 755 /home/codex/.ssh'
start_server() {
    local ssh_mount="${1:-type=bind,src=$test_dir/client.pub,dst=/home/codex/.ssh/authorized_keys,readonly}"
    container="$(docker run -d --network none --read-only --tmpfs /tmp:mode=1777 --cap-drop ALL \
        --security-opt no-new-privileges \
        --env MCP_AUTH_TOKEN=synthetic-mcp-token \
        --mount "type=volume,src=$home_volume,dst=/home,volume-nocopy" \
        --mount "type=volume,src=$host_keys_volume,dst=/etc/dropbear" \
        --mount "$ssh_mount" \
        "$image_tag")"
    docker exec -i "$container" sh -c 'umask 077; cat > /tmp/client-key' < "$test_dir/client"
    for ((attempt = 0; attempt < 30; attempt++)); do
        if ssh_command true >/dev/null 2>&1; then return; fi
        sleep 1
    done
    echo 'ERROR: SSH did not become ready' >&2
    return 1
}

ssh_command() {
    docker exec "$container" ssh -p 2222 -i /tmp/client-key \
        -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=2 \
        -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/tmp/known_hosts \
        codex@127.0.0.1 "$@"
}

start_server
# shellcheck disable=SC2016
ssh_command 'test "$(stat -c %u:%a ~/.ssh)" = 0:755'
echo 'PASS: SSH authenticates with a root-owned 0755 .ssh directory'
# Test credential inheritance through real SSH; the token is synthetic and stays out of output.
# shellcheck disable=SC2016
ssh_command 'test "$MCP_AUTH_TOKEN" = synthetic-mcp-token'
echo 'PASS: synthetic MCP credential inherited through real SSH'
# TCP health checks must not produce unauthenticated connection noise.
docker exec "$container" /bin/bash -c 'for attempt in 1 2 3; do exec 3<>/dev/tcp/127.0.0.1/2222; IFS= read -r -t 2 banner <&3; exec 3<&-; exec 3>&-; done'
# shellcheck disable=SC2016
ssh_command 'set -eu; test -n "${BASH_VERSION:-}"; test "$SHELL" = /bin/bash; bash --version'
# Expand these expressions inside the remote shell.
# shellcheck disable=SC2016
ssh_command 'set -eu; test "$(id -u)" = 1000; codex --version; git --version; python --version; python3 --version; python -m pip --version; curl --version; node --version; npm --version; npx --version'
ssh_command 'if command -v kubectl; then echo "Unexpected kubectl in Codex image" >&2; exit 1; fi'
ssh_command 'set -eu; jq --version; unzip -v; uv --version; uvx --version; uvx --from example --help >/dev/null'
if [[ "${VARIANT:-lean}" == full ]]; then
    # shellcheck disable=SC2016
    ssh_command 'set -eu; gcc --version; g++ --version; make --version; pkg-config --version; go version; javac -version; docker --version; docker compose version; docker buildx version; gh --version; test "$(id -G)" = 1000'
else
    ssh_command 'if command -v gcc; then echo "Unexpected compiler in lean image" >&2; exit 1; fi'
fi

# shellcheck disable=SC2016
ssh_command 'hc run -- bash -c "test \"\$MCP_AUTH_TOKEN\" = synthetic-mcp-token"'
echo 'PASS: synthetic MCP credential inherited in a Herdr Core terminal'
ssh_command 'hc run --bg --name codex-smoke sleep 120'
ssh_command 'hc get codex-smoke' | python3 -c '
import json
import sys

terminal = json.load(sys.stdin)
assert terminal["state"] == "live", terminal
'
ssh_command 'hc kill codex-smoke'
echo 'PASS: Herdr Core terminal remains available after reconnecting over SSH'

ssh_command 'set -eu; python -m venv /tmp/python-venv; /tmp/python-venv/bin/python -m pip --version'
# Install and run a local CLI without registry access, as the SSH user.
# shellcheck disable=SC2016
ssh_command 'set -eu
    mkdir -p ~/npm-smoke/local-package
    cd ~/npm-smoke
    printf "%s\n" "{\"name\":\"npm-smoke-project\",\"version\":\"1.0.0\",\"private\":true}" > package.json
    printf "%s\n" "{\"name\":\"npm-smoke-cli\",\"version\":\"1.0.0\",\"bin\":{\"npm-smoke\":\"cli.js\"}}" > local-package/package.json
    printf "%s\n" "#!/usr/bin/env node" "require(\"node:assert/strict\").equal(process.getuid(), 1000); console.log(\"NPM_SMOKE_OK\");" > local-package/cli.js
    npm install --offline --ignore-scripts --no-audit --no-fund ./local-package
    test "$(npx --offline --no -- npm-smoke)" = NPM_SMOKE_OK
    echo "PASS: npm local install and npx execution over SSH as UID 1000"'
ssh_command 'set -eu; printf persisted > ~/project.txt; printf persisted > ~/.codex/smoke-state'
# The test container supplies isolation; operator configuration selects that mode.
ssh_command "printf '%s\n' 'sandbox_mode = \"danger-full-access\"' 'approval_policy = \"on-request\"' > ~/.codex/config.toml"
host_key="$(docker exec "$container" sha256sum /etc/dropbear/dropbear_ed25519_host_key)"

python3 - "$container" <<'PY'
import json
import queue
import subprocess
import sys
import threading
import time

command = ["docker", "exec", "-i", sys.argv[1], "ssh", "-p", "2222", "-i", "/tmp/client-key",
           "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
           "-o", "UserKnownHostsFile=/tmp/known_hosts", "codex@127.0.0.1",
           "codex app-server --listen stdio://"]
with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as client:
    responses = queue.Queue()

    def read_output():
        for line in client.stdout:
            responses.put(line)
        responses.put("")

    threading.Thread(target=read_output, daemon=True).start()

    def request(request_id, method, params):
        client.stdin.write(json.dumps({"id": request_id, "method": method, "params": params}) + "\n")
        client.stdin.flush()
        deadline = time.monotonic() + 15
        while True:
            try:
                line = responses.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise RuntimeError(f"No {method} response within 15 seconds")
            if not line:
                raise RuntimeError(f"App-server closed before replying to {method}")
            response = json.loads(line)
            if response.get("id") == request_id:
                assert "error" not in response, response
                return response

    try:
        response = request(1, "initialize", {
            "clientInfo": {"name": "codex_image_smoke", "version": "1.0.0"}})
        assert response["result"]["codexHome"] == "/home/codex/.codex", response
        client.stdin.write('{"method":"initialized","params":{}}\n')
        client.stdin.flush()
        print("PASS: app-server initialize over SSH:", json.dumps(response))
        response = request(2, "command/exec", {
            "command": ["/bin/sh", "-c", "set -eu; printf command-ok > command-proof; rg -q '^command-ok$' command-proof; cat command-proof"],
            "cwd": "/home/codex", "timeoutMs": 10000})
        assert response["result"]["exitCode"] == 0, response
        assert response["result"]["stdout"] == "command-ok", response
        print("PASS: app-server command execution using operator sandbox configuration")
    finally:
        client.stdin.close()
        client.terminate()
        try:
            client.wait(timeout=5)
        except subprocess.TimeoutExpired:
            client.kill()
            client.wait()
            raise
PY

# Guard against omitting the helper from the packaged runtime.
ssh_command 'codex-code-mode-host --help' >/dev/null
echo 'PASS: Code Mode helper launches over SSH'

docker exec -i "$container" sh -c 'umask 077; cat > /tmp/untrusted-key' < "$test_dir/untrusted"
if docker exec "$container" ssh -p 2222 -i /tmp/untrusted-key \
    -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile=/tmp/known_hosts codex@127.0.0.1 true; then
    echo 'ERROR: SSH accepted an unauthorized key' >&2
    exit 1
fi
if docker exec "$container" ssh -p 2222 -i /tmp/client-key \
    -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile=/tmp/known_hosts root@127.0.0.1 true; then
    echo 'ERROR: SSH accepted root login' >&2
    exit 1
fi

docker logs "$container" > "$test_dir/server.log" 2>&1
if grep -E ' Child connection from | Exit before auth from <[^>]+>: Exited normally$' "$test_dir/server.log"; then
    echo 'ERROR: TCP probe noise reached container logs' >&2
    exit 1
fi
grep -q 'Pubkey auth succeeded' "$test_dir/server.log"
grep -q 'Login attempt with wrong user root' "$test_dir/server.log"

# Keep a session open: its inherited stderr must not block container shutdown.
ssh_command 'echo active; sleep 60' > "$test_dir/active-client.log" 2>&1 &
client_pid=$!
for ((attempt = 0; attempt < 30; attempt++)); do
    if grep -q '^active' "$test_dir/active-client.log"; then break; fi
    sleep 0.1
done
grep -q '^active' "$test_dir/active-client.log"
docker stop -t 3 "$container" >/dev/null
test "$(docker inspect "$container" --format '{{.State.ExitCode}}')" = 0
wait "$client_pid" || true
docker logs "$container" > "$test_dir/stopped-server.log" 2>&1
grep -q 'Terminated by signal' "$test_dir/stopped-server.log"
echo 'PASS: TCP probe noise filtered, auth logs preserved, active SSH shutdown clean'

docker rm "$container" >/dev/null
container=""
# Mount the entire SSH directory read-only, as with a Kubernetes Secret/ConfigMap.
# Create it inside Docker so its owner is root regardless of the host user's UID.
ssh_directory_volume="$(docker volume create)"
docker run --rm --network none --user 0:0 \
    --mount "type=volume,src=$ssh_directory_volume,dst=/ssh,volume-nocopy" \
    --mount "type=bind,src=$test_dir/client.pub,dst=/client.pub,readonly" \
    "$image_tag" sh -ec '
    cp /client.pub /ssh/authorized_keys
    chown 0:0 /ssh /ssh/authorized_keys
    chmod 755 /ssh
    chmod 644 /ssh/authorized_keys'
start_server "type=volume,src=$ssh_directory_volume,dst=/home/codex/.ssh,readonly,volume-nocopy"
# shellcheck disable=SC2016
ssh_command 'test "$(stat -c %u:%a ~/.ssh)" = 0:755'
echo 'PASS: SSH authenticates with a read-only .ssh directory mount'
# shellcheck disable=SC2016
ssh_command 'set -eu; test "$(cat ~/project.txt)" = persisted; test "$(cat ~/.codex/smoke-state)" = persisted'
test "$host_key" = "$(docker exec "$container" sha256sum /etc/dropbear/dropbear_ed25519_host_key)"
echo 'PASS: non-root SSH, unauthorized/root login rejection, home/Codex state and host-key persistence'

# A fatal startup error must stay visible and retain a nonzero status.
if docker run --rm --network none --read-only --tmpfs /home/codex:uid=1000,gid=1000,mode=700 \
    "$image_tag" /usr/local/bin/dropbear-entrypoint -F -E -r /missing-host-key -p 2222 > "$test_dir/startup-error.log" 2>&1; then
    echo 'ERROR: Dropbear accepted missing host keys' >&2
    exit 1
fi
grep -q 'Early exit: No hostkeys available' "$test_dir/startup-error.log"
echo 'PASS: fatal startup diagnostics and exit status preserved'
