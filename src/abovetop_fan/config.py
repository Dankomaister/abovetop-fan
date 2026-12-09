# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Versioned JSON backups, curve interchange and optional vendor INI import."""
import configparser
from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile

from .models import Curve, Point, finite_number, validated_factor, wire_index

FORMAT = "abovetop-fan/v1"


def curve_to_json(curve):
    return {"points": [asdict(point) for point in curve.points]}


def curve_from_json(data):
    if not isinstance(data, dict) or not isinstance(data.get("points"), list):
        raise ValueError("Expected an object containing a points array")
    points = []
    for item in data["points"]:
        if not isinstance(item, dict) or set(item) != {"temperature", "pwm"}:
            raise ValueError("Each point needs temperature and pwm fields")
        points.append(Point(finite_number(item["temperature"], "Temperature"),
                            finite_number(item["pwm"], "PWM")))
    curve = Curve(tuple(points))
    curve.validate()
    return curve


def parse_backup(data):
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("Unrecognized backup format")
    if data.get("source") not in ("mock", "hardware") or not isinstance(data.get("device"), dict):
        raise ValueError("Backup is missing its source or controller identity")
    active = wire_index(data.get("active_profile"))
    profiles = data.get("profiles")
    if not isinstance(profiles, list) or len(profiles) != 4:
        raise ValueError("Backup requires four numbered profiles")
    curves = {}
    for entry in profiles:
        if not isinstance(entry, dict):
            raise ValueError("Invalid backup entry")
        index = wire_index(entry.get("profile"))
        if index in curves:
            raise ValueError("Duplicate profile in backup")
        curves[index] = curve_from_json(entry)
    return active, tuple(curves[i] for i in range(4))


def load_json(path):
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):
    path = Path(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as file:
            temp = Path(file.name)
            json.dump(data, file, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
        # Keep the new directory entry durable before any hardware mutation.
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def backup_directory():
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return root / "abovetop-fan/backups"


def read_speed_factor(directory=None):
    """Prefer XDG fan.ini, accepting the capitalized Windows filename as well."""
    root = Path(directory) if directory is not None else (
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "abovetop-fan")
    for filename in ("fan.ini", "Fan.ini"):
        path = root / filename
        if path.is_file():
            parser = configparser.ConfigParser(interpolation=None)
            with path.open(encoding="utf-8-sig") as file:
                try:
                    parser.read_file(file)
                    return validated_factor(parser.getfloat("fan", "speed_factor", fallback=8.0))
                except configparser.Error as exc:
                    raise ValueError(f"Invalid settings in {path}: {exc}") from exc
    return 8.0
