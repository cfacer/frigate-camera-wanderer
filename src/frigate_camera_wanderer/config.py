"""Configuration loading and validation."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$")
_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, None: 1}


class ConfigError(ValueError):
    """Raised when the configuration file is invalid."""


def parse_duration(value: object, field_name: str) -> float:
    """Parse '1h', '5m', '3s', '250ms' or a bare number of seconds."""
    if isinstance(value, bool):
        raise ConfigError(f"{field_name}: expected a duration, got {value!r}")
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        match = _DURATION_RE.match(str(value))
        if not match:
            raise ConfigError(f"{field_name}: invalid duration {value!r} (use e.g. 1h, 5m, 3s)")
        seconds = float(match.group(1)) * _UNITS[match.group(2)]
    if seconds <= 0:
        raise ConfigError(f"{field_name}: duration must be positive")
    return seconds


@dataclass(frozen=True)
class Polling:
    # How often to re-check a camera that is currently reachable.
    healthy_interval: float = 3600.0
    # How often to scan all candidates for a camera that is not reachable.
    searching_interval: float = 300.0
    # Per-connection timeout for a single probe.
    timeout: float = 3.0


@dataclass(frozen=True)
class Camera:
    name: str
    vip: ipaddress.IPv4Address
    candidates: tuple[ipaddress.IPv4Address, ...]
    probe_port: int = 554
    # Send an RTSP OPTIONS request to confirm the device speaks RTSP,
    # rather than accepting any open TCP port.
    rtsp_check: bool = True


@dataclass(frozen=True)
class Config:
    vip_network: ipaddress.IPv4Network
    polling: Polling
    cameras: tuple[Camera, ...] = field(default_factory=tuple)


def _ip(value: object, where: str) -> ipaddress.IPv4Address:
    try:
        return ipaddress.IPv4Address(str(value))
    except ValueError as exc:
        raise ConfigError(f"{where}: {exc}") from None


def parse_config(data: object) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("top level must be a mapping")

    try:
        vip_network = ipaddress.IPv4Network(str(data.get("vip_network", "")), strict=True)
    except ValueError as exc:
        raise ConfigError(f"vip_network: {exc}") from None

    raw_polling = data.get("polling") or {}
    if not isinstance(raw_polling, dict):
        raise ConfigError("polling must be a mapping")
    defaults = Polling()
    polling = Polling(
        healthy_interval=parse_duration(
            raw_polling.get("healthy_interval", defaults.healthy_interval),
            "polling.healthy_interval",
        ),
        searching_interval=parse_duration(
            raw_polling.get("searching_interval", defaults.searching_interval),
            "polling.searching_interval",
        ),
        timeout=parse_duration(raw_polling.get("timeout", defaults.timeout), "polling.timeout"),
    )

    raw_cameras = data.get("cameras")
    if not isinstance(raw_cameras, dict) or not raw_cameras:
        raise ConfigError("cameras must be a non-empty mapping of name -> settings")

    cameras: list[Camera] = []
    seen_vips: dict[ipaddress.IPv4Address, str] = {}
    for name, raw in raw_cameras.items():
        where = f"cameras.{name}"
        if not isinstance(raw, dict):
            raise ConfigError(f"{where} must be a mapping")
        vip = _ip(raw.get("vip"), f"{where}.vip")
        if vip not in vip_network:
            raise ConfigError(f"{where}.vip {vip} is outside vip_network {vip_network}")
        if vip in (vip_network.network_address, vip_network.broadcast_address):
            raise ConfigError(f"{where}.vip {vip} is the network or broadcast address")
        if vip in seen_vips:
            raise ConfigError(f"{where}.vip {vip} is already used by {seen_vips[vip]}")
        seen_vips[vip] = str(name)

        raw_candidates = raw.get("candidates")
        if not isinstance(raw_candidates, list) or not raw_candidates:
            raise ConfigError(f"{where}.candidates must be a non-empty list of IP addresses")
        candidates = tuple(_ip(c, f"{where}.candidates") for c in raw_candidates)
        for c in candidates:
            if c in vip_network:
                raise ConfigError(f"{where}.candidates: {c} is inside vip_network {vip_network}")

        port = raw.get("probe_port", 554)
        if not isinstance(port, int) or not 0 < port < 65536:
            raise ConfigError(f"{where}.probe_port must be a TCP port number")

        cameras.append(
            Camera(
                name=str(name),
                vip=vip,
                candidates=candidates,
                probe_port=port,
                rtsp_check=bool(raw.get("rtsp_check", True)),
            )
        )

    return Config(vip_network=vip_network, polling=polling, cameras=tuple(cameras))


def load_config(path: str | Path) -> Config:
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from None
    return parse_config(data)
