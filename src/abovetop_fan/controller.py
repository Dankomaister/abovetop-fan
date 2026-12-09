# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""One reader per connection, serialized transactions and verified mutations."""
from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import threading
import time
import uuid

from . import config, protocol
from .models import Curve, CurveResponse, Telemetry, finite_number, profile_index, validated_factor
from .transport import MockTransport
from .transport.base import Transport, TransportError

log = logging.getLogger(__name__)


class VerificationError(RuntimeError):
    """A configuration transfer may have reached the device. Inspect before retrying."""


class Controller:
    def __init__(self, transport: Transport, speed_factor=8.0, *, timeout=15.0,
                 stale_after=2.0, backup_dir=None):
        self.transport = transport
        self.timeout = finite_number(timeout, "Response timeout")
        self.stale_after = finite_number(stale_after, "Telemetry lifetime")
        if min(self.timeout, self.stale_after) <= 0:
            raise ValueError("Timeouts must be positive")
        self._factor = validated_factor(speed_factor)
        self.backup_dir = Path(backup_dir) if backup_dir is not None else config.backup_directory()
        self.last_backup_path = None
        self._transaction = threading.RLock()
        self._cv = threading.Condition()
        self._thread = None
        self._stop = threading.Event()
        self._info = None
        self.last_error = None
        self._sample = None
        self._sample_time = 0.0
        self._sequence = 0
        self._expected = None
        self._reply = None

    @property
    def speed_factor(self):
        with self._cv:
            return self._factor

    @speed_factor.setter
    def speed_factor(self, factor):
        with self._cv:
            self._factor = validated_factor(factor)

    def devices(self):
        return self.transport.devices()

    @property
    def connected(self):
        with self._cv:
            return self._info is not None and self.last_error is None and not self._stop.is_set()

    def connect(self, selector=None):
        with self._transaction:
            if self.connected:
                raise RuntimeError("Controller is already connected")
            self.disconnect()
            info = self.transport.open(selector)
            with self._cv:
                self._info = info
                self.last_error = None
                self._stop.clear()
                self._thread = threading.Thread(target=self._read_loop, name="fan-report-reader", daemon=True)
                self._thread.start()
            return info

    def request_disconnect(self):
        """Cancel reads promptly; follow with disconnect() to release the handle."""
        with self._cv:
            self._stop.set()
            self._cv.notify_all()

    def disconnect(self):
        with self._transaction:
            self.request_disconnect()
            if self._thread is not None:
                self._thread.join()
                self._thread = None
            try:
                if self._info is not None:
                    self.transport.close()
            finally:
                with self._cv:
                    self._info = self._sample = self._expected = self._reply = None
                    self._cv.notify_all()

    def _read_loop(self):
        try:
            while not self._stop.is_set():
                raw = self.transport.read(self.transport.reader_timeout_ms)
                if not raw:
                    continue
                try:
                    msg = protocol.decode_report(raw, self.speed_factor)
                except protocol.ProtocolError as exc:
                    log.warning("Discarded report: %s", exc)
                    continue
                with self._cv:
                    if isinstance(msg, Telemetry):
                        self._sample = msg
                        self._sample_time = time.monotonic()
                        self._sequence += 1
                    elif isinstance(msg, CurveResponse) and msg.profile == self._expected:
                        self._reply = (msg, bytes(raw))
                    self._cv.notify_all()
        except Exception as exc:
            with self._cv:
                self.last_error = str(exc)
                self._sample = None
                self._cv.notify_all()
            log.info("Reader stopped: %s", exc)

    def _check_connected(self):
        if not self.connected:
            raise TransportError(self.last_error or "Controller disconnected")

    def status(self):
        """Latest fresh sample, or None when stale, awaiting telemetry or disconnected."""
        with self._cv:
            if self.connected and time.monotonic() - self._sample_time <= self.stale_after:
                return self._sample
            return None

    @property
    def telemetry_timestamp(self):
        """Local monotonic time of the last telemetry sample in this connection."""
        with self._cv:
            return self._sample_time if self._sample is not None else None

    def _wait(self, predicate, timeout, description):
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                self._check_connected()
                result = predicate()
                if result is not None:
                    return result
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for {description}")
                self._cv.wait(remaining)

    def wait_telemetry(self, timeout=None, *, after=None):
        """Wait for a fresh sample, optionally newer than a monotonic timestamp."""
        if timeout is not None:
            timeout = finite_number(timeout, "Telemetry timeout")
            if timeout < 0:
                raise ValueError("Telemetry timeout cannot be negative")
        if after is not None:
            after = finite_number(after, "Telemetry timestamp")

        def sample():
            if after is None or self._sample_time > after:
                return self.status()
        return self._wait(sample, self.timeout if timeout is None else timeout, "fresh controller telemetry")

    def _read_response(self, index):
        packet = protocol.encode_request(index)
        with self._transaction:
            self._check_connected()
            with self._cv:
                self._expected, self._reply = index, None
            try:
                self.transport.write(packet)
                return self._wait(lambda: self._reply, self.timeout, f"curve for profile {index + 1}")
            finally:
                with self._cv:
                    self._expected = self._reply = None

    def read_curve(self, profile: int) -> Curve:
        return self._read_response(profile)[0].curve

    def read_all_curves(self):
        with self._transaction:
            return tuple(self.read_curve(i) for i in range(4))

    def backup(self) -> dict:
        with self._transaction:
            before = self.wait_telemetry().profile
            profiles = []
            for index in range(4):
                reply, raw = self._read_response(index)
                profiles.append({"profile": index + 1, **config.curve_to_json(reply.curve),
                                 "raw_report": raw.hex(" ")})
            active = self.wait_telemetry().profile
            if before != active:
                raise RuntimeError("Active profile changed during backup. Read the configuration again.")
            return {"format": config.FORMAT, "source": self._source, "device": asdict(self._info),
                    "captured_at": datetime.now(timezone.utc).isoformat(),
                    "active_profile": active + 1, "profiles": profiles}

    @property
    def _source(self):
        return "mock" if isinstance(self.transport, MockTransport) else "hardware"

    @staticmethod
    def _confirm(confirmed):
        if confirmed is not True:
            raise ValueError("Explicit confirmation required to modify controller settings")

    def _preserve(self):
        snapshot = self.backup()
        # Require a usable rollback file before the first changing transfer.
        config.parse_backup(snapshot)
        self.backup_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.backup_dir / f"{self._source}-{timestamp}-{uuid.uuid4().hex[:12]}.json"
        config.save_json(path, snapshot)
        self.last_backup_path = path
        return snapshot

    def _select_verified(self, index):
        packet = protocol.encode_select(index)
        try:
            self.transport.write(packet)
            with self._cv:
                generation = self._sequence

            def selected():
                t = self.status()
                if self._sequence > generation and t is not None and t.profile == index:
                    return t
            self._wait(selected, self.timeout, f"telemetry confirming profile {index + 1}")
        except (OSError, RuntimeError) as exc:
            raise VerificationError(f"Profile selection is unverified. Read status before retrying. {exc}") from exc

    def select_profile(self, profile: int, *, confirmed=False):
        self._confirm(confirmed)
        profile_index(profile)
        with self._transaction:
            snapshot = self._preserve()
            if snapshot["active_profile"] != profile + 1:
                self._select_verified(profile)

    def _program_verified(self, index, packet):
        try:
            self.transport.write(packet)
            actual = self.read_curve(index)
            if protocol.encode_program(index, actual) != packet:
                raise ValueError("Curve read-back differs from submitted float32 values")
            return actual
        except (OSError, RuntimeError, ValueError) as exc:
            raise VerificationError(f"Profile {index + 1} programming is unverified. "
                                    f"Read settings before retrying. {exc}") from exc

    def program_curve(self, profile: int, curve: Curve, *, confirmed=False) -> Curve:
        self._confirm(confirmed)
        packet = protocol.encode_program(profile, curve)
        with self._transaction:
            snapshot = self._preserve()
            entry = snapshot["profiles"][profile]
            stored = config.curve_from_json(entry)
            if protocol.encode_program(profile, stored) == packet:
                return stored
            return self._program_verified(profile, packet)

    def validate_restore(self, data):
        active, curves = config.parse_backup(data)
        with self._cv:
            self._check_connected()
            info = self._info
        if data["source"] != self._source:
            raise ValueError("Backup source and target controller type differ")
        identity = data["device"]
        for field in ("vendor_id", "product_id", "manufacturer", "product"):
            expected = identity.get(field)
            actual = getattr(info, field)
            if expected is not None and actual and expected != actual:
                raise ValueError(f"Backup {field} differs from connected controller")
        serial = identity.get("serial")
        if serial and info.serial and info.serial != serial:
            raise ValueError("Backup serial differs from connected controller")
        return active, curves

    def restore(self, data, *, confirmed=False):
        self._confirm(confirmed)
        with self._transaction:
            active, curves = self.validate_restore(data)
            packets = [protocol.encode_program(i, curve) for i, curve in enumerate(curves)]
            snapshot = self._preserve()
            changed = []
            try:
                for index, (entry, packet) in enumerate(zip(snapshot["profiles"], packets)):
                    if protocol.encode_program(index, config.curve_from_json(entry)) != packet:
                        self._program_verified(index, packet)
                        changed.append(index + 1)
                # A program command's effect on the active profile is unknown.
                sample = self.wait_telemetry(after=time.monotonic() if changed else None)
                if sample.profile != active:
                    self._select_verified(active)
            except (OSError, RuntimeError) as exc:
                raise VerificationError(f"Restore stopped. Verified changed profiles: {changed}. "
                                        f"Pre-restore backup: {self.last_backup_path}. {exc}") from exc
