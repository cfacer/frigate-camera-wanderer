"""frigate-camera-wanderer: stable virtual IPs for cameras that move between networks."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys

from .config import Config, ConfigError, load_config, parse_duration
from .network import Network
from .service import Service
from .watch import FileWatcher

DEFAULT_CONFIG = "/config/frigate-camera-wanderer.yaml"

log = logging.getLogger("frigate_camera_wanderer")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frigate-camera-wanderer", description=__doc__)
    parser.add_argument(
        "-c",
        "--config",
        default=os.environ.get("FRIGATE_CAMERA_WANDERER_CONFIG", DEFAULT_CONFIG),
        help=f"path to the YAML config (default: {DEFAULT_CONFIG})",
    )
    parser.add_argument("--check-config", action="store_true", help="validate the config and exit")
    parser.add_argument(
        "--log-level", default=os.environ.get("FRIGATE_CAMERA_WANDERER_LOG_LEVEL", "INFO")
    )
    parser.add_argument(
        "--watch-interval",
        default=os.environ.get("FRIGATE_CAMERA_WANDERER_WATCH_INTERVAL", "5s"),
        help="how often to check the config file for changes, e.g. 5s; 0 disables (default: 5s)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)-7s %(message)s",
        stream=sys.stdout,
    )

    try:
        watch_interval = (
            0.0
            if args.watch_interval.strip() in ("0", "off")
            else parse_duration(args.watch_interval, "--watch-interval")
        )
        # Snapshot the file before loading it, so an edit made in between is still picked up.
        watcher = FileWatcher(args.config)
        config = load_config(args.config)
    except ConfigError as exc:
        log.error("config error: %s", exc)
        return 2
    if args.check_config:
        print(f"config OK: {len(config.cameras)} camera(s) on {config.vip_network}")
        return 0

    def changed_config() -> Config | None:
        if not watcher.poll():
            return None
        log.info("%s changed, reloading", args.config)
        try:
            return load_config(args.config)
        except ConfigError as exc:
            log.error("config reload failed, keeping the running config: %s", exc)
            return None

    service = Service(
        config,
        Network(config.vip_network),
        config_source=changed_config if watch_interval else None,
        config_check_interval=watch_interval or 5.0,
    )
    signal.signal(signal.SIGTERM, lambda *_: service.stop())
    signal.signal(signal.SIGINT, lambda *_: service.stop())
    try:
        service.run()
    except RuntimeError as exc:
        log.error("%s", exc)
        return 1
    log.info("stopped")
    return 0
