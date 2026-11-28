import ipaddress

from frigate_camera_wanderer.config import parse_config
from frigate_camera_wanderer.service import Service

ip = ipaddress.IPv4Address
HOME, REMOTE, VIP = ip("192.168.10.7"), ip("192.168.20.7"), ip("10.250.0.207")
CONFIG = parse_config(
    {
        "vip_network": "10.250.0.0/24",
        "cameras": {"driveway": {"vip": str(VIP), "candidates": [str(HOME), str(REMOTE)]}},
    }
)


class FakeNetwork:
    def __init__(self):
        self.applied = []
        self.flushed = []
        self.claimed = []
        self.released = []

    def setup(self, vips):
        pass

    def claim(self, vip):
        self.claimed.append(vip)

    def release(self, vip):
        self.released.append(vip)

    def apply(self, targets):
        self.applied.append(dict(targets))

    def flush_connections(self, vip):
        self.flushed.append(vip)


class World:
    """Fake clock + a set of addresses where a camera currently answers."""

    def __init__(self):
        self.now = 0.0
        self.up: set = set()
        self.probes: list = []

    def probe(self, address, port, timeout, rtsp_check):
        self.probes.append(address)
        return address in self.up


def make():
    world, net = World(), FakeNetwork()
    svc = Service(CONFIG, net, probe=world.probe, clock=lambda: world.now)
    return svc, world, net


def test_finds_camera_at_startup():
    svc, world, net = make()
    world.up = {REMOTE}
    svc.run_once()
    assert net.applied == [{VIP: REMOTE}]
    assert net.flushed == [VIP]
    assert svc.seconds_until_next() == 3600


def test_healthy_camera_is_only_rechecked_hourly():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    world.probes.clear()
    world.now = 3599
    svc.run_once()
    assert world.probes == []  # not due yet
    world.now = 3600
    svc.run_once()
    assert world.probes == [HOME]  # one cheap probe of the current address only
    assert len(net.applied) == 1  # nothing re-applied


def test_move_is_detected_and_vip_repointed():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    world.up = {REMOTE}
    world.now = 3600
    svc.run_once()
    assert net.applied[-1] == {VIP: REMOTE}
    assert net.flushed == [VIP, VIP]


def test_missing_camera_is_searched_every_five_minutes():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    world.up = set()
    world.now = 3600
    svc.run_once()
    assert svc.seconds_until_next() == 300
    # Rule is left pointing at the last known address while offline.
    assert net.applied == [{VIP: HOME}]
    world.now += 300
    world.up = {REMOTE}
    svc.run_once()
    assert net.applied[-1] == {VIP: REMOTE}
    assert svc.seconds_until_next() == 3600


def test_camera_returning_to_same_address_needs_no_change():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    world.up = set()
    world.now = 3600
    svc.run_once()
    world.up = {HOME}
    world.now += 300
    svc.run_once()
    assert net.applied == [{VIP: HOME}]
    assert svc.states["driveway"].online


VIP2, OTHER = ip("10.250.0.208"), ip("192.168.30.7")


def config(cameras, **polling):
    return parse_config({"vip_network": "10.250.0.0/24", "polling": polling, "cameras": cameras})


def driveway(vip=VIP, candidates=(HOME, REMOTE)):
    return {"vip": str(vip), "candidates": [str(c) for c in candidates]}


def test_reload_unchanged_config_is_a_no_op():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    svc.reload(config({"driveway": driveway()}))
    assert net.applied == [{VIP: HOME}]
    assert net.claimed == net.released == []
    assert svc.seconds_until_next() == 3600
    assert svc.states["driveway"].online


def test_reload_adds_camera_and_searches_for_it_now():
    svc, world, net = make()
    world.up = {HOME, OTHER}
    svc.run_once()
    svc.reload(config({"driveway": driveway(), "porch": driveway(VIP2, [OTHER])}))
    assert net.claimed == [VIP2]
    assert svc.seconds_until_next() == 0
    svc.run_once()
    assert net.applied[-1] == {VIP: HOME, VIP2: OTHER}


def test_reload_removes_camera():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    svc.reload(config({"porch": driveway(VIP2, [OTHER])}))
    assert net.applied[-1] == {}
    assert net.released == [VIP]
    assert net.flushed[-1] == VIP
    assert "driveway" not in svc.states


def test_reload_vip_change_moves_rule_to_new_vip():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    svc.reload(config({"driveway": driveway(vip=VIP2)}))
    assert net.claimed == [VIP2]
    assert net.released == [VIP]
    assert net.applied[-1] == {VIP2: HOME}  # current address kept, no outage
    assert set(net.flushed[-2:]) == {VIP, VIP2}


def test_reload_dropping_current_candidate_searches_the_rest():
    svc, world, net = make()
    world.up = {HOME, REMOTE}
    svc.run_once()
    svc.reload(config({"driveway": driveway(candidates=[REMOTE])}))
    assert net.applied[-1] == {}  # old address is no longer a candidate
    svc.run_once()
    assert net.applied[-1] == {VIP: REMOTE}


def test_reload_shorter_interval_takes_effect_immediately():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    svc.reload(config({"driveway": driveway()}, healthy_interval="10m"))
    assert svc.seconds_until_next() == 600


def test_reload_rejects_vip_network_change():
    svc, world, net = make()
    world.up = {HOME}
    svc.run_once()
    new = parse_config(
        {
            "vip_network": "10.251.0.0/24",
            "cameras": {"x": {"vip": "10.251.0.9", "candidates": [str(OTHER)]}},
        }
    )
    svc.reload(new)
    assert svc.config is CONFIG
    assert net.applied == [{VIP: HOME}]


def test_run_loop_picks_up_new_config():
    world, net = World(), FakeNetwork()
    world.up = {HOME, OTHER}
    pending = [config({"driveway": driveway(), "porch": driveway(VIP2, [OTHER])})]

    def source():
        return pending.pop() if pending else None

    svc = Service(CONFIG, net, probe=world.probe, clock=lambda: world.now, config_source=source)
    svc.stop_event.wait = lambda timeout: (setattr(world, "now", world.now + timeout), False)[1]
    svc.run_once()
    svc._wait()  # wakes after config_check_interval, finds the new config
    assert world.now == 5
    assert "porch" in svc.states
    svc.run_once()
    assert net.applied[-1] == {VIP: HOME, VIP2: OTHER}
