# frigate-camera-wanderer

Stable virtual IPs for [Frigate](https://frigate.video) cameras that move
between networks.

Some cameras travel: the same camera shows up at `192.168.10.7` at home and
`192.168.20.7` somewhere else. frigate-camera-wanderer gives each one a fixed
**virtual IP (VIP)** on a private Docker network, tracks where the camera
actually is, and forwards the VIP there. Frigate's video (go2rtc), ONVIF/PTZ
and anything else keep working without a config change or restart.

**Full documentation, setup and source:**
[github.com/cfacer/frigate-camera-wanderer](https://github.com/cfacer/frigate-camera-wanderer)

## Quick start

Add the service to Frigate's `docker-compose.yml`. It also needs the `camnet`
network, a config file, and Frigate attached to `camnet`; the
[setup guide](https://github.com/cfacer/frigate-camera-wanderer#setup) walks
through all of it.

```yaml
services:
  frigate-camera-wanderer:
    image: cfacer/frigate-camera-wanderer:0.1
    restart: unless-stopped
    volumes:
      - ./frigate-camera-wanderer:/config:ro
    cap_add: [NET_ADMIN]
    sysctls:
      net.ipv4.ip_forward: "1"
    networks:
      camnet:
        ipv4_address: 10.250.0.2
      default: {}

networks:
  camnet:
    external: true
```

## Tags

| Tag | Points to |
| --- | --- |
| `latest` | The newest code on `main` |
| `X.Y.Z` (e.g. `0.1.0`) | Exactly that release |
| `X.Y` (e.g. `0.1`) | The newest patch release of that version |
| `X` (e.g. `0`) | The newest release with that major version |
| `sha-<commit>` | The build of one specific commit |

Each image is built for `linux/amd64` and `linux/arm64`. Releases are listed
on [GitHub](https://github.com/cfacer/frigate-camera-wanderer/releases).

## Configuration

The config is mounted at `/config/frigate-camera-wanderer.yaml`:

```yaml
vip_network: 10.250.0.0/24
cameras:
  living_room:
    vip: 10.250.0.207
    candidates: [192.168.10.7, 192.168.20.7]   # home, remote
```

Validate it before starting:

```sh
docker run --rm -v "$PWD/frigate-camera-wanderer:/config:ro" \
  cfacer/frigate-camera-wanderer:0.1 --check-config
```

See the
[configuration reference](https://github.com/cfacer/frigate-camera-wanderer#configuration)
for every option.

## License

[MIT](https://github.com/cfacer/frigate-camera-wanderer/blob/main/LICENSE)
