# Troubleshooting

## The application cannot find or open the controller

Run `lsusb -d 28e9:028a` (from usbutils), then `abovetop-fan devices` in the same desktop session. The confirmed hardware identifies as `FengPiaoSan / FanController`, USB HID interface 0. The hidraw number can change on reconnect. Use the current device key from `devices` when passing `--device`. If multiple devices match, select one explicitly.

If USB discovery succeeds but opening fails, check whether the active local user has read/write ACLs. Run `getfacl /dev/hidrawN` using the actual reported node. For PyUSB, inspect the corresponding `/dev/bus/usb/BBB/DDD` from the bus and device numbers in `lsusb`. The device-specific udev rule uses `TAG+="uaccess"`. Reload rules after installing it, then have the device enumerated again when safe. SSH sessions and system services can have different seat permissions. [Rule and setup](../README.md#usb-permissions)

Close the GUI, CLI monitor or other client using this device. Cooperating clients under the same Unix account share an exclusive device lock. Other tools or accounts can still access the USB interface.

## HIDAPI, libusb or Qt fails to load

Activate the project venv. The HID binding comes from the `hidapi` Python distribution (`python-hidapi` on Arch). Check its version with `python -m pip show hidapi`. An unrelated PyPI package named `hid` exposes a different API. A hidraw-enabled cython-hidapi build must provide `device().open_path` and enumerate Linux hidraw nodes. The dedicated `hidraw` module is used when the binding supplies both Linux backends. [Upstream binding](https://github.com/trezor/cython-hidapi)

For the optional comparison backend, install the `pyusb` extra and system libusb 1.0, close other sessions, then run `abovetop-fan --backend pyusb status`. This backend may temporarily release interface 0 from its kernel driver and reattach it on close. It should be selected deliberately before the operation.

If the desktop GUI fails to start, check `python -c 'from PySide6 import QtCharts, QtWidgets'` and try `abovetop-fan --mock gui` inside the desktop session. A missing Qt platform dependency can prevent startup even when the import succeeds. Use `QT_DEBUG_PLUGINS=1 abovetop-fan --mock gui` to identify a missing library. Keep installed Qt components and their platform plugins from compatible builds. The command-line monitor works without Qt. [Qt Linux requirements](https://doc.qt.io/qt-6/linux-requirements.html)

## Telemetry disappears or a read times out

The GUI clears old telemetry after the freshness interval. Wait for a new report. A curve reply can take several seconds and telemetry can arrive first. Allow about half a minute for four slots. The GUI reconnects to an identifiable controller after a disconnect. Reconnection requires fresh state before changes can be applied.

After a write or restore times out, delivery may already have occurred. Read the active profile and all four curves, compare them with the saved pre-change backup, and decide whether a new confirmed operation is necessary. A restore can stop after individual curves have already been verified. Earlier changes then remain in effect. The default automatic backup directory is `~/.local/state/abovetop-fan/backups/`, or `$XDG_STATE_HOME/abovetop-fan/backups/` when configured.

## Controller temperature or RPM differs from another tool

The external controller reports its own temperature. Compare it with NVIDIA GPU die temperature as a separate reading. The speed display uses `int(raw_speed / speed_factor)`. The divisor defaults to 8.0 and requires a finite positive value. Adjust it in **Settings → Fan speed factor** or use `--speed-factor` on the CLI. A `[fan]` section with `speed_factor=8.0` in `~/.config/abovetop-fan/fan.ini` sets the default when using the standard XDG directories. The capitalized filename `Fan.ini` is also recognized. [Telemetry encoding](protocol.md#telemetry)

## Collect a useful bug report

Include your distribution, Python and application versions, selected backend, VID/PID, interface and endpoint descriptions, plus the minimal steps to reproduce the issue. For a read problem use `abovetop-fan --debug get-curve --profile 1` or `abovetop-fan --debug monitor --count 4` locally. Debug output includes complete report bytes and actual lengths. Share only relevant, reviewed excerpts. Remove serial numbers, personal paths and private fan settings. Keep full configuration backups and unreviewed USB captures private. [Contributing](../CONTRIBUTING.md)
