# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Common transport contract and Linux device selection."""

from __future__ import annotations

import errno
import fcntl
import logging
import os
import stat
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from .. import protocol
from ..models import Curve, Point

VID = 0x28E9
PID = 0x028A
INTERFACE = 0
MANUFACTURER = "FengPiaoSan"
PRODUCT = "FanController"
REPORT_SIZE = protocol.REPORT_SIZE
logger = logging.getLogger("abovetop_fan.usb")


class TransportError(RuntimeError):
    """Discovery, device access, or USB transfer failed."""


@dataclass(frozen=True)
class DeviceInfo:
    key: str
    manufacturer: str = ""
    product: str = ""
    serial: str = ""
    vendor_id: int = VID
    product_id: int = PID
    interface: int = INTERFACE


class Transport(ABC):
    """One reader per open handle. Stop I/O before closing the handle."""

    reader_timeout_ms = 100

    @abstractmethod
    def devices(self) -> list[DeviceInfo]: ...

    @abstractmethod
    def open(self, selector: str | None = None) -> DeviceInfo: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def read(self, timeout_ms: int) -> bytes:
        """Return one complete USB transfer with its original length, or b'' on timeout."""

    @abstractmethod
    def write(self, packet: bytes) -> None:
        """Submit one numbered output report. A transfer error can be ambiguous."""


def matches_identity(manufacturer: str, product: str) -> bool:
    return (not manufacturer or manufacturer == MANUFACTURER) and (not product or product == PRODUCT)


def choose(devices: list[DeviceInfo], selector: str | None) -> DeviceInfo:
    if selector is not None:
        devices = [d for d in devices if selector == d.key or (d.serial and selector == d.serial)]
    if not devices:
        raise TransportError("No matching Abovetop fan controller found. Check the connection and device selector.")
    if len(devices) != 1:
        choices = ", ".join(d.key for d in devices)
        raise TransportError(f"Multiple controllers match. Select a device by its key: {choices}")
    return devices[0]


def validate_timeout(timeout_ms: int) -> None:
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError("USB read timeout must be 1 through 60000 milliseconds")


def check_output(packet: bytes) -> None:
    if len(packet) != REPORT_SIZE or packet[0] != 2:
        raise ValueError("Expected a complete 65-byte output report with report ID 2")
    command, index = packet[1:3]
    if command == protocol.Command.CURVE:
        expected = protocol.encode_request(index)
    elif command == protocol.Command.SELECT:
        expected = protocol.encode_select(index)
    elif command == protocol.Command.PROGRAM:
        values = protocol.CURVE.unpack_from(packet)[3:]
        curve = Curve(tuple(Point(t, p) for t, p in zip(values[::2], values[1::2])))
        expected = protocol.encode_program(index, curve)
    else:
        raise ValueError(f"Unknown output command 0x{command:02x}")
    if packet != expected:
        raise ValueError("Noncanonical controller output report")


def trace(direction: str, report: bytes) -> None:
    if report and logger.isEnabledFor(logging.DEBUG):
        logger.debug("%s %d bytes %s", direction, len(report), report.hex(" "))


def access_error(operation: str, exc: Exception, *, inaccessible: bool = False) -> TransportError:
    code = getattr(exc, "errno", None)
    if inaccessible or code in (errno.EACCES, errno.EPERM):
        return TransportError(f"{operation}: permission denied. Check the controller's udev rule and active-session ACL.")
    if code in (errno.ENODEV, errno.ENXIO):
        return TransportError(f"{operation}: device disconnected ({exc})")
    return TransportError(f"{operation}: {exc}")


def hid_usb_address(key: str) -> tuple[int, int]:
    """Resolve the same bus/address tuple libusb exposes for this hidraw node."""
    node = Path("/sys/class/hidraw") / Path(key).name / "device"
    try:
        for parent in node.resolve(strict=True).parents:
            if (parent / "busnum").is_file() and (parent / "devnum").is_file():
                return int((parent / "busnum").read_text()), int((parent / "devnum").read_text())
    except (OSError, ValueError) as exc:
        raise TransportError(f"Cannot identify USB device for {key}: {exc}") from exc
    raise TransportError(f"Cannot identify USB device for {key}; check hidraw and sysfs access.")


def _lock_directory() -> Path:
    uid = os.getuid()
    # Desktop, SSH and shells may have different XDG_RUNTIME_DIR values.
    run_dir = Path("/run/user") / str(uid)
    return (run_dir if run_dir.is_dir() else Path("/tmp")) / f"abovetop-fan-{uid}"


class DeviceLock:
    """A cooperating-user lock shared by both backends. Kernel releases it on exit."""

    def __init__(self) -> None:
        self._fd: int | None = None

    def acquire(self, bus: int, address: int) -> None:
        if self._fd is not None:
            raise TransportError("Device is already open.")
        uid = os.getuid()
        directory = _lock_directory()
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
            st = directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or st.st_mode & 0o077:
                raise TransportError(f"Expected a private user-owned lock directory at {directory}")
            path = directory / f"usb-{bus}-{address}.lock"
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                os.close(fd)
                raise TransportError("Controller is busy in another abovetop-fan connection.") from exc
            except BaseException:
                os.close(fd)
                raise
            self._fd = fd
        except OSError as exc:
            raise access_error("Cannot lock controller", exc) from exc

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
