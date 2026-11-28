"""The polling loop that tracks where each camera is."""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .config import Camera, Config
from .network import Network
from .probe import probe as default_probe

log = logging.getLogger(__name__)

Probe = Callable[[ipaddress.IPv4Address, int, float, bool], bool]
# Called periodically; returns a new config to switch to, or None.
ConfigSource = Callable[[], Config | None]


@dataclass
class CameraState:
    camera: Camera
    # The real address the VIP currently points at, if any.
    target: ipaddress.IPv4Address | None = None
    # Whether the last check found the camera reachable.
    online: bool = False
    next_check: float = 0.0


class Service:
    def __init__(
        self,
        config: Config,
        network: Network,
        probe: Probe = default_probe,
        clock: Callable[[], float] = time.monotonic,
        config_source: ConfigSource | None = None,
        config_check_interval: float = 5.0,
    ) -> None:
        self.config = config
        self.network = network
        self.probe = probe
        self.clock = clock
        self.config_source = config_source
        self.config_check_interval = config_check_interval
        self.states = {cam.name: CameraState(cam) for cam in config.cameras}
        self.stop_event = threading.Event()

    def _reachable(self, camera: Camera, address: ipaddress.IPv4Address) -> bool:
        return self.probe(
            address, camera.probe_port, self.config.polling.timeout, camera.rtsp_check
        )

    def _targets(self) -> dict[ipaddress.IPv4Address, ipaddress.IPv4Address]:
        return {s.camera.vip: s.target for s in self.states.values() if s.target is not None}

    def check(self, state: CameraState) -> bool:
        """Check one camera, re-pointing its VIP if it moved. Returns True if NAT changed."""
        cam = state.camera
        polling = self.config.polling

        # Healthy path: the current target still answers, nothing to do.
        if state.target is not None and self._reachable(cam, state.target):
            if not state.online:
                log.info("%s: back online at %s", cam.name, state.target)
            state.online = True
            state.next_check = self.clock() + polling.healthy_interval
            return False

        if state.online:
            log.warning("%s: lost contact at %s, searching candidates", cam.name, state.target)
        state.online = False

        # Search: try the other candidates in configured order.
        for candidate in cam.candidates:
            if candidate == state.target:
                continue  # just failed above
            if self._reachable(cam, candidate):
                previous = state.target
                state.target = candidate
                state.online = True
                state.next_check = self.clock() + polling.healthy_interval
                if previous is None:
                    log.info(
                        "%s: found at %s, VIP %s now points there", cam.name, candidate, cam.vip
                    )
                else:
                    log.info(
                        "%s: moved %s -> %s, VIP %s re-pointed",
                        cam.name,
                        previous,
                        candidate,
                        cam.vip,
                    )
                return True

        log.info(
            "%s: not found at any candidate, retrying in %ss",
            cam.name,
            int(polling.searching_interval),
        )
        state.next_check = self.clock() + polling.searching_interval
        return False

    def run_once(self) -> None:
        """Check every camera that is due, then apply NAT changes."""
        now = self.clock()
        changed = [s for s in self.states.values() if s.next_check <= now and self.check(s)]
        if changed:
            self.network.apply(self._targets())
            for state in changed:
                self.network.flush_connections(state.camera.vip)

    def seconds_until_next(self) -> float:
        soonest = min(s.next_check for s in self.states.values())
        return max(0.0, soonest - self.clock())

    def reload(self, new: Config) -> None:
        """Switch to a new config without restarting.

        Unchanged cameras keep their state. Added cameras are searched for
        straight away; changed ones are re-checked straight away, keeping
        their current address if it is still a candidate. Removed cameras
        lose their VIP and NAT rule.
        """
        old = self.config
        if new.vip_network != old.vip_network:
            log.error(
                "config reload: vip_network changed %s -> %s; that needs a restart "
                "(and a matching compose.yaml change). Keeping the running config.",
                old.vip_network,
                new.vip_network,
            )
            return

        now = self.clock()
        old_targets = self._targets()
        old_vips = {cam.vip for cam in old.cameras}
        new_vips = {cam.vip for cam in new.cameras}
        polling = new.polling

        states: dict[str, CameraState] = {}
        for cam in new.cameras:
            prev = self.states.get(cam.name)
            if prev is None:
                log.info("%s: added (%s)", cam.name, _describe(cam))
                states[cam.name] = CameraState(cam)  # next_check 0: search now
            elif prev.camera == cam:
                # Unchanged, but honour shorter polling intervals right away.
                interval = polling.healthy_interval if prev.online else polling.searching_interval
                prev.next_check = min(prev.next_check, now + interval)
                states[cam.name] = prev
            else:
                log.info("%s: settings changed (%s)", cam.name, _describe(cam))
                keep = prev.target if prev.target in cam.candidates else None
                states[cam.name] = CameraState(
                    cam, target=keep, online=prev.online and keep is not None
                )
        for name, prev in self.states.items():
            if name not in states:
                log.info("%s: removed, releasing VIP %s", name, prev.camera.vip)

        self.config = new
        self.states = states

        # Claim new VIPs before pointing rules at them; release old ones after.
        for vip in sorted(new_vips - old_vips):
            self.network.claim(vip)
        new_targets = self._targets()
        if new_targets != old_targets:
            self.network.apply(new_targets)
        for vip in sorted(old_vips - new_vips):
            self.network.release(vip)
        for vip in sorted(old_targets.keys() | new_targets.keys()):
            if old_targets.get(vip) != new_targets.get(vip):
                self.network.flush_connections(vip)
        log.info("config reloaded: %d camera(s)", len(new.cameras))

    def _wait(self) -> None:
        if self.config_source is None:
            self.stop_event.wait(self.seconds_until_next())
            return
        # Wake at least every config_check_interval to look for config changes.
        deadline = self.clock() + self.seconds_until_next()
        while not self.stop_event.is_set():
            remaining = deadline - self.clock()
            if remaining <= 0:
                return
            if self.stop_event.wait(min(remaining, self.config_check_interval)):
                return
            new = self.config_source()
            if new is not None:
                self.reload(new)
                return  # reload may have scheduled checks sooner

    def run(self) -> None:
        self.network.setup([cam.vip for cam in self.config.cameras])
        self.network.apply({})  # start clean: no stale rules from a previous run
        for cam in self.config.cameras:
            log.info("%s: %s", cam.name, _describe(cam))
        while not self.stop_event.is_set():
            self.run_once()
            self._wait()

    def stop(self) -> None:
        self.stop_event.set()


def _describe(cam: Camera) -> str:
    return f"VIP {cam.vip}, candidates {', '.join(str(c) for c in cam.candidates)}"
