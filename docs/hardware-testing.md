# Hardware testing

These results come from earlier, authorized sessions with one Abovetop RTX 4070 LP controller on Arch Linux. They describe the tested unit. The ordinary automated suite uses packet fixtures and an in-memory controller.

## What was observed

| Operation | Physical result |
| --- | --- |
| Discovery and access | An ordinary desktop user opened the FengPiaoSan FanController, `28e9:028a`, on interface 0. The HIDAPI backend used hidraw with `usbhid` attached. |
| Monitoring | Unsolicited 13-byte reports carried changing temperature, PWM, raw speed and active profile. Fan duty increased with rising controller temperature without a host command. The physical CLI and native Wayland GUI both received live readings. |
| Curve reads | HIDAPI and PyUSB received 65-byte replies for all four profiles. The four raw reports matched across backends. Separate four-profile reads took about 25–29 seconds. After the PyUSB session the kernel driver was attached and HIDAPI opened again. |
| Inactive-profile programming | With profile 1 active, HIDAPI raised one point on profile 2 by one percentage point. A separate indexed read returned all requested coordinates. Restoration was independently read back. All four raw curve replies then matched their baseline byte for byte. Telemetry continued to identify profile 1 as active throughout. |
| Active-profile programming | With profile 1 active, 21 test settings covered 100% down to 0% in five-point steps. Each temporary curve retained higher duty at elevated temperatures. Every indexed read-back matched and every requested duty appeared in telemetry. All four raw curve reports and the active profile matched the baseline after restoration. |
| Low duty | Raw fan speed reached zero at both 5% and 0% on this unit. Brief measurements do not establish a safe minimum, a restart threshold or a calibrated speed. |

The initial active-slot probe paused and restored the baseline after a telemetry gap exceeded two seconds. In the completed run, fresh telemetry was awaited across each transition. During ordinary reads, stale or unrelated profile replies could precede the requested reply. These observations informed the application's freshness deadline and indexed response matching.

The public tests retain selected, reviewed packet examples. Full backups can identify a particular device and reveal its entire cooling configuration. [Telemetry examples](../tests/fixtures/telemetry-golden.json) · [Curve sample](../tests/fixtures/curve-samples.json) · [Program round trip](../tests/fixtures/program-roundtrip.json)

## Limits of the evidence

- The tests programmed slots 1 and 2 through HIDAPI. Explicit profile selection, multi-profile restore and programming via PyUSB have simulator or protocol support but still need separate physical validation.
- A temperature/PWM observation was consistent with the displayed piecewise-linear curve. The control algorithm, filtering, mechanical response and behavior outside the first and last points remain undetermined. The source of controller temperature and absolute tachometer calibration also remain open.
- Read-only sessions found the same curves after closing the application and after temporary driver detachment. Storage medium, retention of a modified setting across exit, USB removal, host shutdown or loss of power, and firmware thermal protection remain unverified. Only reversible changes verified by read-back establish the outcomes listed above.
- The observed settings belonged to the tested unit. No factory defaults or compatibility with other cards have been established. [Wire protocol](protocol.md)

## Read-only checks on your unit

Close any other controller session, use the device-specific udev rule, and run as the active desktop user. The following commands discover the device, receive telemetry and export a private backup.

```bash
abovetop-fan devices
abovetop-fan monitor --count 8 --json
abovetop-fan export --file current-profiles.json
```

With a development checkout, an explicit flag enables one read-only integration test. Leave this flag off for ordinary development and CI.

```bash
python -m pytest -m hardware --hardware-read-only -q
```

## Validating a change

1. Agree on the target, the specific change and its restoration with the hardware owner. Back up all four curves and the active profile. Collect ordinary idle telemetry and monitor GPU die temperature separately.
2. Start with a small increase in duty on an inactive profile whose full curve is also suitable should it become active. Preview the intended values. Program the curve once and read the slot back. Check the other slots and the active profile. After a timeout, stop and inspect before attempting any subsequent change.
3. Restore the original curve as authorized, read all four slots again and compare the raw replies and the active profile against the backup. Profile selection requires its own test on a suitable stored curve, with subsequent telemetry confirming activation and restoration.

Power interruption, intentional low-duty sweeps and heating experiments are unnecessary for these checks.
