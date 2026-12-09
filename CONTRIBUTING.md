# Contributing to Abovetop Fan Controller

The CLI, GUI and tests can all run against an in-memory controller. Start with Python 3.11 or newer and a clone of this repository.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[gui,pyusb,dev]'
QT_QPA_PLATFORM=offscreen python -m pytest
abovetop-fan --mock gui
```

On Arch Linux or Omarchy, the system-package route in the [installation instructions](README.md#installation) lets the virtual environment use the distribution's Qt and USB packages. Each mock CLI process starts a fresh simulation.

## Reporting an issue

Include your distribution, Python and application versions, backend, and steps to reproduce. Tell us whether the result came from a mock or physical device. Redact serial numbers, usernames and local paths. For a compatibility report, include the GPU model, USB VID/PID, manufacturer/product strings if available, interface class and report sizes. A descriptor summary or a minimal redacted packet is usually enough.

## Submitting changes

Create a topic branch and send a pull request against `main`. Describe the observed behavior, the change and how you tested it. Use focused tests and update the protocol documentation when changing wire behavior. For additional hardware, document the evidence for matching it, isolate any protocol differences and keep the existing device match specific.

Exercise writes, disconnects, timeouts and error recovery in mock mode first. A physical write test requires an operator's explicit consent, a restorable backup and independent read-back. Keep cooling adequate throughout. The ordinary suite and CI must run without a physical device.

Submit independently authored work under GPL-3.0-or-later. Keep vendor executables, DLLs, icons, decompiled source, disassembly dumps, private configurations and unreviewed traffic captures out of issues, commits and pull requests.
