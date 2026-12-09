# Abovetop Fan Controller

*Native Linux fan control for the Abovetop RTX 4070 LP (九魂 RTX 4070 LP).*

This graphics card uses a separate USB controller that varies fan duty with temperature. Abovetop Fan Controller lets you see what the controller is doing and edit the curves it runs. The card continues to control the fan when the application is closed. This unofficial, independently developed implementation runs directly on Linux without Windows, Wine or vendor software.

![The Qt editor in mock mode with live telemetry, four control points, an unapplied curve and the dashed stored curve](docs/images/mock-controller.png)

## Features and hardware support

- Monitor controller temperature, PWM duty, calculated RPM and the active profile in a Qt desktop window or as a stream of JSON records.
- Browse four hardware profiles. Drag any of the four points per curve or enter exact values, preview changes, program a curve and activate a profile separately.
- Export all four curves and the active profile to JSON. Confirmed changes save a fresh backup and verify the resulting state. The CLI and reusable Python API work on headless systems.
- Discover the USB device automatically and run as a regular user. HIDAPI uses Linux hidraw. An optional PyUSB backend supports libusb comparisons. A built-in simulator lets you try the entire workflow offline.

| Confirmed card | USB VID:PID | Manufacturer / product | Interface |
| --- | --- | --- | --- |
| Abovetop RTX 4070 LP (九魂 RTX 4070 LP) | `28e9:028a` | `FengPiaoSan` / `FanController` | USB HID, interface 0 |

On one physical controller, both transports received telemetry and read all four curves. HIDAPI programmed an active and an inactive profile, verified the changes and restored the original values. Explicit profile switching and the multi-profile restore workflow have simulator coverage. Compatibility with other cards, programming over PyUSB and retention across power loss remain unverified. [Hardware test results](docs/hardware-testing.md)

## Installation

Use Python 3.11 or newer. The physical-device checks used Arch Linux with Python 3.14. Start in a checkout of this repository.

### Arch Linux and Omarchy

Install the following packages if missing. The Arch HID binding and PySide6 packages use the distribution's Python interpreter. [Arch HIDAPI binding](https://archlinux.org/packages/extra/x86_64/python-hidapi/)

```bash
sudo pacman -S --needed python python-pip python-setuptools python-wheel \
  python-hidapi python-pyusb libusb pyside6 qt6-charts
python -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install --no-index --no-build-isolation -e '.[gui,pyusb]'
```

### Debian, Ubuntu and other Linux distributions

For a Debian 13 or Ubuntu 24.04 desktop with the distribution's Python, install venv support and the system libraries used by USB and Qt. Then install from the checkout into an isolated environment. This route uses Python wheels where available. Hardware validation was performed on Arch. [Qt Linux library requirements](https://doc.qt.io/qt-6/linux-requirements.html)

```bash
sudo apt install python3-venv libudev1 libusb-1.0-0 libegl1 libgl1 \
  libxkbcommon-x11-0 libxcb-cursor0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install '.[gui,pyusb]'
```

