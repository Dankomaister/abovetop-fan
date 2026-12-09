# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

from dataclasses import asdict
import os

import pytest

from abovetop_fan import config
from abovetop_fan.models import Curve, Point
from abovetop_fan.transport.mock import MOCK_DEVICE


def curve(offset=0):
    return Curve((Point(30, 30 + offset), Point(45, 45), Point(60, 70), Point(80, 100)))


def backup():
    return {"format": config.FORMAT, "device": asdict(MOCK_DEVICE), "source": "mock",
            "active_profile": 3,
            "profiles": [{"profile": i + 1, **config.curve_to_json(curve(i))} for i in range(4)]}


@pytest.mark.parametrize("filename", ["fan.ini", "Fan.ini"])
def test_vendor_ini_case_and_xdg(tmp_path, monkeypatch, filename):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.read_speed_factor() == 8
    directory = tmp_path / "abovetop-fan"
    directory.mkdir()
    (directory / filename).write_text("[fan]\nspeed_factor = 7.5\n")
    assert config.read_speed_factor() == 7.5


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "invalid"])
def test_invalid_ini_factor(tmp_path, value):
    (tmp_path / "fan.ini").write_text(f"[fan]\nspeed_factor={value}")
    with pytest.raises(ValueError):
        config.read_speed_factor(tmp_path)


def test_xdg_backup_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert config.backup_directory().is_relative_to(tmp_path)


def test_atomic_file_round_trip_and_failed_replacement(tmp_path):
    path = tmp_path / "saved.json"
    initial = backup()
    config.save_json(path, initial)
    assert os.stat(path).st_mode & 0o077 == 0
    assert config.load_json(path) == initial
    with pytest.raises(ValueError):
        config.save_json(path, {"bad": float("nan")})
    assert config.load_json(path) == initial
    assert list(tmp_path.iterdir()) == [path]


def test_parse_orders_profiles_by_number():
    original = backup()
    original["profiles"].reverse()
    active, profiles = config.parse_backup(original)
    assert active == 2
    assert profiles == tuple(curve(i) for i in range(4))


@pytest.mark.parametrize("transform", [
    lambda d: d.update(format="unsupported"),
    lambda d: d.update(source=""),
    lambda d: d.update(active_profile="1"),
    lambda d: d.update(active_profile=True),
    lambda d: d.update(device=None),
    lambda d: d["profiles"].pop(),
    lambda d: d["profiles"][0].update(profile=2),
    lambda d: d["profiles"][0].update(profile=0),
    lambda d: d["profiles"][0].update(points=[]),
    lambda d: d["profiles"][0]["points"][0].update(temperature=float('inf')),
    lambda d: d["profiles"][0]["points"][0].update(pwm=None),
])
def test_invalid_backup_is_rejected_before_use(transform):
    original = backup()
    transform(original)
    with pytest.raises(ValueError):
        config.parse_backup(original)


def test_physical_readable_duplicate_points_can_round_trip():
    original = Curve((Point(40, 0), Point(42, 30), Point(42, 30), Point(68, 100)))
    assert config.curve_from_json(config.curve_to_json(original)) == original
