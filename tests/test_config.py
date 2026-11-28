import pytest

from frigate_camera_wanderer.config import ConfigError, parse_config, parse_duration

BASE = {
    "vip_network": "10.250.0.0/24",
    "cameras": {
        "driveway": {"vip": "10.250.0.207", "candidates": ["192.168.10.7", "192.168.20.7"]},
    },
}


def test_defaults_match_requested_schedule():
    cfg = parse_config(BASE)
    assert cfg.polling.healthy_interval == 3600
    assert cfg.polling.searching_interval == 300
    cam = cfg.cameras[0]
    assert cam.name == "driveway" and cam.probe_port == 554 and cam.rtsp_check


@pytest.mark.parametrize(
    ("raw", "seconds"),
    [("1h", 3600), ("5m", 300), ("3s", 3), ("250ms", 0.25), (90, 90), ("45", 45)],
)
def test_parse_duration(raw, seconds):
    assert parse_duration(raw, "x") == seconds


@pytest.mark.parametrize("raw", ["", "1d", "-5m", 0, True, "fast"])
def test_parse_duration_rejects(raw):
    with pytest.raises(ConfigError):
        parse_duration(raw, "x")


def test_polling_override():
    cfg = parse_config(
        {**BASE, "polling": {"healthy_interval": "10m", "searching_interval": "30s"}}
    )
    assert cfg.polling.healthy_interval == 600 and cfg.polling.searching_interval == 30


def _with_camera(**overrides):
    cam = {**BASE["cameras"]["driveway"], **overrides}
    return {**BASE, "cameras": {"driveway": cam}}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_with_camera(vip="10.251.0.7"), "outside vip_network"),
        (_with_camera(vip="10.250.0.255"), "broadcast"),
        (_with_camera(candidates=[]), "non-empty list"),
        (_with_camera(candidates=["10.250.0.9"]), "inside vip_network"),
        (_with_camera(candidates=["not-an-ip"]), "candidates"),
        (_with_camera(probe_port=70000), "probe_port"),
        ({**BASE, "vip_network": "10.250.0.1/24"}, "vip_network"),
        ({**BASE, "cameras": {}}, "non-empty mapping"),
    ],
)
def test_rejects_bad_config(data, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(data)


def test_rejects_duplicate_vip():
    data = {
        **BASE,
        "cameras": {
            "a": {"vip": "10.250.0.207", "candidates": ["192.168.10.7"]},
            "b": {"vip": "10.250.0.207", "candidates": ["192.168.10.8"]},
        },
    }
    with pytest.raises(ConfigError, match="already used by a"):
        parse_config(data)
