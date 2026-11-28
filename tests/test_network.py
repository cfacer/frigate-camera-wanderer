import ipaddress
import json

import pytest

from frigate_camera_wanderer.network import Network, find_interface, render_ruleset

NET = ipaddress.IPv4Network("10.250.0.0/24")
ip = ipaddress.IPv4Address


def test_render_ruleset():
    script = render_ruleset(
        NET, {ip("10.250.0.208"): ip("192.168.20.8"), ip("10.250.0.207"): ip("192.168.10.7")}
    )
    assert script.startswith(
        "table ip frigate_camera_wanderer\ndelete table ip frigate_camera_wanderer\n"
    )
    assert "ip daddr 10.250.0.207 dnat to 192.168.10.7" in script
    assert "ip daddr 10.250.0.208 dnat to 192.168.20.8" in script
    assert "ip saddr 10.250.0.0/24 ip daddr != 10.250.0.0/24 masquerade" in script
    assert script.index("10.250.0.207") < script.index("10.250.0.208")  # stable ordering


def test_render_empty_ruleset_has_no_dnat():
    assert "dnat" not in render_ruleset(NET, {})


ADDRS = [
    {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1"}]},
    {"ifname": "eth0", "addr_info": [{"family": "inet", "local": "172.18.0.2"}]},
    {"ifname": "eth1", "addr_info": [{"family": "inet", "local": "10.250.0.2"}]},
]


def test_find_interface():
    assert find_interface(NET, lambda cmd, stdin: json.dumps(ADDRS)) == "eth1"


def test_find_interface_missing():
    with pytest.raises(RuntimeError, match="attached to the VIP network"):
        find_interface(NET, lambda cmd, stdin: json.dumps(ADDRS[:2]))


def test_setup_claims_vips_and_flush_tolerates_no_match():
    calls = []

    def runner(cmd, stdin):
        calls.append(list(cmd))
        if cmd[0] == "ip" and "-j" in cmd:
            return json.dumps(ADDRS)
        if cmd[0] == "conntrack":
            raise RuntimeError("0 flow entries have been deleted")
        return ""

    net = Network(NET, runner)
    net.setup([ip("10.250.0.207")])
    assert ["ip", "addr", "replace", "10.250.0.207/32", "dev", "eth1"] in calls
    net.flush_connections(ip("10.250.0.207"))  # must not raise
    net.release(ip("10.250.0.207"))
    assert ["ip", "addr", "del", "10.250.0.207/32", "dev", "eth1"] in calls
