# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Public values use Celsius, percent and zero-based hardware profile indices."""
from dataclasses import dataclass
import math
import struct


def profile_index(value: int) -> int:
    if type(value) is not int or not 0 <= value <= 3:
        raise ValueError("Hardware profile must be an integer from 0 to 3")
    return value


def wire_index(number: int) -> int:
    if type(number) is not int or not 1 <= number <= 4:
        raise ValueError("Profile must be an integer from 1 to 4")
    return number - 1


def finite_number(value, name):
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} exceeds numeric range") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


def validated_factor(value):
    value = finite_number(value, "Speed factor")
    if value <= 0:
        raise ValueError("Speed factor must be positive")
    return value


@dataclass(frozen=True)
class Point:
    temperature: float
    pwm: float


@dataclass(frozen=True)
class Curve:
    points: tuple[Point, ...]

    def __post_init__(self):
        try:
            points = tuple(self.points)
        except TypeError as exc:
            raise ValueError("A curve requires a sequence of four Point objects") from exc
        if not all(isinstance(point, Point) for point in points):
            raise ValueError("Each curve point requires temperature and PWM coordinates")
        object.__setattr__(self, "points", points)

    def validate(self) -> None:
        if len(self.points) != 4:
            raise ValueError("A curve requires exactly four points")
        previous = None
        for point in self.points:
            t = finite_number(point.temperature, "Temperature")
            p = finite_number(point.pwm, "PWM")
            if not (20 <= t <= 100 and 0 <= p <= 100):
                raise ValueError("Temperature must be 20–100 °C and PWM must be 0–100%")
            # Check both the user's values and the actual float32 coordinates.
            if previous is not None:
                for a, b in ((previous, (t, p)), (_wire_point(*previous), _wire_point(t, p))):
                    if b[0] < a[0] or b[1] < a[1]:
                        raise ValueError("Temperature and PWM must be nondecreasing")
                    if b[0] == a[0] and b[1] != a[1]:
                        raise ValueError("Points at the same temperature must have identical PWM")
            previous = t, p


def _wire_point(temperature, pwm):
    return struct.unpack(">ff", struct.pack(">ff", temperature, pwm))


@dataclass(frozen=True)
class Telemetry:
    temperature: float
    profile: int
    pwm: int
    raw_speed: int
    rpm: int
    reserved: bytes


@dataclass(frozen=True)
class CurveResponse:
    profile: int
    curve: Curve
    tail: bytes


@dataclass(frozen=True)
class ProfileStatus:
    profile: int
    tail: bytes


@dataclass(frozen=True)
class ProgramIndication:
    """Uninterpreted bytes following the inbound 02 05 prefix."""
    payload: bytes
