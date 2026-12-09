# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command line for device discovery, telemetry and explicit configuration transactions."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

from . import config, protocol
from .controller import Controller, VerificationError
from .models import validated_factor, wire_index
from .transport import make_transport


CHANGES = {"set-curve", "select-profile", "restore"}


class ConfirmationError(RuntimeError):
    pass


def _parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--backend", "--transport", choices=("hidapi", "pyusb", "mock"),
                        help="USB transport (default: hidapi)")
    common.add_argument("--mock", action="store_true", help="use a synthetic in-memory controller")
    common.add_argument("--device", help="device key from devices, or a unique serial")
    common.add_argument("--speed-factor", type=float, help="positive raw-speed to RPM divisor (default: 8)")
    common.add_argument("--json", action="store_true", help="emit JSON (monitor emits one object per line)")
    common.add_argument("-v", "--verbose", action="store_true", help="log connection events")
    common.add_argument("--debug", action="store_true", help="log hexadecimal USB reports")
    common.add_argument("--yes", action="store_true", help="confirm a configuration change")
    common.add_argument("--dry-run", action="store_true", help="preview a configuration change")

    parser = argparse.ArgumentParser(prog="abovetop-fan", parents=[common],
                                     description="Abovetop RTX 4070 LP USB fan controller")
    subs = parser.add_subparsers(dest="command", required=True)
    help_text = {
        "devices": "list matching controllers",
        "info": "show connected device identity and transport",
        "status": "wait for fresh controller telemetry",
        "monitor": "stream fresh telemetry until interrupted",
        "profiles": "read all four hardware curves",
        "get-curve": "read one stored curve",
        "select-profile": "activate one stored profile",
        "set-curve": "program a four-point curve from JSON",
        "export": "save a complete controller backup",
        "restore": "restore four profiles and the active profile from a backup",
        "gui": "launch the native graphical editor",
    }
    for name, description in help_text.items():
        sub = subs.add_parser(name, parents=[common], help=description, description=description)
        if name in ("get-curve", "set-curve"):
            sub.add_argument("--profile", type=int, required=True, choices=range(1, 5))
        elif name == "select-profile":
            sub.add_argument("profile", type=int, choices=range(1, 5))
        if name in ("set-curve", "export", "restore"):
            sub.add_argument("--file", type=Path, required=True)
        if name == "monitor":
            sub.add_argument("--count", type=int, help="stop after this many samples")
    return parser


def _emit(args, data, message):
    if args.json:
        print(json.dumps(data, ensure_ascii=False, allow_nan=False), flush=True)
    else:
        prefix = "[mock] " if args.mock or args.backend == "mock" else ""
        print(prefix + message, flush=True)


def _identity(info):
    return f"{info.key}  {info.manufacturer} {info.product}  serial {info.serial or 'unavailable'}"


def _points(curve):
    return "  ·  ".join(f"{p.temperature:g} °C / {p.pwm:g}%" for p in curve.points)


def _change_points(curve):
    summary = _points(curve)
    if any(point.pwm == 0 for point in curve.points):
        summary += "  (0% PWM may stop the fan.)"
    return summary


def _telemetry(args, controller, backend):
    previous = None
    count = args.count if args.command == "monitor" else 1
    while count is None or count > 0:
        sample = controller.wait_telemetry(after=previous)
        previous = controller.telemetry_timestamp
        data = {"observed_at": datetime.now(timezone.utc).isoformat(), "backend": backend,
                "temperature_c": sample.temperature, "pwm_percent": sample.pwm,
                "rpm": sample.rpm, "raw_speed": sample.raw_speed, "profile": sample.profile + 1,
                "speed_factor": controller.speed_factor, "reserved_hex": sample.reserved.hex()}
        text = (f"{data['observed_at']}  {sample.temperature:5.1f} °C  "
                f"{sample.pwm:3}% PWM  {sample.rpm:5} RPM  Profile {sample.profile + 1}")
        _emit(args, data, text)
        if count is not None:
            count -= 1


def _read(args, controller, info, backend):
    if args.command == "info":
        data = {**asdict(info), "backend": backend, "speed_factor": controller.speed_factor}
        _emit(args, data, f"{_identity(info)}\nBackend {backend}  ·  RPM divisor {controller.speed_factor:g}")
    elif args.command in ("status", "monitor"):
        _telemetry(args, controller, backend)
    elif args.command == "profiles":
        curves = controller.read_all_curves()
        entries = [{"profile": i, **config.curve_to_json(curve)} for i, curve in enumerate(curves, 1)]
        text = "\n".join(f"Profile {i}  {_points(curve)}" for i, curve in enumerate(curves, 1))
        _emit(args, {"backend": backend, "profiles": entries}, text)
    elif args.command == "get-curve":
        curve = controller.read_curve(wire_index(args.profile))
        _emit(args, {"profile": args.profile, "backend": backend, **config.curve_to_json(curve)},
              f"Profile {args.profile}  {_points(curve)}")
    elif args.command == "export":
        data = controller.backup()
        config.save_json(args.file, data)
        _emit(args, {"file": str(args.file), "source": data["source"], "active_profile": data["active_profile"]},
              f"Saved profiles 1–4 and active profile {data['active_profile']} to {args.file}")


