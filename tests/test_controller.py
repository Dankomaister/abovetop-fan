# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Transactional behavior exercised only through the in-memory controller."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import struct
import threading
import time

import pytest

from abovetop_fan import config, protocol
from abovetop_fan.controller import Controller, VerificationError
from abovetop_fan.models import Curve, Point
from abovetop_fan.transport import MockTransport, TransportError
from abovetop_fan.transport.mock import MOCK_DEVICE, SYNTHETIC_PROFILES


def synthetic_curve(profile):
    return Curve(tuple(Point(t, p) for t, p in SYNTHETIC_PROFILES[profile]))


def mutations(transport):
    return [frame for frame in transport.writes if frame[1] in (3, 5)]


@contextmanager
def connected(tmp_path, transport=None, **options):
    transport = transport if transport is not None else MockTransport(.02)
    controller = Controller(transport, backup_dir=tmp_path / "backups", timeout=.35, **options)
    controller.connect()
    try:
        yield controller, transport
    finally:
        controller.disconnect()


class InterleavedMock(MockTransport):
    def write(self, packet):
        if packet[1] == 4:
            # One malformed report, one telemetry sample and a good curve for the wrong profile.
            self.inject(b'\x02\x04')
            self.inject(struct.pack(">BfBBH4s", 1, 45, 0, 30, 5520, bytes(4)))
            index = (packet[2] + 1) % 4
            coords = [n for point in self.curves[index] for n in point]
            self.inject(struct.pack(">BBB8f30x", 2, 4, index, *coords))
        super().write(packet)


def test_lifecycle_and_stale_sample(tmp_path):
    with connected(tmp_path, stale_after=.035) as (controller, device):
        assert controller.devices() == [MOCK_DEVICE]
        assert controller.wait_telemetry().profile == 0
        assert controller.telemetry_timestamp is not None
        device.telemetry_enabled = False
        with pytest.raises(TimeoutError):
            controller.wait_telemetry(after=time.monotonic() + 1, timeout=.1)
        assert controller.status() is None
        assert controller.connected
        assert device.writes == []
    assert not controller.connected
    assert controller.status() is None
    assert controller.telemetry_timestamp is None
    controller.disconnect()


def test_browsing_interleaved_and_malformed_traffic(tmp_path):
    mock = InterleavedMock(.1)
    mock.telemetry_enabled = False
    with connected(tmp_path, mock) as (controller, _):
        assert controller.read_all_curves() == tuple(synthetic_curve(i) for i in range(4))
        assert controller.wait_telemetry().rpm == 690
        assert mock.active_profile == 0
        assert all(frame[1] == 4 for frame in mock.writes)


def test_missing_curve_response_and_late_message(tmp_path):
    mock = InterleavedMock()
    mock.drop_responses = True
    with connected(tmp_path, mock) as (controller, _):
        with pytest.raises(TimeoutError):
            controller.read_curve(2)
        mock.drop_responses = False
        assert controller.read_curve(0) == synthetic_curve(0)
        assert mutations(mock) == []


def test_single_reader_and_serialized_requests(tmp_path):
    entered = threading.Event()
    release = threading.Event()
    reader_threads = set()

    class HeldRequest(MockTransport):
        def read(self, timeout_ms):
            reader_threads.add(threading.get_ident())
            return super().read(timeout_ms)

        def write(self, frame):
            if frame[2] == 1:
                entered.set()
                if not release.wait(2):
                    raise AssertionError("Reader did not release first transaction")
            super().write(frame)

    mock = HeldRequest(.01)
    with connected(tmp_path, mock) as (controller, _), ThreadPoolExecutor(2) as pool:
        first = pool.submit(controller.read_curve, 1)
        assert entered.wait(1)
        second_started = threading.Event()

        def request_other_curve():
            second_started.set()
            return controller.read_curve(2)

        second = pool.submit(request_other_curve)
        assert second_started.wait(1)
        assert mock.writes == []
        release.set()
        assert first.result(2) == synthetic_curve(1)
        assert second.result(2) == synthetic_curve(2)
    assert [frame[2] for frame in mock.writes] == [1, 2]
    assert len(reader_threads) == 1


