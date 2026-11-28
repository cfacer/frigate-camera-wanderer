"""Virtual IP and NAT management inside the container's own network namespace.

Each camera's virtual IP (VIP) is added as a /32 address on the interface
attached to the private VIP network, so this container answers ARP for it.
An nftables table then DNATs traffic for each VIP to the camera's current
real address, and masquerades it out of the container's uplink interface.

Nothing here touches the host: it all lives in this container's namespace.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import subprocess
from collections.abc import Callable, Mapping, Sequence

log = logging.getLogger(__name__)

TABLE = "frigate_camera_wanderer"

Runner = Callable[[Sequence[str], str | None], str]


def run(cmd: Sequence[str], stdin: str | None = None) -> str:
    result = subprocess.run(list(cmd), input=stdin, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {result.stderr.strip()}")
    return result.stdout


def render_ruleset(
    vip_network: ipaddress.IPv4Network,
    targets: Mapping[ipaddress.IPv4Address, ipaddress.IPv4Address],
) -> str:
    """Build the nftables script for the current VIP -> real-address map.

    The script recreates our table atomically, so a partially applied state
    is never visible.
    """
    dnat_lines = "".join(
        f"\t\tip daddr {vip} dnat to {target}\n" for vip, target in sorted(targets.items())
    )
    return (
        f"table ip {TABLE}\n"
        f"delete table ip {TABLE}\n"
        f"table ip {TABLE} {{\n"
        f"\tchain prerouting {{\n"
        f"\t\ttype nat hook prerouting priority dstnat; policy accept;\n"
        f"{dnat_lines}"
        f"\t}}\n"
        f"\tchain postrouting {{\n"
        f"\t\ttype nat hook postrouting priority srcnat; policy accept;\n"
        f"\t\tip saddr {vip_network} ip daddr != {vip_network} masquerade\n"
        f"\t}}\n"
        f"}}\n"
    )


def find_interface(vip_network: ipaddress.IPv4Network, runner: Runner = run) -> str:
    """Return the name of the interface whose primary address is in vip_network."""
    data = json.loads(runner(["ip", "-j", "-4", "addr", "show"], None))
    for link in data:
        for addr in link.get("addr_info", []):
            if addr.get("family") != "inet":
                continue
            if ipaddress.IPv4Address(addr["local"]) in vip_network:
                return link["ifname"]
    raise RuntimeError(
        f"no interface has an address in {vip_network}; "
        "is this container attached to the VIP network?"
    )


class Network:
    """Applies VIP addresses and NAT rules via the ip/nft/conntrack tools."""

    def __init__(self, vip_network: ipaddress.IPv4Network, runner: Runner = run) -> None:
        self.vip_network = vip_network
        self.runner = runner
        self.interface: str | None = None

    def setup(self, vips: Sequence[ipaddress.IPv4Address]) -> None:
        self.interface = find_interface(self.vip_network, self.runner)
        log.info("VIP interface is %s", self.interface)
        for vip in vips:
            self.claim(vip)

    def claim(self, vip: ipaddress.IPv4Address) -> None:
        # 'replace' is idempotent, so restarts don't fail on existing addresses.
        self.runner(["ip", "addr", "replace", f"{vip}/32", "dev", self._iface()], None)
        log.info("claimed VIP %s", vip)

    def release(self, vip: ipaddress.IPv4Address) -> None:
        try:
            self.runner(["ip", "addr", "del", f"{vip}/32", "dev", self._iface()], None)
            log.info("released VIP %s", vip)
        except RuntimeError as exc:
            log.warning("could not release VIP %s: %s", vip, exc)

    def _iface(self) -> str:
        if self.interface is None:
            raise RuntimeError("Network.setup() must run before claiming VIPs")
        return self.interface

    def apply(self, targets: Mapping[ipaddress.IPv4Address, ipaddress.IPv4Address]) -> None:
        self.runner(["nft", "-f", "-"], render_ruleset(self.vip_network, targets))

    def flush_connections(self, vip: ipaddress.IPv4Address) -> None:
        """Drop tracked connections to a VIP so clients reconnect to the new target."""
        try:
            self.runner(["conntrack", "-D", "-d", str(vip)], None)
        except RuntimeError as exc:
            # conntrack exits non-zero when nothing matched; that's fine.
            log.debug("conntrack flush for %s: %s", vip, exc)
