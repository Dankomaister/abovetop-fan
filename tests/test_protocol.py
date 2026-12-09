# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Captured hardware transactions, static encoder vectors and synthetic error cases."""
import json
from pathlib import Path
import struct
import pytest

from abovetop_fan import protocol as p
from abovetop_fan.config import parse_backup
from abovetop_fan.models import Curve, CurveResponse, Point, ProfileStatus, ProgramIndication, wire_index

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = json.loads((FIXTURES / "telemetry-golden.json").read_text())
CAPTURE = json.loads((FIXTURES / "curve-samples.json").read_text())


@pytest.mark.parametrize("packet,temp,index,pwm,raw,rpm", GOLDEN)
def test_golden_hardware(packet, temp, index, pwm, raw, rpm):
    result = p.decode_report(bytes.fromhex(packet))
    assert result.temperature == pytest.approx(temp)
    assert (result.profile, result.pwm, result.raw_speed, result.rpm) == (index, pwm, raw, rpm)
    assert result.reserved == bytes(4)


@pytest.mark.parametrize("row", [row for row in CAPTURE["reports"] if "coordinates" in row])
def test_configuration_hardware(row):
    raw = bytes.fromhex(row["hex"])
    report = p.decode_report(raw)
    assert isinstance(report, CurveResponse)
    assert report.profile == raw[2] and len(raw) == row["length"] == 65
    assert len(report.tail) == 30
    assert [v for point in report.curve.points for v in (point.temperature, point.pwm)] == row["coordinates"]
    # Independent static write layout applied to a captured input.
    assert p.encode_program(report.profile, report.curve) == raw[:1] + b"\x05" + raw[2:35] + bytes(30)


@pytest.mark.parametrize("operation,first_pwm", [("edit", 21), ("restore", 20)])
def test_physical_program_and_readback(operation, first_pwm):
    capture = json.loads((FIXTURES / "program-roundtrip.json").read_text())
    transaction = capture["transactions"][operation]
    curve = Curve((Point(40, first_pwm), Point(45, 35), Point(58, 60), Point(68, 100)))
    assert p.encode_program(1, curve) == bytes.fromhex(transaction["program"]["hex"])
    assert p.encode_request(1) == bytes.fromhex(transaction["request"]["hex"])
    indication = p.decode_report(bytes.fromhex(transaction["indication"]["hex"]))
    assert indication == ProgramIndication(bytes(63))
    received = p.decode_report(bytes.fromhex(transaction["response"]["hex"]))
    assert received == CurveResponse(1, curve, bytes(30))


@pytest.mark.parametrize("index", range(4))
def test_request_and_select(index):
    assert wire_index(index + 1) == index
    assert p.encode_select(index) == bytes([2, 3, index]) + bytes(62)
    assert p.encode_request(index) == bytes([2, 4, index]) + bytes(62)


@pytest.mark.parametrize("packet", [
    b"", bytes(13), b"\1", b"\1" + bytes(11), b"\1" + bytes(13),
    b"\2\4\0" + bytes(32), b"\2" + bytes(63), b"\2" + bytes(65),
    bytes([2, 3, 0]) + bytes(62), bytes([2, 4, 4]) + bytes(62),
    bytes.fromhex("017fc000000000000000000000"),
    struct.pack(">BfBBH4s", 1, 21, 4, 0, 0, bytes(4)),
    struct.pack(">BfBBH4s", 1, 21, 0, 101, 0, bytes(4)),
    struct.pack(">BBB8f30x", 2, 4, 1, float("inf"), *range(7))
])
def test_reject_invalid_packets(packet):
    with pytest.raises(p.ProtocolError):
        p.decode_report(packet)


def test_unknown_fields_preserved():
    tail = bytes(range(62))
    assert p.decode_report(b"\2\2\3" + tail) == ProfileStatus(3, tail)
    opaque = bytes(reversed(range(63)))
    assert p.decode_report(b"\2\5" + opaque) == ProgramIndication(opaque)
    report = bytes.fromhex(next(r["hex"] for r in CAPTURE["reports"] if "coordinates" in r))
    assert p.decode_report(report[:35] + tail[:30]).tail == tail[:30]
    assert p.decode_report(bytes.fromhex(GOLDEN[0][0])[:9] + b"rsvd").reserved == b"rsvd"


@pytest.mark.parametrize("factor", [0, -0.5, True, float("nan"), float("inf"), "8"])
def test_invalid_factor(factor):
    with pytest.raises(ValueError):
        p.decode_report(bytes.fromhex(GOLDEN[0][0]), factor)


def test_speed_scaling_and_truncation():
    packet = struct.pack(">BfBBH4s", 1, 48, 0, 50, 37, bytes(4))
    for factor in (0.1, 2.5, 3, 10.1):
        assert p.decode_report(packet, factor).rpm == int(37 / factor)


@pytest.mark.parametrize("index", [-1, 4, True, 1.0, None])
def test_invalid_index(index):
    with pytest.raises(ValueError):
        p.encode_request(index)


@pytest.mark.parametrize("coords", [
    [(19, 40)] * 4, [(101, 40)] * 4, [(20, 101)] * 4, [(50, -1)] * 4,
    [(40, 50), (41, 50), (39, 50), (60, 90)],
    [(40, 50), (41, 50), (42, 49), (60, 90)],
    [(40, 40), (40, 50), (50, 60), (60, 90)],
    [(40, 40), (40.00000001, 50), (50, 60), (60, 90)],
    [(float("nan"), 35)] * 4, [(40, float("inf"))] * 4, [(40, 35)] * 3,
])
def test_reject_invalid_writes(coords):
    with pytest.raises(ValueError):
        p.encode_program(0, Curve(tuple(Point(*point) for point in coords)))


def test_backup_preserves_duplicate_points_from_hardware():
    from abovetop_fan.config import FORMAT, curve_to_json
    captured = p.decode_report(bytes.fromhex(CAPTURE["reports"][0]["hex"]))
    synthetic = Curve(tuple(Point(t, t) for t in (30, 45, 60, 90)))
    profiles = [dict(profile=i + 1, **curve_to_json(captured.curve if i == captured.profile else synthetic))
                for i in range(4)]
    active, curves = parse_backup(dict(format=FORMAT, source="mock", device={},
                                       active_profile=1, profiles=profiles))
    assert active == 0 and curves[3].points[1] == curves[3].points[2]


def test_curve_owns_immutable_coordinates():
    points = [Point(40, 35)] * 4
    curve = Curve(points)
    points[0] = Point(20, 0)
    assert curve.points == (Point(40, 35),) * 4
    with pytest.raises(ValueError):
        Curve([None] * 4)