def test_disconnect_wakes_pending_read_and_reconnect_starts_passively(tmp_path):
    requested = threading.Event()

    class MissingReply(MockTransport):
        def write(self, packet):
            super().write(packet)
            requested.set()

    mock = MissingReply(.02)
    with connected(tmp_path, mock) as (controller, _), ThreadPoolExecutor(1) as pool:
        assert controller.wait_telemetry().profile == 0
        mock.drop_responses = True
        pending = pool.submit(controller.read_curve, 3)
        assert requested.wait(.5)
        mock.unplug()
        with pytest.raises(TransportError, match="disconnected"):
            pending.result(1)
        assert not controller.connected
        assert controller.status() is None
        assert controller.devices() == []
        previous_writes = mock.writes.copy()
        mock.plug()
        controller.connect(MOCK_DEVICE.key)
        assert controller.wait_telemetry().profile == 0
        assert mock.writes == previous_writes


def test_connect_permission_failure_leaves_clean_state(tmp_path):
    class Denied(MockTransport):
        def open(self, selector=None):
            raise TransportError("Permission denied")

    mock = Denied()
    controller = Controller(mock, backup_dir=tmp_path)
    with pytest.raises(TransportError, match="Permission denied"):
        controller.connect()
    assert not controller.connected
    assert controller.status() is None
    controller.disconnect()
    assert mock.writes == []


def test_back_up_before_program_and_verify_by_reading(tmp_path):
    with connected(tmp_path) as (controller, mock):
        new = synthetic_curve(2)
        controller.program_curve(1, new, confirmed=True)
        assert controller.read_curve(1) == new
        assert mock.active_profile == 0
        report = mutations(mock)
        assert report == [protocol.encode_program(1, new)]
        position = mock.writes.index(report[0])
        assert [p[2] for p in mock.writes[:position]] == list(range(4))
        assert mock.writes[position + 1][1:3] == bytes([4, 1])
        backup = config.load_json(controller.last_backup_path)
        active, curves = config.parse_backup(backup)
        assert active == 0
        assert curves[1] == synthetic_curve(1)
        for i, entry in enumerate(backup["profiles"]):
            raw = bytes.fromhex(entry["raw_report"])
            assert protocol.decode_report(raw).curve == synthetic_curve(i)
        assert backup["source"] == "mock"


def test_restore_snapshot_and_verify_final_active_profile(tmp_path):
    with connected(tmp_path) as (controller, mock):
        baseline = controller.backup()
        controller.select_profile(2, confirmed=True)
        assert controller.wait_telemetry().profile == 2
        controller.program_curve(1, synthetic_curve(3), confirmed=True)
        mock.writes.clear()
        controller.restore(baseline, confirmed=True)
        assert controller.read_curve(1) == synthetic_curve(1)
        assert controller.wait_telemetry().profile == 0
        assert [(p[1], p[2]) for p in mutations(mock)] == [(5, 1), (3, 0)]
        before_restore = config.parse_backup(config.load_json(controller.last_backup_path))
        assert before_restore[0] == 2
        assert before_restore[1][1] == synthetic_curve(3)


def test_mutations_require_confirmation_and_validate_before_usb(tmp_path):
    with connected(tmp_path) as (controller, mock):
        bad_curve = Curve((Point(20, 40), Point(20, 60), Point(50, 80), Point(60, 100)))
        for operation, args in [(controller.select_profile, (2,)),
                                (controller.program_curve, (1, synthetic_curve(0))),
                                (controller.restore, ({},))]:
            for confirmation in (False, None, 1):
                with pytest.raises(ValueError):
                    operation(*args, confirmed=confirmation)
        with pytest.raises(ValueError):
            controller.program_curve(0, bad_curve, confirmed=True)
        with pytest.raises(ValueError):
            controller.select_profile(4, confirmed=True)
        assert mock.writes == []


def test_no_op_commands_preserve_hardware(tmp_path):
    with connected(tmp_path) as (controller, mock):
        controller.program_curve(1, synthetic_curve(1), confirmed=True)
        controller.select_profile(0, confirmed=True)
        controller.restore(controller.backup(), confirmed=True)
        assert mutations(mock) == []


def test_snapshot_must_be_saved_before_mutation(tmp_path, monkeypatch):
    def no_space(*args):
        raise OSError("No space left on device")

    with connected(tmp_path) as (controller, mock):
        monkeypatch.setattr(config, "save_json", no_space)
        with pytest.raises(OSError, match="No space"):
            controller.select_profile(3, confirmed=True)
        assert mutations(mock) == []


