# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Transport tests only talk to in-process fakes. Packet literals here are synthetic."""

import errno
import struct
import sys
import types
from unittest.mock import Mock

import pytest

from abovetop_fan.transport import HidapiTransport, MockTransport, PyUSBTransport, TransportError, make_transport
from abovetop_fan.transport import base, hidapi

PACKET = struct.pack(">BBB62x", 2, 4, 1)


@pytest.fixture(autouse=True)
def isolated_lockdir(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "_lock_directory", lambda: tmp_path / "locks")


def hid_info(path=b"/dev/hidraw77", **changes):
    return dict(dict(path=path, vendor_id=base.VID, product_id=base.PID, interface_number=0,
                     manufacturer_string=base.MANUFACTURER, product_string=base.PRODUCT,
                     serial_number="duplicate"), **changes)


@pytest.fixture
def fake_hid(monkeypatch):
    nodes = [hid_info()]
    handle = Mock()
    handle.write.side_effect = len
    lib = types.SimpleNamespace(device=lambda: handle, enumerate=lambda _vid, _pid: nodes)
    monkeypatch.setitem(sys.modules, "hid", lib)
    monkeypatch.setitem(sys.modules, "hidraw", lib)
    monkeypatch.setattr(hidapi, "hid_usb_address", lambda _key: (42, 77))
    return nodes, handle, HidapiTransport()


@pytest.mark.parametrize("dual_backend", [True, False])
def test_linux_hidraw_binding_selection(monkeypatch, dual_backend):
    kernel_backend = types.SimpleNamespace(device=Mock(), enumerate=Mock(return_value=[]))
    libusb_backend = types.SimpleNamespace(device=Mock(), enumerate=Mock(side_effect=AssertionError))
    monkeypatch.setitem(sys.modules, "hidraw", kernel_backend if dual_backend else None)
    monkeypatch.setitem(sys.modules, "hid", libusb_backend if dual_backend else kernel_backend)
    assert HidapiTransport().devices() == []
    kernel_backend.enumerate.assert_called_once_with(base.VID, base.PID)


def test_hid_interface_identity_and_selection(fake_hid):
    nodes, handle, transport = fake_hid
    nodes.extend([hid_info(interface_number=1), hid_info(manufacturer_string="Unrelated"),
                  hid_info(product_string="Unrelated"), hid_info(vendor_id=1234),
                  hid_info(product_id=5678), hid_info(b"/dev/hidraw88")])
    assert [info.key for info in transport.devices()] == ["/dev/hidraw77", "/dev/hidraw88"]
    for ambiguous in (None, "duplicate"):
        with pytest.raises(TransportError, match="Multiple"):
            transport.open(ambiguous)
    with pytest.raises(TransportError, match="No matching"):
        transport.open("missing")
    assert transport.open("/dev/hidraw88").serial == "duplicate"
    handle.open_path.assert_called_once_with(b"/dev/hidraw88")
    handle.write.assert_not_called()
    transport.close()


def test_hid_read_preserves_lengths_and_no_write_padding(fake_hid):
    nodes, dev, transport = fake_hid
    nodes[0].update(manufacturer_string=None, product_string=None)
    transport.open()
    reports = [[], [1, 0], list(range(65))]
    dev.read.side_effect = list(reports)
    for expected in reports:
        assert transport.read(123) == bytes(expected)
    dev.read.assert_called_with(65, 123)
    transport.write(PACKET)
    dev.write.assert_called_once_with(PACKET)
    transport.close()
    with pytest.raises(TransportError, match="closed"):
        transport.read(10)
    transport.open()
    transport.close()
    assert dev.write.call_count == 1


def test_hid_fails_closed_after_permission_error_and_handles_short_write(fake_hid):
    _, dev, transport = fake_hid
    dev.open_path.side_effect = PermissionError(errno.EACCES, "access")
    with pytest.raises(TransportError, match="permission denied"):
        transport.open()
    dev.close.assert_called_once()
    dev.open_path.side_effect = None
    transport.open()
    dev.write.side_effect = lambda _: 64
    with pytest.raises(TransportError, match="unknown"):
        transport.write(PACKET)
    dev.write.assert_called_once()
    transport.close()


