#!/usr/bin/env bash
# End-to-end test of frigate-camera-wanderer using Docker. Usage: e2e/run.sh
set -euo pipefail
cd "$(dirname "$0")"
VIP=10.250.0.207
dc() { docker compose "$@"; }
ask() { dc exec -T frigate python3 /e2e/client.py "${3:-$VIP}"; }
fail() { echo "FAIL: $*"; dc logs wanderer | tail -30; exit 1; }
expect() { # expect <site> <max seconds> [vip]
  for _ in $(seq "$2"); do out=$(ask "$@") && [[ $out == "rtsp=$1 http=$1" ]] && { echo "  ok: $out"; return; }; sleep 1; done
  fail "expected $1, last answer: $out"
}
# The wanderer reads its config from a scratch directory, so step 6 can edit it live.
export CW_CONFIG_DIR; CW_CONFIG_DIR=$(mktemp -d)
cp frigate-camera-wanderer.yaml "$CW_CONFIG_DIR/"
chmod 755 "$CW_CONFIG_DIR"; chmod 644 "$CW_CONFIG_DIR/frigate-camera-wanderer.yaml"
export CW_CAMNET=cw-e2e-camnet
trap 'dc --profile manual down -v -t 1 >/dev/null 2>&1; docker network rm "$CW_CAMNET" >/dev/null 2>&1; rm -rf "$CW_CONFIG_DIR"' EXIT

docker build -q -t frigate-camera-wanderer:dev .. >/dev/null
../scripts/create-camnet.sh "$CW_CAMNET" >/dev/null
../scripts/create-camnet.sh "$CW_CAMNET" | grep -q "already exists with the expected settings" \
  || fail "create-camnet.sh is not idempotent"
dc up -d --wait 2>/dev/null || dc up -d

echo "1. camera at site_a, Frigate reaches it via the VIP"
expect site_a 10

echo "2. camera moves to site_b"
dc stop -t 1 cam_site_a >/dev/null
dc --profile manual up -d cam_site_b >/dev/null
expect site_b 15

echo "3. camera moves back to site_a"
dc stop -t 1 cam_site_b >/dev/null
dc start cam_site_a >/dev/null
expect site_a 15

echo "4. isolation: a container off the VIP network can't reach the VIP"
out=$(dc exec -T outsider python3 /e2e/client.py "$VIP")
[[ $out == *ERROR* ]] || fail "outsider reached the VIP: $out"
echo "  ok: outsider got errors"

echo "5. isolation: the docker host can't reach the VIP"
if timeout 3 bash -c "echo > /dev/tcp/$VIP/554" 2>/dev/null; then
  fail "host reached $VIP:554"
else
  echo "  ok: host cannot reach $VIP:554"
fi

echo "6. live reload: move the camera to a new VIP by editing the config"
sed 's/10.250.0.207/10.250.0.209/' frigate-camera-wanderer.yaml > "$CW_CONFIG_DIR/new.yaml"
mv "$CW_CONFIG_DIR/new.yaml" "$CW_CONFIG_DIR/frigate-camera-wanderer.yaml"   # editor-style replace
expect site_a 15 10.250.0.209
out=$(ask x x "$VIP")
[[ $out == *ERROR* ]] || fail "old VIP still answers after reload: $out"
echo "  ok: old VIP $VIP released"

echo "7. live reload: an invalid edit is ignored, the camera keeps working"
echo "cameras: [" > "$CW_CONFIG_DIR/frigate-camera-wanderer.yaml"
sleep 3
dc logs wanderer | grep -q "config reload failed" || fail "invalid config not reported"
expect site_a 5 10.250.0.209

echo "--- wanderer log"
dc logs --no-log-prefix wanderer | tail -15
echo "PASS"
