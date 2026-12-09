# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""FanController V1.2 numbered HID reports. Offsets include the report ID."""
import enum
import struct

from .models import (
    Curve, CurveResponse, Point, ProfileStatus, ProgramIndication, Telemetry, finite_number,
    profile_index, validated_factor,
)


class Command(enum.IntEnum):
    PROFILE_STATUS = 2  # input only
    SELECT = 3
    CURVE = 4           # request and response
    PROGRAM = 5


REPORT_SIZE = 65
TELEMETRY = struct.Struct(">BfBBH4s")
CURVE = struct.Struct(">BBB8f")


class ProtocolError(ValueError):
    """The report does not match a supported wire format."""


def encode_request(profile: int) -> bytes:
    return bytes([2, Command.CURVE, profile_index(profile)]) + bytes(62)


def encode_select(profile: int) -> bytes:
    return bytes([2, Command.SELECT, profile_index(profile)]) + bytes(62)


def encode_program(profile: int, curve: Curve) -> bytes:
    profile_index(profile)
    curve.validate()
    coords = [n for p in curve.points for n in (p.temperature, p.pwm)]
    return CURVE.pack(2, Command.PROGRAM, profile, *coords) + bytes(30)


def decode_report(packet: bytes, speed_factor: float = 8.0) -> Telemetry | CurveResponse | ProfileStatus | ProgramIndication:
    if not packet:
        raise ProtocolError("Empty HID report")
    if packet[0] == 1:
        if len(packet) != TELEMETRY.size:
            raise ProtocolError(f"Telemetry has {len(packet)} bytes, expected 13")
        _, temperature, profile, pwm, raw, tail = TELEMETRY.unpack(packet)
        factor = validated_factor(speed_factor)
        try:
            finite_number(temperature, "Controller temperature")
            profile_index(profile)
            if pwm > 100:
                raise ValueError("Telemetry PWM exceeds 100%")
        except ValueError as exc:
            raise ProtocolError(str(exc)) from exc
        try:
            rpm = int(raw / factor)
        except OverflowError:  # Extreme, finite positive factors can overflow double.
            numerator, denominator = factor.as_integer_ratio()
            rpm = raw * denominator // numerator
        return Telemetry(temperature, profile, pwm, raw, rpm, tail)
    if packet[0] != 2:
        raise ProtocolError(f"Unknown HID report ID 0x{packet[0]:02x}")
    if len(packet) != REPORT_SIZE:
        raise ProtocolError(f"Configuration report has {len(packet)} bytes, expected 65")
    if packet[1] == Command.PROGRAM:
        return ProgramIndication(bytes(packet[2:]))
    try:
        profile = profile_index(packet[2])
    except ValueError as exc:
        raise ProtocolError(str(exc)) from exc
    if packet[1] == Command.PROFILE_STATUS:
        return ProfileStatus(profile, bytes(packet[3:]))
    if packet[1] != Command.CURVE:
        raise ProtocolError(f"Unknown input command 0x{packet[1]:02x}")
    coords = CURVE.unpack_from(packet)[3:]
    try:
        for value in coords:
            finite_number(value, "Curve coordinate")
    except ValueError as exc:
        raise ProtocolError(str(exc)) from exc
    points = tuple(Point(t, p) for t, p in zip(coords[::2], coords[1::2]))
    return CurveResponse(profile, Curve(points), bytes(packet[CURVE.size:]))