@pytest.mark.parametrize("failure", ["ambiguous", "mismatch", "no-readback"])
def test_failed_program_is_never_replayed(tmp_path, failure):
    class BrokenProgram(MockTransport):
        def write(self, frame):
            if frame[1] == 5:
                if failure == "ambiguous":
                    self.fail_next_write_after_delivery = True
                elif failure == "mismatch":
                    self.writes.append(bytes(frame))
                    return
                elif failure == "no-readback":
                    self.drop_responses = True
            elif frame[1] == 4 and self.drop_responses:
                # The physical unit emitted this indication while read-back was pending.
                self.inject(bytes([2, 5]) + bytes(63))
            super().write(frame)

    mock = BrokenProgram(.02)
    with connected(tmp_path, mock) as (controller, _):
        with pytest.raises(VerificationError, match="unverified"):
            controller.program_curve(2, synthetic_curve(0), confirmed=True)
        assert mutations(mock) == [protocol.encode_program(2, synthetic_curve(0))]
        assert controller.last_backup_path.is_file()
        previous = mock.writes.copy()
        controller.disconnect()
        controller.connect()
        controller.wait_telemetry()
        assert mock.writes == previous


def test_select_requires_fresh_telemetry(tmp_path):
    class NoTelemetryAfterSelect(MockTransport):
        def write(self, frame):
            if frame[1] == 3:
                self.telemetry_enabled = False
                # A profile indication alone cannot confirm a telemetry postcondition.
                self.inject(struct.pack(">BBB62x", 2, 2, frame[2]))
            super().write(frame)

    with connected(tmp_path, NoTelemetryAfterSelect(.02)) as (controller, mock):
        with pytest.raises(VerificationError):
            controller.select_profile(3, confirmed=True)
        assert [p[1:3] for p in mutations(mock)] == [b'\x03\x03']


def test_restore_stops_on_partial_ambiguous_write(tmp_path):
    class PartialRestore(MockTransport):
        def write(self, frame):
            if frame[1:3] == bytes((5, 1)):
                self.fail_next_write_after_delivery = True
            super().write(frame)

    with connected(tmp_path, PartialRestore(.02)) as (controller, mock):
        saved = controller.backup()
        for i, entry in enumerate(saved["profiles"]):
            entry.update(config.curve_to_json(synthetic_curve((i + 1) % 4)))
        saved["active_profile"] = 4
        with pytest.raises(VerificationError) as error:
            controller.restore(saved, confirmed=True)
        assert str(controller.last_backup_path) in str(error.value)
        assert "Verified changed profiles: [1]" in str(error.value)
        assert [(p[1], p[2]) for p in mutations(mock)] == [(5, 0), (5, 1)]
        assert config.parse_backup(config.load_json(controller.last_backup_path))[1] == tuple(
            synthetic_curve(i) for i in range(4))


@pytest.mark.parametrize("field,value", [("source", "hardware"), ("serial", "different")])
def test_restore_identity_mismatch_issues_no_changes(tmp_path, field, value):
    with connected(tmp_path) as (controller, mock):
        data = controller.backup()
        if field == "source":
            data[field] = value
        else:
            data["device"][field] = value
        mock.writes.clear()
        with pytest.raises(ValueError):
            controller.restore(data, confirmed=True)
        assert mock.writes == []


@pytest.mark.parametrize("field,value", [
    ("vendor_id", 0xFFFF), ("product_id", 0xFFFF),
    ("manufacturer", "Unrelated manufacturer"), ("product", "Unrelated product"),
])
def test_restore_rejects_mismatched_known_identity(tmp_path, field, value):
    with connected(tmp_path) as (controller, mock):
        data = controller.backup()
        data["device"][field] = value
        mock.writes.clear()
        with pytest.raises(ValueError):
            controller.restore(data, confirmed=True)
        assert mock.writes == []


@pytest.mark.parametrize("argument,value", [
    ("timeout", float("nan")), ("timeout", float("inf")), ("timeout", -1),
    ("after", float("nan")), ("after", float("inf")),
])
def test_wait_telemetry_rejects_invalid_time_parameters(tmp_path, argument, value):
    with connected(tmp_path) as (controller, _):
        controller.wait_telemetry()
        with pytest.raises(ValueError):
            controller.wait_telemetry(**{argument: value})


def test_active_profile_change_during_backup_aborts_mutation(tmp_path):
    class ProfileChangesDuringRead(MockTransport):
        def write(self, packet):
            if packet[1:3] == bytes((4, 3)):
                self.active_profile = 3
                self.inject(struct.pack(">BfBBH4s", 1, 50, 3, 70, 8000, bytes(4)))
            super().write(packet)

    with connected(tmp_path, ProfileChangesDuringRead(.02)) as (controller, device):
        with pytest.raises(RuntimeError, match="Active profile changed during backup"):
            controller.program_curve(2, synthetic_curve(0), confirmed=True)
        assert mutations(device) == []
        assert controller.last_backup_path is None
