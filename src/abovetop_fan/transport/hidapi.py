# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Linux hidraw I/O through the hidapi distribution."""

from __future__ import annotations

import os
from pathlib import Path

from .base import (
    INTERFACE, PID, REPORT_SIZE, VID, DeviceInfo, DeviceLock, Transport, TransportError,
    access_error, check_output, choose, hid_usb_address, matches_identity, trace, validate_timeout,
)


class HidapiTransport(Transport):
    def __init__(self) -> None:
        try:
            try:
                # Dual-backend Linux wheels name their hidraw extension explicitly.
                import hidraw as hid
            except ModuleNotFoundError as exc:
                if exc.name != "hidraw":
                    raise
                # Distribution builds with only the hidraw backend expose it as hid.
                import hid
        except ImportError as exc:
            raise TransportError("Install python-hidapi (Python distribution hidapi) for the hidraw backend.") from exc
        if not all(callable(getattr(hid, name, None)) for name in ("device", "enumerate")):
            raise TransportError("The installed HID binding lacks device() or enumerate(). Install hidapi.")
        self._hid = hid
        self._device = None
        self._lock = DeviceLock()

    def devices(self) -> list[DeviceInfo]:
        devices = []
        try:
            entries = self._hid.enumerate(VID, PID)
        except OSError as exc:
            raise access_error("HID enumeration", exc) from exc
        for item in entries:
            if (item["vendor_id"], item["product_id"], item["interface_number"]) != (VID, PID, INTERFACE):
                continue
            manufacturer = item.get("manufacturer_string") or ""
            product = item.get("product_string") or ""
            if matches_identity(manufacturer, product):
                key = os.fsdecode(item["path"])
                if not Path(key).name.startswith("hidraw"):
                    raise TransportError("HIDAPI must use its Linux hidraw backend. Check the hidapi build.")
                devices.append(DeviceInfo(key, manufacturer, product, item.get("serial_number") or ""))
        return devices

    def open(self, selector: str | None = None) -> DeviceInfo:
        if self._device is not None:
            raise TransportError("Device is already open.")
        info = choose(self.devices(), selector)
        address = hid_usb_address(info.key)
        self._lock.acquire(*address)
        try:
            self._device = self._hid.device()
            self._device.open_path(os.fsencode(info.key))
            # hidraw node names may be reused between enumeration and open.
            if hid_usb_address(info.key) != address or info not in self.devices():
                raise TransportError("Controller identity changed while opening. Discover devices again.")
        except OSError as exc:
            self.close()
            inaccessible = os.path.exists(info.key) and not os.access(info.key, os.R_OK | os.W_OK)
            raise access_error(f"Opening {info.key}", exc, inaccessible=inaccessible) from exc
        except BaseException:
            self.close()
            raise
        return info

    def read(self, timeout_ms: int) -> bytes:
        validate_timeout(timeout_ms)
        if self._device is None:
            raise TransportError("HID device is closed.")
        try:
            packet = bytes(self._device.read(REPORT_SIZE, timeout_ms))
        except OSError as exc:
            raise access_error("HID read (controller may have disconnected)", exc) from exc
        trace("IN", packet)
        return packet

    def write(self, packet: bytes) -> None:
        check_output(packet)
        if self._device is None:
            raise TransportError("HID device is closed.")
        trace("OUT", packet)
        try:
            count = self._device.write(packet)
        except OSError as exc:
            raise access_error("HID write, delivery unknown", exc) from exc
        if count != len(packet):
            raise TransportError(f"Short HID write ({count}/{len(packet)} bytes); delivery unknown.")

    def close(self) -> None:
        try:
            if self._device is not None:
                self._device.close()
        finally:
            self._device = None
            self._lock.release()
