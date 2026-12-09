# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Simulated firmware for offline use. All curves and readings here are synthetic."""

from __future__ import annotations

import math
import struct
import threading
import time
from collections import deque

from .base import DeviceInfo, Transport, TransportError, check_output, choose, trace, validate_timeout

MOCK_DEVICE = DeviceInfo("mock:0", "Simulator", "FanController (synthetic)", "MOCK-1")

# Independently chosen sample curves. The simulator uses piecewise linear interpolation
# with endpoint clamping; this is a property of the simulation.
SYNTHETIC_PROFILES = (
    ((25, 30), (45, 50), (65, 75), (80, 100)),
    ((25, 35), (45, 55), (65, 80), (80, 100)),
    ((25, 40), (45, 60), (65, 85), (80, 100)),
    ((25, 45), (45, 65), (65, 90), (80, 100)),
)


class MockTransport(Transport):
    def __init__(self, telemetry_interval: float = 0.5) -> None:
        if not math.isfinite(telemetry_interval) or telemetry_interval <= 0:
            raise ValueError("telemetry_interval must be finite and positive")
        self.telemetry_interval = telemetry_interval
        self.telemetry_enabled = True
        self.drop_responses = False
        self.fail_next_write_after_delivery = False
        self.writes: list[bytes] = []
        self.curves = list(SYNTHETIC_PROFILES)
        self.active_profile = 0
        self._cv = threading.Condition()
        self._queue: deque[bytes] = deque()
        self._present = True
        self._opened = False
        self._start = time.monotonic()
        self._next_sample = self._start

    def devices(self) -> list[DeviceInfo]:
        with self._cv:
            return [MOCK_DEVICE] if self._present else []

    def open(self, selector: str | None = None) -> DeviceInfo:
        with self._cv:
            if self._opened:
                raise TransportError("Mock controller already connected.")
            info = choose(self.devices(), selector)
            self._opened = True
            self._next_sample = time.monotonic()
            return info

    def close(self) -> None:
        with self._cv:
            self._opened = False
            self._queue.clear()
            self._cv.notify_all()

    def unplug(self) -> None:
        with self._cv:
            self._present = False
            self.close()

    def plug(self) -> None:
        """Make the mock discoverable again. The caller must open a new connection."""
        with self._cv:
            self._present = True
            self._cv.notify_all()

    def inject(self, packet: bytes) -> None:
        """Queue a particular response, including a deliberately malformed one."""
        with self._cv:
            self._queue.append(bytes(packet))
            self._cv.notify_all()

    def _require_open(self) -> None:
        if not self._opened or not self._present:
            raise TransportError("Mock controller disconnected.")

    def _telemetry(self, now: float) -> bytes:
        temp = 48 + 14 * math.sin((now - self._start) / 18)
        curve = self.curves[self.active_profile]
        pwm = curve[-1][1]
        if temp <= curve[0][0]:
            pwm = curve[0][1]
        else:
            for (t1, p1), (t2, p2) in zip(curve, curve[1:]):
                if t1 < temp <= t2:
                    pwm = p1 + (p2 - p1) * (temp - t1) / (t2 - t1)
                    break
        duty = round(pwm)
        raw_speed = duty * 240
        return struct.pack(">BfBBH4s", 1, temp, self.active_profile, duty, raw_speed, bytes(4))

    def read(self, timeout_ms: int) -> bytes:
        validate_timeout(timeout_ms)
        deadline = time.monotonic() + timeout_ms / 1000
        with self._cv:
            while True:
                self._require_open()
                now = time.monotonic()
                # Telemetry and replies can arrive in either order.
                if self.telemetry_enabled and now >= self._next_sample:
                    self._next_sample = now + self.telemetry_interval
                    packet = self._telemetry(now)
                    break
                if self._queue:
                    packet = self._queue.popleft()
                    break
                remaining = deadline - now
                if remaining <= 0:
                    return b""
                if self.telemetry_enabled:
                    remaining = min(remaining, self._next_sample - now)
                self._cv.wait(remaining)
        trace("MOCK IN", packet)
        return packet

    def write(self, packet: bytes) -> None:
        check_output(packet)
        command, profile = packet[1:3]
        with self._cv:
            self._require_open()
            self.writes.append(bytes(packet))
            trace("MOCK OUT", packet)
            if command == 3:
                self.active_profile = profile
            elif command == 4:
                if not self.drop_responses:
                    values = [value for point in self.curves[profile] for value in point]
                    self._queue.append(struct.pack(">BBB8f30x", 2, 4, profile, *values))
            else:
                values = struct.unpack_from(">8f", packet, 3)
                self.curves[profile] = tuple(zip(values[::2], values[1::2]))
                if not self.drop_responses:
                    self._queue.append(bytes([2, 5]) + bytes(63))
            self._cv.notify_all()
            if self.fail_next_write_after_delivery:
                self.fail_next_write_after_delivery = False
                raise TransportError("Simulated transfer error after delivery; result ambiguous.")