On other distributions install the corresponding libraries and use the same venv and pip commands. For a CLI-only install use `python -m pip install .`. The HID dependency is the `hidapi` Python distribution (cython-hidapi). A hidraw-only build exposes `hid.device()`. Dual-backend Linux builds expose the hidraw implementation as `hidraw.device()`. [Binding build configuration](https://github.com/trezor/cython-hidapi/blob/master/setup.py)

Verify the installation offline, then launch the mock GUI from the activated environment.

```bash
abovetop-fan --mock monitor --count 2
abovetop-fan --mock gui
```

### USB permissions

The included udev rule grants the active local desktop user access to the matching USB and hidraw nodes. If your system lacks the rule, install it once from the checkout.

```bash
sudo install -m 0644 udev/70-abovetop-fan.rules /etc/udev/rules.d/70-abovetop-fan.rules
sudo udevadm control --reload-rules
```

The rule applies on the next device enumeration. If reconnection is necessary, do it when the equipment can be safely powered down. Start the application from your ordinary user session. [Permission diagnostics](docs/troubleshooting.md)

## Usage

**Read and monitor.** Close the GUI or disconnect it before opening a second session to the same controller. Add `--device KEY` using the key from `devices` if more than one matches. A complete four-profile read can take about half a minute.

```bash
abovetop-fan devices
abovetop-fan gui
abovetop-fan status
abovetop-fan monitor                         # Ctrl+C to stop
abovetop-fan monitor --count 4 --json
abovetop-fan profiles
abovetop-fan get-curve --profile 2 --json > curve.json
abovetop-fan export --file backup.json
```

**Edit in the GUI.** A profile tab selects the curve to view. The telemetry strip identifies the active hardware profile. Drag a round point or edit its number to change the local preview. The dashed line shows the stored curve during editing, and the square marks a fresh operating point when viewing the active profile. **Apply curve** programs the displayed slot. **Activate profile** selects its stored curve for cooling. **File → Import** loads a preview. **File → Restore** applies a complete backup after confirmation.

**Preview a CLI change.** Edit the four `temperature` and `pwm` values in a copy of the JSON from `get-curve`. Dry-run validates the candidate and shows the intended action without sending a configuration change.

```bash
abovetop-fan set-curve --profile 2 --file curve.json --dry-run
abovetop-fan select-profile 2 --dry-run
abovetop-fan restore --file backup.json --dry-run
```

**Commands that change hardware.** Run each only when you intend that change. Interactive commands ask you to type `yes`. For a deliberately authorized scripted change, supply `--yes`. A program operation reads the addressed curve back. Activation waits for fresh telemetry reporting the selected profile. Restore checks the backup's source and available identity fields, applies differing curves, and returns to the saved active profile.

```bash
abovetop-fan set-curve --profile 2 --file curve.json
abovetop-fan select-profile 2
abovetop-fan restore --file backup.json
```

The GUI, CLI and backup format number profiles 1–4. The Python controller API uses indices 0–3. Supply `--mock` to any command to operate on an in-memory controller. Each standalone mock process starts with its own synthetic settings.

## Cooling safety

Incorrect fan settings can cause overheating, instability, reduced hardware life or permanent damage. Keep a private backup of the original profiles. Check controller telemetry and independently monitor GPU die temperature after changes. On the tested card, raw fan speed reached zero at low duty. A curve that passes input validation can still provide inadequate cooling.

The temperature displayed here comes from the controller sensor. Its relationship to the NVIDIA GPU die sensor is unknown. RPM uses the original display calculation with a configurable divisor of 8.0. Firmware smoothing, thermal safeguards and retention after loss of power are unverified. To reverse an edit, explicitly restore the saved settings and verify the result. [Protocol and limits](docs/protocol.md)

## Development

The controller library, transports, CLI and Qt frontend are in `src/abovetop_fan/`. Offline tests and reviewed packet examples live in `tests/`. To develop in an activated venv, install the editable package and run the suite using the offscreen Qt platform.

```bash
python -m pip install -e '.[gui,pyusb,dev]'
QT_QPA_PLATFORM=offscreen python -m pytest
```

The default suite uses recorded packets and synthetic controllers. For setup, bug reports and pull requests see [Contributing](CONTRIBUTING.md). For byte layouts, verification procedures and diagnosis see the [protocol reference](docs/protocol.md), [hardware test record](docs/hardware-testing.md) and [troubleshooting guide](docs/troubleshooting.md).

## License and affiliation

Copyright © 2026 Daniel Hedman. The independently written project is licensed under the GNU General Public License, version 3 or later (`GPL-3.0-or-later`), without warranty to the extent permitted by applicable law. Dependencies have their own licenses. [License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

This project has no affiliation with, endorsement from or support from Abovetop or the original controller manufacturer. The USB protocol was reverse-engineered for Linux interoperability. Proprietary vendor binaries, resources and implementation code are excluded from this distribution.