def test_hid_non_hidraw_build_rejected(fake_hid):
    nodes, _, transport = fake_hid
    nodes[0]["path"] = b"1-2:1.0"
    with pytest.raises(TransportError, match="hidraw backend"):
        transport.devices()


class FakeInterface(list):
    bInterfaceNumber = 0
    bAlternateSetting = 0
    bInterfaceClass = 3


class FakeConfig(list):
    bConfigurationValue = 1


@pytest.fixture
def fake_usb(monkeypatch):
    core = pytest.importorskip("usb.core")
    import usb.util as util

    dev = Mock(bus=42, address=77, iManufacturer=1, iProduct=2, iSerialNumber=3)
    input_ep = Mock(bmAttributes=3, bEndpointAddress=0x83)
    output_ep = Mock(bmAttributes=3, bEndpointAddress=0x04)
    output_ep.write.side_effect = lambda data, timeout: len(data)
    interface = FakeInterface([output_ep, Mock(bmAttributes=2, bEndpointAddress=0x05), input_ep])
    dev.get_active_configuration.return_value = FakeConfig([interface])
    dev.is_kernel_driver_active.return_value = True
    events = []
    dev.detach_kernel_driver.side_effect = lambda idx: events.append(("detach", idx))
    dev.attach_kernel_driver.side_effect = lambda idx: events.append(("attach", idx))
    monkeypatch.setattr(core, "find", lambda **kw: [dev] if kw.get("find_all") else dev)
    monkeypatch.setattr(util, "get_string",
                        lambda _, i: {1: base.MANUFACTURER, 2: base.PRODUCT, 3: "fake"}[i])
    monkeypatch.setattr(util, "claim_interface", lambda _, idx: events.append(("claim", idx)))
    monkeypatch.setattr(util, "release_interface", lambda _, idx: events.append(("release", idx)))
    monkeypatch.setattr(util, "dispose_resources", lambda _: events.append(("dispose",)))
    return PyUSBTransport(), dev, interface, input_ep, output_ep, events


def test_pyusb_dynamic_endpoints_and_lifecycle(fake_usb):
    transport, dev, _, input_ep, output_ep, events = fake_usb
    assert transport.open("fake").key == "42:77"
    assert events == [("dispose",), ("detach", 0), ("claim", 0)]
    input_ep.read.return_value = [1, 2]
    assert transport.read(121) == bytes([1, 2])
    input_ep.read.assert_called_once_with(65, timeout=121)
    transport.write(PACKET)
    output_ep.write.assert_called_once_with(PACKET, timeout=100)
    transport.close()
    transport.close()
    assert events[-3:] == [("release", 0), ("attach", 0), ("dispose",)]
    dev.set_configuration.assert_not_called()
    dev.reset.assert_not_called()


def test_pyusb_no_reattach_unless_detached(fake_usb):
    transport, dev, _, _, _, events = fake_usb
    dev.is_kernel_driver_active.return_value = False
    transport.open()
    transport.close()
    assert events == [("dispose",), ("claim", 0), ("release", 0), ("dispose",)]


@pytest.mark.parametrize("bad", ["class", "alt", "in", "out", "ambiguous"])
def test_pyusb_refuses_unsupported_interface_before_detach(fake_usb, bad):
    transport, _, interface, input_ep, output_ep, events = fake_usb
    if bad == "class":
        interface.bInterfaceClass = 0xFF
    elif bad == "alt":
        interface.bAlternateSetting = 1
    elif bad == "in":
        input_ep.bmAttributes = 2
    elif bad == "out":
        output_ep.bEndpointAddress = 0x85
    else:
        interface.append(input_ep)
    with pytest.raises(TransportError):
        transport.open()
    assert events == [("dispose",), ("dispose",)]


def test_pyusb_failed_claim_reattaches_and_unlocks(fake_usb, monkeypatch):
    from usb.core import USBError
    import usb.util

    transport, _, _, _, _, events = fake_usb
    with monkeypatch.context() as patch:
        patch.setattr(usb.util, "claim_interface", Mock(side_effect=USBError("busy", errno=errno.EBUSY)))
        with pytest.raises(TransportError, match="busy"):
            transport.open()
    assert events == [("dispose",), ("detach", 0), ("attach", 0), ("dispose",)]
    transport.open()
    transport.close()


