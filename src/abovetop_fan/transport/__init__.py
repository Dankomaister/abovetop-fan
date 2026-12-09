# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""USB backends. Optional dependencies load only when a backend is selected."""

from .base import DeviceInfo, Transport, TransportError
from .hidapi import HidapiTransport
from .mock import MockTransport
from .pyusb import PyUSBTransport


def make_transport(backend: str = "hidapi") -> Transport:
    classes = {"hidapi": HidapiTransport, "pyusb": PyUSBTransport, "mock": MockTransport}
    try:
        cls = classes[backend]
    except KeyError:
        raise ValueError(f"Unknown transport {backend!r}; choose hidapi, pyusb, or mock") from None
    return cls()


__all__ = ["DeviceInfo", "Transport", "TransportError", "HidapiTransport",
           "MockTransport", "PyUSBTransport", "make_transport"]
