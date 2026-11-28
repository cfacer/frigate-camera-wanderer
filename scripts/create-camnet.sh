#!/usr/bin/env bash
# Create the private Docker network that holds frigate-camera-wanderer's VIPs.
#
# Usage: scripts/create-camnet.sh [name]
#
#   name              network name (default: $CAMNET_NAME, else "camnet")
#   CAMNET_SUBNET     subnet (default: 10.250.0.0/24). Must match vip_network
#                     in frigate-camera-wanderer.yaml.
#   CAMNET_IP_RANGE   addresses Docker hands to containers (default: the lower
#                     half of the subnet, e.g. 10.250.0.0/25). VIPs go in the
#                     upper half.
#
# Safe to re-run: if the network already exists with the same settings it is
# left alone. If it exists with different settings, the script stops and says
# what differs rather than touching a network containers may be using.
set -euo pipefail

name=${1:-${CAMNET_NAME:-camnet}}
subnet=${CAMNET_SUBNET:-10.250.0.0/24}
# Lower half of the subnet: same network address, one bit longer prefix.
ip_range=${CAMNET_IP_RANGE:-${subnet%/*}/$((${subnet#*/} + 1))}

# internal:       no route out of Docker; nothing on camnet reaches the LAN directly.
# inhibit_ipv4:   the Docker host gets no address on the bridge, so only containers
#                 attached to camnet (Frigate, frigate-camera-wanderer) can reach the VIPs.
inhibit=com.docker.network.bridge.inhibit_ipv4

describe() {
  docker network inspect "$1" --format \
    "driver={{.Driver}} internal={{.Internal}} {{range .IPAM.Config}}subnet={{.Subnet}} ip_range={{.IPRange}} {{end}}inhibit_ipv4={{index .Options \"$inhibit\"}}"
}
expected="driver=bridge internal=true subnet=$subnet ip_range=$ip_range inhibit_ipv4=true"

if docker network inspect "$name" >/dev/null 2>&1; then
  actual=$(describe "$name")
  if [[ $actual == "$expected" ]]; then
    echo "network $name already exists with the expected settings"
    exit 0
  fi
  cat >&2 <<EOF
network $name already exists with different settings:
  found:    $actual
  expected: $expected
To recreate it, stop every container attached to it (Frigate and
frigate-camera-wanderer), then run: docker network rm $name
and re-run this script.
EOF
  exit 1
fi

docker network create \
  --driver bridge \
  --internal \
  --subnet "$subnet" \
  --ip-range "$ip_range" \
  --opt "$inhibit=true" \
  "$name" >/dev/null
echo "created network $name ($subnet, containers from $ip_range)"
