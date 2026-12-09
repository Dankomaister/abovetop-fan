# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional explicit libusb backend for comparison with the vendor application."""

from __future__ import annotations

import errno

from .base import (
    INTERFACE, PID, REPORT_SIZE, VID, DeviceInfo, DeviceLock, Transport, TransportError,
    access_error, check_output, choose, logger, matches_identity, trace, validate_timeout,
)


class PyUSBTransport(Transport):
    # Allow a complete multi-packet transfer between telemetry samples.
    reader_timeout_ms = 1200

    def __init__(self) -> None:
        try:
            import usb.core
            import usb.util
        except ImportError as exc:
            raise TransportError("Install python-pyusb (Python distribution pyusb) for this backend.") from exc
        self._core = usb.core
        self._util = usb.util
        self._dev = None
        self._input = None
        self._output = None
        self._claimed = False
        self._detached = False
        self._lock = DeviceLock()

    def _info(self, dev) -> DeviceInfo:
        def string(index: int) -> str:
            try:
                return self._util.get_string(dev, index) or ""
            except (ValueError, self._core.USBError):
                return ""

        return DeviceInfo(f"{dev.bus}:{dev.address}", string(dev.iManufacturer),
                          string(dev.iProduct), string(dev.iSerialNumber))

    def devices(self) -> list[DeviceInfo]:
        devices = []
        try:
            for dev in self._core.find(find_all=True, idVendor=VID, idProduct=PID):
                try:
                    info = self._info(dev)
                    if matches_identity(info.manufacturer, info.product):
                        devices.append(info)
                finally:
                    self._util.dispose_resources(dev)
        except (self._core.USBError, self._core.NoBackendError) as exc:
            raise access_error("USB enumeration", exc) from exc
        return devices

    def _endpoints(self, dev):
        cfg = dev.get_active_configuration()
        interfaces = [interface for interface in cfg if interface.bInterfaceNumber == INTERFACE]
        if (cfg.bConfigurationValue != 1 or len(interfaces) != 1
                or interfaces[0].bAlternateSetting != 0 or interfaces[0].bInterfaceClass != 3):
            raise TransportError("Expected configuration 1, HID interface 0, and a single alternate setting 0.")
        util = self._util
        interrupt = [ep for ep in interfaces[0] if util.endpoint_type(ep.bmAttributes) == util.ENDPOINT_TYPE_INTR]
        inputs = [ep for ep in interrupt if util.endpoint_direction(ep.bEndpointAddress) == util.ENDPOINT_IN]
        outputs = [ep for ep in interrupt if util.endpoint_direction(ep.bEndpointAddress) == util.ENDPOINT_OUT]
        if len(inputs) != 1 or len(outputs) != 1:
            raise TransportError("Expected one interrupt IN and one interrupt OUT endpoint on the controller.")
        return inputs[0], outputs[0]

    def open(self, selector: str | None = None) -> DeviceInfo:
        if self._dev is not None:
            raise TransportError("Device is already open.")
        info = choose(self.devices(), selector)
        bus, address = map(int, info.key.split(":"))
        self._lock.acquire(bus, address)
        try:
            dev = self._core.find(idVendor=VID, idProduct=PID, bus=bus, address=address)
            if dev is None:
                raise TransportError("Selected USB device disconnected before open.")
            self._dev = dev
            if self._info(dev) != info:
                raise TransportError("Selected USB device changed identity before open.")
            self._input, self._output = self._endpoints(dev)
            if dev.is_kernel_driver_active(INTERFACE):
                dev.detach_kernel_driver(INTERFACE)
                self._detached = True
            self._util.claim_interface(dev, INTERFACE)
            self._claimed = True
        except BaseException as exc:
            try:
                self.close()
            except TransportError as cleanup:
                exc.add_note(str(cleanup))
            if isinstance(exc, self._core.USBError):
                raise access_error(f"Opening USB device {info.key}", exc) from exc
            raise
        return info

    def read(self, timeout_ms: int) -> bytes:
        validate_timeout(timeout_ms)
        if self._input is None:
            raise TransportError("USB device is closed.")
        try:
            packet = bytes(self._input.read(REPORT_SIZE, timeout=timeout_ms))
        except self._core.USBTimeoutError:
            return b""
        except self._core.USBError as exc:
            raise access_error("Interrupt IN", exc) from exc
        trace("IN", packet)
        return packet

    def write(self, packet: bytes) -> None:
        check_output(packet)
        if self._output is None:
            raise TransportError("USB device is closed.")
        trace("OUT", packet)
        try:
            count = self._output.write(packet, timeout=100)
        except self._core.USBError as exc:
            raise access_error("Interrupt OUT, delivery unknown", exc) from exc
        if count != len(packet):
            raise TransportError(f"Short interrupt OUT ({count}/{len(packet)} bytes); delivery unknown.")

    def close(self) -> None:
        dev = self._dev
        failures = []

        def cleanup(description, operation, *args):
            try:
                operation(*args)
            except Exception as exc:
                if getattr(exc, "errno", None) == errno.ENODEV:
                    logger.debug("%s: device already disconnected", description)
                else:
                    failures.append(f"{description}: {exc}")

        try:
            if dev is not None:
                if self._claimed:
                    cleanup("releasing USB interface", self._util.release_interface, dev, INTERFACE)
                if self._detached:
                    cleanup("reattaching HID driver", dev.attach_kernel_driver, INTERFACE)
                cleanup("disposing USB resources", self._util.dispose_resources, dev)
        finally:
            self._claimed = self._detached = False
            self._dev = self._input = self._output = None
            self._lock.release()
        if failures:
            raise TransportError(". ".join(failures))
