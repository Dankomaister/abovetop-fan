# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import pytest


def pytest_addoption(parser):
    parser.addoption("--hardware-read-only", action="store_true", help="Enable the real HIDAPI read-only test")


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--hardware-read-only"):
        for item in items:
            if "hardware" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="Use --hardware-read-only to enable read-only USB access"))


os.environ["QT_QPA_PLATFORM"] = "offscreen"
