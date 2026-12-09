# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""CLI public commands through the shared library and synthetic USB transport."""

import io
import json
from pathlib import Path

import pytest

from abovetop_fan import cli
from abovetop_fan.transport import MockTransport, TransportError


@pytest.fixture
def device(monkeypatch, tmp_path):
    transport = MockTransport(telemetry_interval=0.01)

    def construct(name):
        assert name == "mock", "CLI tests must never communicate with physical devices"
        return transport

    monkeypatch.setattr(cli, "make_transport", construct)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return transport


def response(output):
    return json.loads(output.readouterr().out)


def test_discovery_status_and_info(capsys, device):
    assert cli.main(["--mock", "devices", "--json"]) == 0
    assert response(capsys)[0]["key"] == "mock:0"
    assert cli.main(["--device", "mock:0", "--mock", "info", "--json"]) == 0
    assert response(capsys)["serial"] == "MOCK-1"
    assert cli.main(["--json", "status", "--backend", "mock", "--speed-factor", "2"]) == 0
    sample = response(capsys)
    assert sample["profile"] == 1
    assert sample["rpm"] == int(sample["raw_speed"] / 2)
    assert device.writes == []


def test_monitor_json_lines(capsys, device):
    assert cli.main(["monitor", "--mock", "--count", "3", "--json"]) == 0
    samples = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(samples) == 3
    assert len({sample["observed_at"] for sample in samples}) == 3
    assert all(sample["backend"] == "mock" for sample in samples)


def test_read_curves_and_export(device, capsys, tmp_path):
    assert cli.main(["--mock", "profiles", "--json"]) == 0
    assert [entry["profile"] for entry in response(capsys)["profiles"]] == [1, 2, 3, 4]
    assert cli.main(["--mock", "get-curve", "--profile", "3", "--json"]) == 0
    assert response(capsys)["points"][0]["pwm"] == device.curves[2][0][1]
    path = tmp_path / "backup.json"
    assert cli.main(["--mock", "export", "--file", str(path)]) == 0
    backup = json.loads(path.read_text())
    assert backup["source"] == "mock" and backup["active_profile"] == 1
    assert all(packet[1] == 4 for packet in device.writes)


@pytest.fixture
def curvefile(tmp_path):
    path = tmp_path / "curve.json"
    path.write_text(json.dumps({"points": [{"temperature": t, "pwm": p}
                                            for t, p in ((25, 30), (40, 50), (60, 75), (75, 100))]}))
    return str(path)


def test_preview_only_and_no_unconfirmed_program(device, curvefile, capsys, monkeypatch):
    args = ["set-curve", "--mock", "--file", curvefile, "--profile", "4", "--json"]
    assert cli.main(args + ["--dry-run"]) == 0
    assert response(capsys)["dry_run"]
    assert device.writes == []
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(args) == 3
    assert not device.writes
    assert "Confirmation required" in capsys.readouterr().err
    assert cli.main(args + ["--yes"]) == 0
    assert Path(response(capsys)["backup_file"]).is_file()
    assert [p[:3] for p in device.writes if p[1] != 4] == [bytes([2, 5, 3])]


def test_select_and_restore_dry_run_and_explicit(device, tmp_path):
    path = tmp_path / "original.json"
    assert cli.main(["--mock", "export", "--file", str(path)]) == 0
    assert cli.main(["--mock", "select-profile", "2", "--dry-run"]) == 0
    assert device.active_profile == 0
    assert cli.main(["select-profile", "2", "--yes", "--mock"]) == 0
    assert device.active_profile == 1
    after = len(device.writes)
    args = ["restore", "--file", str(path), "--mock"]
    assert cli.main(args + ["--dry-run"]) == 0
    assert all(p[1] == 4 for p in device.writes[after:])
    assert device.active_profile == 1
    assert cli.main(args + ["--yes"]) == 0
    assert device.active_profile == 0


@pytest.mark.parametrize("args", [["get-curve", "--profile", "5"], ["select-profile", "0"],
                                  ["monitor", "--count", "0"], ["status", "--dry-run"],
                                  ["--mock", "status", "--backend", "hidapi"]])
def test_bad_arguments(args):
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2


def test_failures_have_exit_status(device, capsys, tmp_path):
    assert cli.main(["status", "--mock", "--device", "wrong", "--json"]) == 1
    assert "error" in json.loads(capsys.readouterr().err)
    assert cli.main(["status", "--mock", "--speed-factor", "nan"]) == 2
    path = tmp_path / "curve.json"
    path.write_text("[]")
    assert cli.main(["set-curve", "--file", str(path), "--profile", "1", "--yes", "--mock"]) == 2
    assert device.writes == []


def test_monitor_exits_on_interrupt_and_releases_handle(device, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.Controller, "wait_telemetry", interrupted)
    assert cli.main(["monitor", "--mock"]) == 130
    with pytest.raises(TransportError, match="disconnected"):
        device.read(1)


def test_gui_command_passes_backend_and_device(monkeypatch):
    import abovetop_fan.gui
    received = {}

    def fake_gui(**kwargs):
        received.update(kwargs)
        return 0

    monkeypatch.setattr(abovetop_fan.gui, "run_gui", fake_gui)
    assert cli.main(["gui", "--mock", "--device", "mock:0", "--speed-factor", "9"]) == 0
    assert received == {"backend": "mock", "selector": "mock:0", "speed_factor": 9.0}


@pytest.mark.parametrize("answer,code,profile", [("no", 3, 0), ("yes", 0, 1)])
def test_interactive_confirmation(device, monkeypatch, answer, code, profile):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Terminal(answer + "\n"))
    assert cli.main(["--mock", "select-profile", "2"]) == code
    assert device.active_profile == profile


def test_ambiguous_cli_write_lists_backup_and_stops(device, monkeypatch, capsys, curvefile):
    original_write = device.write

    def ambiguous(frame):
        if frame[1] == 5:
            device.fail_next_write_after_delivery = True
        original_write(frame)

    monkeypatch.setattr(device, "write", ambiguous)
    assert cli.main(["--mock", "set-curve", "--profile", "2", "--file", curvefile, "--yes"]) == 4
    error = capsys.readouterr().err
    assert "unverified" in error and "Previous settings saved to" in error
    assert sum(frame[1] == 5 for frame in device.writes) == 1