def test_pyusb_timeout_disconnection_short_and_ambiguous_writes(fake_usb):
    from usb.core import USBError, USBTimeoutError

    transport, _, _, input_ep, output_ep, _ = fake_usb
    transport.open()
    input_ep.read.side_effect = USBTimeoutError("timeout", errno=errno.ETIMEDOUT)
    assert transport.read(2) == b""
    input_ep.read.side_effect = USBError("unplugged", errno=errno.ENODEV)
    with pytest.raises(TransportError, match="disconnected"):
        transport.read(2)
    output_ep.write.side_effect = lambda *args, **kw: 64
    with pytest.raises(TransportError, match="Short"):
        transport.write(PACKET)
    output_ep.write.side_effect = USBTimeoutError("timeout")
    with pytest.raises(TransportError, match="delivery unknown"):
        transport.write(PACKET)
    assert output_ep.write.call_count == 2
    transport.close()


def test_hid_and_pyusb_contend_for_same_controller(fake_usb, fake_hid):
    usb, dev, *_ = fake_usb
    _, hiddev, hid = fake_hid
    hid.open()
    with pytest.raises(TransportError, match="busy"):
        usb.open()
    dev.detach_kernel_driver.assert_not_called()
    hid.close()
    usb.open()
    with pytest.raises(TransportError, match="busy"):
        hid.open()
    assert hiddev.open_path.call_count == 1
    usb.close()


@pytest.mark.parametrize("packet", [bytes(64), bytes(66), bytes(65)])
def test_bad_output_rejected_before_io(fake_hid, packet):
    _, dev, transport = fake_hid
    transport.open()
    with pytest.raises(ValueError):
        transport.write(packet)
    dev.write.assert_not_called()
    transport.close()


@pytest.mark.parametrize("timeout", [0, -1, 60001, float("nan"), True])
def test_timeouts_are_bounded(timeout):
    with pytest.raises(ValueError):
        MockTransport().read(timeout)


def test_mock_disconnect_and_fault_injection():
    transport = make_transport("mock")
    transport.open()
    assert len(transport.read(100)) == 13
    transport.telemetry_enabled = False
    transport.drop_responses = True
    transport.write(PACKET)
    assert transport.read(1) == b""
    transport.inject(b"invalid")
    assert transport.read(10) == b"invalid"
    transport.unplug()
    with pytest.raises(TransportError):
        transport.read(10)
    assert transport.devices() == []
    transport.plug()
    with pytest.raises(TransportError):
        transport.read(10)
    transport.open()
    assert transport.writes == [PACKET]
    transport.close()


def test_mock_program_and_selection_can_round_trip():
    transport = MockTransport()
    transport.telemetry_enabled = False
    transport.open()
    points = (30, 30, 40, 50, 40, 50, 70, 100)
    transport.write(struct.pack(">BBB8f30x", 2, 5, 1, *points))
    assert transport.active_profile == 0
    assert transport.read(20) == bytes([2, 5]) + bytes(63)
    transport.write(PACKET)
    response = transport.read(20)
    assert response == struct.pack(">BBB8f30x", 2, 4, 1, *points)
    transport.fail_next_write_after_delivery = True
    with pytest.raises(TransportError, match="ambiguous"):
        transport.write(struct.pack(">BBB62x", 2, 3, 1))
    transport.telemetry_enabled = True
    report = transport.read(20)
    assert len(report) == 13 and report[5] == 1
    transport.close()


@pytest.mark.parametrize("packet", [
    bytes([2, 0x7f, 0]) + bytes(62),
    bytes([2, 4, 4]) + bytes(62),
    bytes([2, 3, 0, 0xff]) + bytes(61),
    struct.pack(">BBB8f30x", 2, 5, 1, 25, 30, 40, 50, 60, 75, 75, float("nan")),
])
def test_transport_rejects_unknown_or_malformed_commands_before_io(fake_hid, packet):
    _, dev, transport = fake_hid
    transport.open()
    with pytest.raises(ValueError):
        transport.write(packet)
    dev.write.assert_not_called()
    transport.close()
