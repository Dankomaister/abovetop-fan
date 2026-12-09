# USB protocol

This reference describes the interface used by the FengPiaoSan FanController on the Abovetop RTX 4070 LP. **Observed** means a report or behavior was recorded on a physical controller. **Static** means independent inspection of the original Windows FanController V1.2 client established how it constructs or consumes a report. The firmware itself was unavailable.

## Transport and framing

The observed full-speed USB HID device identifies as `28e9:028a`, configuration 1, interface 0, alternate setting 0. Its interrupt endpoints are IN `0x81` and OUT `0x01`. Each endpoint has a maximum packet size of 64 bytes and a 10 ms interval. These are endpoint properties. The HID report descriptor defines the following complete **numbered reports**, including their first byte.

| Report ID | Direction | Payload | Total |
| --- | --- | ---: | ---: |
| `01` | Input | 12 | 13 |
| `02` | Input or output | 64 | 65 |

The descriptor declares no feature reports. Submit a complete report in one call, with the report ID exactly once at offset 0. Linux delivered both full lengths through hidraw and PyUSB. Both backends preserve the length actually received. A short transfer cannot be repaired by appending zeros.

HIDAPI uses a dynamically discovered hidraw node with the kernel HID driver attached. PyUSB explicitly discovers the interrupt endpoints and claims interface 0, detaching and reattaching the kernel driver when required. An explicit backend selection applies for the whole connection. The application uses one reader per connection and serializes configuration transactions.

## Known messages

Prefixes below are hexadecimal. In indexed messages, `i` is 0–3. The four user profiles map directly to wire indices by subtracting one.

| Direction | Prefix | Bytes | Meaning | Evidence |
| --- | --- | ---: | --- | --- |
| IN | `01` | 13 | Unsolicited controller telemetry | Observed, static |
| IN | `02 02 i` | 65 | Profile indication. The original client selects the corresponding on-screen button. | Static. Trigger and timing unknown. |
| OUT | `02 03 i` | 65 | Select the active hardware profile | Static. Simulator-tested. |
| OUT | `02 04 i` | 65 | Request stored curve for profile i | Observed, static |
| IN | `02 04 i` | 65 | Return stored four-point curve for profile i | Observed, static |
| OUT | `02 05 i` | 65 | Program four points for profile i | Observed on active and inactive slots over HIDAPI, static |
| IN | `02 05` | 65 | Indication following curve programming, with 63 opaque payload bytes | Observed. Status semantics unknown. |

## Telemetry

The controller sends telemetry approximately every 500 ms without initialization or polling. Offsets include the report ID. All multi-byte fields have big-endian byte order.

| Offset | Type | Field |
| ---: | --- | --- |
| 0 | uint8 | Report ID `01` |
| 1–4 | IEEE 754 binary32 | Controller sensor temperature, °C |
| 5 | uint8 | Active profile index |
| 6 | uint8 | PWM duty, percent |
| 7–8 | uint16 | Raw fan speed |
| 9–12 | 4 bytes | Opaque tail, unused by the original telemetry decoder |

Python's struct layout is `>BfBBH4s`. For example, `01 42 24 cc cd 00 1c 15 72 00 00 00 00` decodes to approximately 41.2 °C, user profile 1, 28% PWM and a raw speed of 5,490. The default display calculation gives `int(5490 / 8.0) == 686` RPM. The original divides in single precision and truncates. The port uses Python division and truncates, which can differ at a rounding boundary for custom divisors. Only finite, positive divisors are accepted. Independent tachometer calibration and the controller sensor's relationship to GPU die temperature are unknown. [Recorded telemetry examples](../tests/fixtures/telemetry-golden.json)

The reader timestamps host receipt. By default, the library makes a sample unavailable once it is more than two seconds old or the device disconnects. Host receipt time measures neither sensor sampling latency nor motor response time.

## Configuration frames

Request and selection use offsets 0–2 followed by 62 bytes. The original client leaves this trailing data unspecified. The Linux client sends zeros. The curve read response and program output use a common coordinate layout.

| Offset | Contents |
| --- | --- |
| 0 | Report ID `02` |
| 1 | Opcode `04` for a curve response or `05` for a program output |
| 2 | Profile index |
| 3–10 | Temperature 1 followed by PWM 1 |
| 11–18 | Temperature 2 followed by PWM 2 |
| 19–26 | Temperature 3 followed by PWM 3 |
| 27–34 | Temperature 4 followed by PWM 4 |
| 35–64 | 30 uninterpreted bytes |

The meaningful 35-byte prefix is `>BBB8f`. Each coordinate is a big-endian IEEE 754 float32. For example, `42 20 00 00 41 a0 00 00` represents 40 °C at 20% duty. The original reader consumes the first eight floats. The Linux decoder retains the incoming tail and the encoder initializes its outgoing tail to zero. All observed curve replies had a zero tail. The firmware's treatment of other tail values is unknown. [Recorded curve example](../tests/fixtures/curve-samples.json)

### Transactions and verification

Telemetry and unrelated configuration messages can arrive while a request is outstanding. Match the response length, report ID, opcode and profile. Several seconds can elapse before a matching response. Replies for a previous profile have been observed. The library sends one request with a bounded wait, 15 seconds per curve by default. There is no known transaction ID to distinguish two delayed replies for the same index.

The inbound `02 05` indication appeared after actual writes. Byte 2 was zero even after programming wire index 1. Treat everything after the opcode as opaque. The application verifies programming with a separate indexed read and compares all eight coordinates at wire float32 precision. It confirms activation against subsequent telemetry reporting the requested index. A successful USB transfer alone cannot establish either outcome. After ambiguous delivery, inspect the current settings before deciding whether another operation is appropriate. [Program and restore packet examples](../tests/fixtures/program-roundtrip.json)

### Editor and firmware behavior

The observed protocol carries exactly four temperature/PWM pairs per profile. No variable-length curve or additional control point has been identified. For programming, the Linux editor accepts 20–100 °C and 0–100% duty, following the original drag editor. It requires finite, nondecreasing temperatures and duties. Equal temperatures require equal duty, including after conversion to float32. A stored curve with two coincident points was observed. These constraints describe host validation. Firmware acceptance outside these limits is unknown.

The chart connects points with straight segments and extends the endpoint duties horizontally to the plot boundaries. The simulator uses that same interpolation. Physical telemetry at one operating point was consistent with linear interpolation to whole-percent precision. Firmware interpolation, rounding, out-of-range behavior, hysteresis, smoothing and temperature filtering have not been independently established. A fan's mechanical response can also lag a change in PWM. [Hardware test results and limitations](hardware-testing.md)
