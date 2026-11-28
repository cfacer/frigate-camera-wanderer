# frigate-camera-wanderer

Stable virtual IPs for [Frigate](https://frigate.video) cameras that move
between networks.

Some cameras travel: the same camera shows up at `192.168.10.7` at home and
`192.168.20.7` somewhere else. Instead of editing Frigate's config every time,
give each wandering camera a fixed **virtual IP (VIP)**. frigate-camera-wanderer
tracks where the camera actually is and forwards the VIP there, so Frigate's
video (go2rtc), ONVIF/PTZ and anything else keep working without a config
change or restart.

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Setup](#setup)
- [Configuration](#configuration)
- [Command-line options](#command-line-options)
- [Operating it](#operating-it)
- [Troubleshooting](#troubleshooting)
- [Develop](#develop)

## How it works

```
 Frigate container ──camnet (Docker-only)──▶ frigate-camera-wanderer ──default──▶ 192.168.10.7  (home)
   rtsp://10.250.0.207                       10.250.0.207 = VIP          192.168.20.7  (cabin)
                                             DNAT to wherever the camera answers
```

- frigate-camera-wanderer owns the VIPs on `camnet`, a private Docker network marked
  `internal` and created without a host-side address. Only containers attached
  to it (Frigate) can reach the VIPs. Other containers, the Docker host and
  the LAN can't. `camnet` is created once by `scripts/create-camnet.sh`, not
  by Compose, so it doesn't belong to any one stack.
- An nftables table **inside frigate-camera-wanderer's own network namespace** DNATs
  each VIP to the camera's current address and masquerades it out. Every port
  is forwarded (RTSP, ONVIF, HTTP), not just RTSP. The container needs
  `NET_ADMIN` for its own namespace only; the host firewall is never touched.
- Polling, configurable:
  - A reachable camera is re-checked every `healthy_interval` (default 1h) with
    a single probe of its current address.
  - When that fails, every candidate is scanned every `searching_interval`
    (default 5m) until the camera is found.
  - A probe is a TCP connect to the RTSP port plus an `OPTIONS` request, so an
    unrelated device holding the same IP isn't mistaken for the camera.
- On a move, the VIP is re-pointed atomically and tracked connections to it are
  dropped, so go2rtc reconnects to the new location straight away.
- The config file is reloaded live. See [Live reload](#live-reload).

## Requirements

- A Linux Docker host running Frigate in Docker, with Docker Compose v2.
- **The Docker host must be able to reach every candidate address.**
  frigate-camera-wanderer reaches cameras through an ordinary Docker bridge
  (the stack's `default` network), so its traffic leaves through the host's
  normal routing. If a
  camera's "away" network is remote, the host needs a route to it, for
  example over WireGuard or a site-to-site VPN. Check from the host with
  `nc -vz 192.168.20.7 554` before blaming frigate-camera-wanderer.
- The cameras must expose RTSP on a known port (554 by default). That's what
  frigate-camera-wanderer probes to find them.
- The `10.250.0.0/24` subnet must be free on the host. If it isn't, pick
  another one; see [Changing the VIP network](#changing-the-vip-network).

## Setup

All of this happens on the Frigate host.

### 1. Get the code

```sh
git clone <this repo URL> frigate-camera-wanderer
cd frigate-camera-wanderer
```

### 2. Write the config

```sh
mkdir -p config
cp frigate-camera-wanderer.example.yaml config/frigate-camera-wanderer.yaml
```

Edit `config/frigate-camera-wanderer.yaml`. For each camera that moves, list:

- a **VIP** from the top half of the VIP network: `10.250.0.128` to
  `10.250.0.254`. The bottom half belongs to Docker. See
  [Choosing VIPs](#choosing-vips).
- its **candidates**: every real address the camera might have, in the order
  to try them.

Cameras that never move don't need to be here; Frigate can keep using their
real addresses.

```yaml
vip_network: 10.250.0.0/24
cameras:
  living_room:
    vip: 10.250.0.207
    candidates: [192.168.10.7, 192.168.20.7]   # home, remote
```

Validate it before starting:

```sh
docker compose build
docker run --rm -v "$PWD/config:/config:ro" frigate-camera-wanderer:latest --check-config
# config OK: 1 camera(s) on 10.250.0.0/24
```

`config/` is git-ignored, so your real addresses stay out of the repo.

### 3. Create the `camnet` network

```sh
scripts/create-camnet.sh
# created network camnet (10.250.0.0/24, containers from 10.250.0.0/25)
```

This creates `camnet` as an internal bridge with no address for the host, and
gives Docker the lower half of the subnet for container addresses, keeping the
upper half for VIPs. It's safe to re-run. If `camnet` already exists with
different settings, the script stops and shows what differs.

To use a different subnet, see
[Changing the VIP network](#changing-the-vip-network).

### 4. Start frigate-camera-wanderer

Run it either as its own stack or as a service in Frigate's compose file.
Either way it needs `camnet` from step 3 to exist first.

**Option A: its own stack.** From this directory:

```sh
docker compose up -d --build
docker compose logs -f
```

**Option B: inside Frigate's compose file.** Add this service to Frigate's
`docker-compose.yml`, changing `/path/to/frigate-camera-wanderer` to where
you cloned this repo. Add `camnet` to Frigate's service too, as in
[step 5](#5-attach-frigate-to-camnet).

```yaml
services:
  frigate-camera-wanderer:
    build: /path/to/frigate-camera-wanderer
    image: frigate-camera-wanderer:latest
    restart: unless-stopped
    volumes:
      - /path/to/frigate-camera-wanderer/config:/config:ro   # the directory, not the file
    cap_add: [NET_ADMIN]
    sysctls:
      net.ipv4.ip_forward: "1"
    networks:
      camnet:
        ipv4_address: 10.250.0.2
      default: {}   # Frigate's stack network: the route out to the cameras

networks:
  camnet:
    external: true
```

If Frigate's stack doesn't use `default`, put whichever ordinary bridge
network it does use in its place. Then run `docker compose up -d --build`
in Frigate's directory, and `docker compose logs -f frigate-camera-wanderer`.

You should see each VIP claimed and each camera found:

```
INFO    claimed VIP 10.250.0.207
INFO    living_room: VIP 10.250.0.207, candidates 192.168.10.7, 192.168.20.7
INFO    living_room: found at 192.168.10.7, VIP 10.250.0.207 now points there
```

### 5. Attach Frigate to `camnet`

In Frigate's compose file, add `camnet` to the Frigate service and declare it
as external:

```yaml
services:
  frigate:
    networks:
      - default        # keep Frigate's existing network(s): list them all here
      - camnet
networks:
  camnet:
    external: true
```

If Frigate's service had no `networks:` key before, it was on `default`. Keep
it, or Frigate loses its normal connectivity (web UI, MQTT, and so on). If it
already lists networks, keep those and add `camnet`.

Apply with `docker compose up -d` in Frigate's directory. A plain
`docker restart` does **not** attach a new network.

### 6. Point Frigate at the VIPs

In Frigate's config, replace each wandering camera's real IP with its VIP:

- in its `go2rtc.streams` sources, for every stream (main, sub, …)
- in `onvif.host`, if you use ONVIF/PTZ

Frigate's own `ffmpeg.inputs` keep reading the local go2rtc restream
(`rtsp://127.0.0.1:8554/<name>`) and don't change.

```yaml
go2rtc:
  streams:
    living_room:
      - rtsp://{FRIGATE_RTSP_USER}:{FRIGATE_RTSP_PASSWORD}@10.250.0.207:554/Preview_01_main
    living_room_sub:
      - rtsp://{FRIGATE_RTSP_USER}:{FRIGATE_RTSP_PASSWORD}@10.250.0.207:554/Preview_01_sub

cameras:
  living_room:
    onvif:
      host: 10.250.0.207
      port: 8000
```

See [examples/frigate-config.example.yml](examples/frigate-config.example.yml)
for a fuller example. Restart Frigate once. Later moves need no further
changes.

### 7. Check it end to end

```sh
# frigate-camera-wanderer found the camera and has a rule for it
docker compose logs frigate-camera-wanderer | grep found
docker compose exec frigate-camera-wanderer nft list table ip frigate_camera_wanderer

# Frigate can reach the camera's RTSP port through the VIP
docker exec frigate bash -c 'timeout 3 bash -c "</dev/tcp/10.250.0.207/554" && echo OK' 
```

Then check the stream is live in Frigate's UI.

### Upgrading

```sh
git pull
docker compose up -d --build   # here for option A; in Frigate's directory for option B
```

## Configuration

The config file is YAML. A full example:

```yaml
vip_network: 10.250.0.0/24

polling:
  healthy_interval: 1h
  searching_interval: 5m
  timeout: 3s

cameras:
  kitchen:
    vip: 10.250.0.208
    candidates:
      - 192.168.10.8
      - 192.168.20.8
  living_room:
    vip: 10.250.0.207
    candidates: [192.168.10.7, 192.168.20.7]
    probe_port: 554
    rtsp_check: true
```

### Top level

| Key | Required | Description |
| --- | --- | --- |
| `vip_network` | yes | The `camnet` subnet. Must match the subnet `camnet` was created with. Every VIP must be inside it. |
| `polling` | no | How often to check cameras. All keys optional. |
| `cameras` | yes | Mapping of camera name to its settings. At least one. |

### `polling`

| Key | Default | Description |
| --- | --- | --- |
| `healthy_interval` | `1h` | How often a reachable camera is re-checked. Each check is one probe of its current address. Lower it if you want moves detected sooner. |
| `searching_interval` | `5m` | How often every candidate is scanned while a camera is missing. |
| `timeout` | `3s` | Connect and response timeout for one probe. Raise it for slow links such as a VPN to a remote site. |

Durations are a number with an optional unit: `ms`, `s`, `m` or `h`. A bare
number means seconds (`90` = `90s`).

The worst-case delay before Frigate follows a move is about
`healthy_interval + timeout × number of candidates`. Note that go2rtc
reconnecting doesn't speed this up: the VIP keeps pointing at the old address
until the next check.

### `cameras.<name>`

The name is only used in logs. It doesn't have to match the Frigate camera
name, but matching makes the logs easier to read.

| Key | Default | Description |
| --- | --- | --- |
| `vip` | required | The camera's stable address, inside `vip_network`. Each camera needs its own. |
| `candidates` | required | Real addresses the camera may have, tried in order. The first one that answers wins, so list the usual location first. |
| `probe_port` | `554` | TCP port probed to find the camera. Normally the RTSP port. |
| `rtsp_check` | `true` | Send an RTSP `OPTIONS` request and require an `RTSP/1.0` reply. This stops a different device that happens to hold one of the candidate addresses from being mistaken for the camera. Set to `false` only if the camera doesn't answer `OPTIONS` properly; then any open port counts. |

The config is rejected (at startup, with `--check-config`, or on reload) if:

- a VIP is outside `vip_network`, or is its network or broadcast address
- two cameras share a VIP
- a candidate is inside `vip_network`
- `candidates` is missing or empty, or an address doesn't parse
- `probe_port` isn't a valid port number, or a duration doesn't parse

### Choosing VIPs

`scripts/create-camnet.sh` gives Docker `10.250.0.0/25` (`.1` to `.127`) for
container addresses; frigate-camera-wanderer itself is `10.250.0.2` and Frigate gets one of the
others. **Put VIPs in `.128` to `.254`.** A VIP in the lower half can collide
with a container's address, and connections then fail with timeouts. The
config check doesn't catch this yet.

A handy convention is `200 + the camera's last octet`: `192.168.10.7` →
`10.250.0.207`.

### Live reload

frigate-camera-wanderer checks the config file every 5 seconds (see
`--watch-interval`) and applies changes without a restart. A change is
applied once the file has looked the same on two checks in a row, so a save
caught half-written isn't loaded.

| Change | Effect |
| --- | --- |
| Camera added | Its VIP is claimed and it's searched for immediately. |
| Camera removed | Its VIP and NAT rule are removed. |
| Camera's VIP, candidates or probe settings changed | It's re-checked immediately. If its current address is still a candidate, the VIP keeps pointing there in the meantime, so there's no outage. |
| Camera unchanged | Left alone. Its connections aren't touched. |
| `polling` changed | Applies to the next checks. A shorter interval takes effect right away. |
| `vip_network` changed | **Refused.** The running config stays in effect. See below. |
| Invalid YAML or a validation error | Logged as `config reload failed`, and the running config stays in effect. Fix the file and it's picked up on the next check. |

Only VIPs whose target actually changed have their connections dropped, so
streams from other cameras aren't interrupted.

Remember to update Frigate's config too when you change a VIP or add a camera.

Live reload relies on the compose file mounting the **directory**
(`./config:/config`), not the file. With a single-file mount, editors that
save by replacing the file (vim, `sed -i` and others) leave the container
looking at the old version, and edits never arrive.

### Changing the VIP network

If `10.250.0.0/24` is taken on your host, pick another private /24 and change
it in four places:

1. `vip_network` in `config/frigate-camera-wanderer.yaml`, and every VIP.
2. frigate-camera-wanderer's `ipv4_address` in the compose file. Keep it in
   the lower half.
3. The VIPs in Frigate's config.
4. `camnet` itself, recreated with the new subnet:

```sh
docker compose down               # in Frigate's directory (and here, for option A)
docker network rm camnet
CAMNET_SUBNET=10.251.0.0/24 scripts/create-camnet.sh
docker compose up -d              # here for option A, then in Frigate's directory
```

`CAMNET_IP_RANGE` overrides the container range, which defaults to the lower
half of the subnet. A different network name can be passed as the first
argument, or as `CAMNET_NAME`. If you change the name, change it in the
compose files too.

## Command-line options

These are mostly useful for running outside Compose. Each option can also be
set with an environment variable, for example under `environment:` in
the compose file.

| Option | Environment variable | Default | Description |
| --- | --- | --- | --- |
| `-c`, `--config PATH` | `FRIGATE_CAMERA_WANDERER_CONFIG` | `/config/frigate-camera-wanderer.yaml` | Config file to load and watch. |
| `--watch-interval DURATION` | `FRIGATE_CAMERA_WANDERER_WATCH_INTERVAL` | `5s` | How often to check the config file for changes. `0` turns live reload off. |
| `--log-level LEVEL` | `FRIGATE_CAMERA_WANDERER_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `--check-config` | | | Validate the config and exit: 0 if valid, 2 if not. |

## Operating it

### Log messages

| Message | Meaning |
| --- | --- |
| `found at X, VIP V now points there` | First time the camera was found since startup or since it was added. |
| `moved X -> Y, VIP V re-pointed` | The camera moved; Frigate reconnects to the new address. |
| `lost contact at X, searching candidates` | The current address stopped answering. The VIP keeps pointing at X while it searches. |
| `not found at any candidate, retrying in Ns` | No candidate answered. Is the camera powered and reachable from the host? |
| `back online at X` | It came back at the same address. Nothing needed to change. |
| `config reloaded: N camera(s)` | A config edit was applied. |
| `config reload failed, keeping the running config` | The edit was invalid. The message says why. |

### Useful commands

```sh
docker compose logs -f frigate-camera-wanderer                          # follow the log
docker compose exec frigate-camera-wanderer nft list table ip frigate_camera_wanderer   # current VIP -> address rules
docker compose exec frigate-camera-wanderer ip -4 addr                  # VIPs claimed on the camnet interface
docker compose restart frigate-camera-wanderer                          # force a fresh search of every camera
```

A camera that hasn't been found yet has no rule, so connections to its VIP
are refused straight away rather than timing out.

## Troubleshooting

**Frigate logs `dial tcp <VIP>:554: i/o timeout`.** Packets aren't reaching
frigate-camera-wanderer. Check, in order:

1. Frigate is on `camnet`:
   `docker inspect frigate --format '{{json .NetworkSettings.Networks}}'`
   should list `camnet`. If not, see [setup step 5](#5-attach-frigate-to-camnet).
2. frigate-camera-wanderer is running: `docker compose ps`.
3. The VIP is in `.128`-`.254`, and no container holds the same address:
   `docker network inspect camnet`.

**Frigate logs `connection refused` on the VIP.** frigate-camera-wanderer hasn't
found the camera, so there's no rule yet. Its log says why; usually the host
can't reach any candidate.

**frigate-camera-wanderer logs `not found at any candidate`.** From the Docker host,
check `nc -vz <candidate> 554`. If that fails, it's a routing, VPN or camera
problem, not frigate-camera-wanderer. If it works but the probe still fails, the
camera may not answer RTSP `OPTIONS` without logging in; try
`rtsp_check: false` for that camera.

**`no interface has an address in 10.250.0.0/24`.** frigate-camera-wanderer isn't
attached to `camnet`, or `vip_network` doesn't match `camnet`'s subnet. Compare
with `docker network inspect camnet`.

**`network camnet declared as external, but could not be found`.** Run
`scripts/create-camnet.sh`, then start the stack again.

**Config edits don't take effect.** Check that the compose file mounts
`./config:/config` (the directory) and that you're editing
`config/frigate-camera-wanderer.yaml`. Then look for `config reload failed` in the
log.

**The camera moved but Frigate takes a long time to follow.** That's
`healthy_interval`: the current address is only re-checked that often. Lower
it, for example to `5m`.

## Develop

```sh
uv sync
uv run pytest          # unit tests
uv run ruff check .
e2e/run.sh             # Docker end-to-end test
```

The end-to-end test runs fake cameras that move between two sites. It checks
that a Frigate stand-in reaches the camera through the VIP before and after
each move, that neither a container off `camnet` nor the Docker host can
reach the VIP, and that live reload handles a VIP change and an invalid edit.
It creates its own network with `scripts/create-camnet.sh`, so it tests the
script's settings and that re-running the script is safe.