def _prepare_change(args, controller):
    if args.command == "restore":
        data = config.load_json(args.file)
        active, curves = controller.validate_restore(data)
        for i, curve in enumerate(curves):
            protocol.encode_program(i, curve)
        details = "\n".join(f"Profile {i}  {_change_points(curve)}" for i, curve in enumerate(curves, 1))
        description = f"Restore {args.file} and activate profile {active + 1}.\n{details}"
        return description, lambda: controller.restore(data, confirmed=True)
    index = wire_index(args.profile)
    if args.command == "select-profile":
        curve = controller.read_curve(index)
        return (f"Activate profile {args.profile}.\n{_change_points(curve)}",
                lambda: controller.select_profile(index, confirmed=True))
    data = config.load_json(args.file)
    curve = config.curve_from_json(data)
    protocol.encode_program(index, curve)
    source = "synthetic mock curve" if data.get("backend") == "mock" else "curve"
    return (f"Program profile {args.profile} from {source} {args.file}.\n{_change_points(curve)}",
            lambda: controller.program_curve(index, curve, confirmed=True))


def _change(args, controller, info, backend):
    description, apply = _prepare_change(args, controller)
    warning = "Low PWM can provide insufficient cooling. Monitor controller temperature after changes."
    target = f"{backend} {info.key} (serial {info.serial or 'unavailable'})"
    if args.dry_run:
        _emit(args, {"dry_run": True, "backend": backend, "target": info.key, "action": description,
                     "warning": warning}, f"Dry run for {target}\n{description}\n{warning}")
        return
    if not args.yes and not sys.stdin.isatty():
        raise ConfirmationError(f"Confirmation required. Use --yes to authorize this change. {warning}")
    print(f"{target}\n{description}\n{warning}", file=sys.stderr)
    if not args.yes:
        print("Apply this change? Type yes to confirm: ", end="", flush=True, file=sys.stderr)
        if sys.stdin.readline().strip().lower() != "yes":
            raise ConfirmationError("Configuration change cancelled.")
    try:
        apply()
    except VerificationError as exc:
        raise VerificationError(f"{exc} Previous settings saved to {controller.last_backup_path}") from exc
    except KeyboardInterrupt:
        if controller.last_backup_path:
            print(f"Verification interrupted. Inspect controller state before retrying. "
                  f"Previous settings saved to {controller.last_backup_path}", file=sys.stderr)
        raise
    _emit(args, {"verified": True, "backend": backend, "backup_file": str(controller.last_backup_path)},
          f"Configuration verified. Previous settings saved to {controller.last_backup_path}")


def main(argv=None):
    parser = _parser()
    defaults = argparse.Namespace(backend=None, mock=False, device=None, verbose=False, debug=False,
                                  json=False, dry_run=False, yes=False, speed_factor=None)
    args = parser.parse_args(argv, namespace=defaults)
    if args.mock and args.backend not in (None, "mock"):
        parser.error("--mock conflicts with a physical --backend")
    if (args.dry_run or args.yes) and args.command not in CHANGES:
        parser.error("--dry-run and --yes apply only to configuration-changing commands")
    if args.command == "monitor" and args.count is not None and args.count <= 0:
        parser.error("--count must be positive")
    backend = "mock" if args.mock else (args.backend or "hidapi")
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        if args.speed_factor is not None:
            validated_factor(args.speed_factor)
        if args.command == "gui":
            from .gui import run_gui
            return run_gui(backend=backend, selector=args.device, speed_factor=args.speed_factor)
        transport = make_transport(backend)
        if args.command == "devices":
            devices = transport.devices()
            _emit(args, [asdict(device) for device in devices],
                  "\n".join(_identity(device) for device in devices) or "No matching controllers found.")
            return 0
        factor = args.speed_factor if args.speed_factor is not None else config.read_speed_factor()
        controller = Controller(transport, speed_factor=factor)
        try:
            info = controller.connect(args.device)
            logging.info("Connected to %s using %s", info.key, backend)
            if args.command in CHANGES:
                _change(args, controller, info, backend)
            else:
                _read(args, controller, info, backend)
        finally:
            controller.disconnect()
        return 0
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else f"abovetop-fan: {exc}", file=sys.stderr)
        if isinstance(exc, ConfirmationError):
            return 3
        if isinstance(exc, VerificationError):
            return 4
        return 2 if isinstance(exc, ValueError) else 1


if __name__ == "__main__":
    sys.exit(main())
