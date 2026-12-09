# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

import pytest
from abovetop_fan.config import parse_backup
from abovetop_fan.controller import Controller
from abovetop_fan.transport import make_transport


@pytest.mark.hardware
def test_passive_telemetry_and_read_only_backup():
    controller = Controller(make_transport("hidapi"))
    try:
        controller.connect()
        sample = controller.wait_telemetry()
        assert 0 <= sample.pwm <= 100
        snapshot = controller.backup()
        assert len(parse_backup(snapshot)[1]) == 4
        assert snapshot["source"] == "hardware"
    finally:
        controller.disconnect()
