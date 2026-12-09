# Changelog

## 0.1.0 — initial public release candidate

- Native Linux hidraw transport, automatic discovery and optional PyUSB access for the Abovetop RTX 4070 LP controller.
- Live controller temperature, PWM and calculated RPM, with active-profile and telemetry freshness indicators.
- Four-point curve editing in the GUI and CLI, with separate actions to view, program and activate a profile. The editor extends the preview across the displayed temperature range.
- Profile backups, validated restoration, pre-change snapshots and verification by read-back or fresh telemetry.
- An in-memory mock controller and tests for the protocol, transports, controller, CLI and Qt interface.
- Reviewed packet fixtures and documentation of physical read-back and programming tests.

Future releases use semantic versioning.
