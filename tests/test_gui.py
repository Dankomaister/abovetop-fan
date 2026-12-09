# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""Qt end-to-end checks use a synthetic device and isolated application state."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCharts")
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from abovetop_fan.config import curve_to_json, load_json, save_json
from abovetop_fan.controller import Controller
from abovetop_fan.gui.main_window import MainWindow
from abovetop_fan.transport import MockTransport


def wait_for(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        QTest.qWait(8)
    assert predicate(), "Timed out waiting for Qt or the mock device"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["abovetop-fan-test"])


@pytest.fixture
def ui(app, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    mock = MockTransport(telemetry_interval=.05)
    controller = Controller(mock)
    settings = QSettings(str(tmp_path / "gui.ini"), QSettings.Format.IniFormat)
    window = MainWindow(controller, backend="mock", settings=settings)
    window.show()
    try:
        wait_for(lambda: window.fresh_curve and window.busy is None)
        yield window, mock
    finally:
        monkeypatch.setattr(window, "confirm", lambda *_: True)
        window.close()
        wait_for(lambda: not window.worker.isRunning())
        window.close()
        window.deleteLater()
        app.processEvents()


def mutations(mock):
    return [report for report in mock.writes if report[1] in (3, 5)]


def test_live_telemetry_and_browse_without_activation(ui):
    window, mock = ui
    wait_for(lambda: window.active_profile == 0)
    assert "Mock" in window.connection_label.text()
    assert window.values[1].text().endswith("RPM")
    assert window.editor.chart.live.count() == 1
    window.tabs.setCurrentIndex(2)
    wait_for(lambda: window.fresh_curve and window.busy is None)
    assert window.stored.points[0].pwm == mock.curves[2][0][1]
    assert window.values[3].text() == "1"
    assert window.editor.chart.live.count() == 0
    assert mutations(mock) == []


def test_drag_updates_numbers_and_numeric_input_updates_graph(ui, monkeypatch):
    window, mock = ui
    graph = window.editor.chart
    curve = window.stored
    controls = [QPointF(p.temperature, p.pwm) for p in curve.points]
    left, right = graph.x_axis.min(), graph.x_axis.max()
    stored_line = [QPointF(left, controls[0].y()), *controls, QPointF(right, controls[-1].y())]
    assert graph.handles.points() == controls
    assert graph.line.points() == stored_line
    initial = graph.handles.at(1)
    target = initial + QPointF(2, 4)

    def viewport(value):
        return graph.mapFromScene(graph.chart().mapToScene(graph.chart().mapToPosition(value, graph.handles)))

    QTest.mousePress(graph.viewport(), Qt.MouseButton.LeftButton, pos=viewport(initial))
    QTest.mouseMove(graph.viewport(), viewport(target))
    QTest.mouseRelease(graph.viewport(), Qt.MouseButton.LeftButton, pos=viewport(target))
    point = window.editor.draft.points[1]
    assert abs(point.temperature - target.x()) < .6
    assert abs(point.pwm - target.y()) < .7
    assert window.editor.fields[1][0].value() == point.temperature
    assert graph.stored_line.points() == stored_line
    assert window.dirty and window.apply_button.isEnabled()
    window.editor.fields[1][1].setValue(57.1234)
    assert graph.handles.at(1).y() == pytest.approx(57.1234)
    window.editor.fields[0][1].setValue(31)
    window.editor.fields[3][1].setValue(91)
    preview = [QPointF(p.temperature, p.pwm) for p in window.editor.draft.points]
    assert len(preview) == 4 and graph.handles.points() == preview
    assert graph.line.points() == [QPointF(left, 31), *preview, QPointF(right, 91)]
    assert graph.stored_line.points() == stored_line
    assert window.stored == curve
    assert mutations(mock) == []
    monkeypatch.setattr(window, "confirm", lambda *_: False)
    window.revert_button.click()
    window.tabs.setCurrentIndex(2)
    assert window.profile == 0 and window.tabs.currentIndex() == 0
    assert window.dirty
    monkeypatch.setattr(window, "confirm", lambda *_: True)
    window.revert_button.click()
    assert window.editor.draft == curve and not window.dirty
    assert graph.stored_line.count() == 0


def test_edited_same_value_clean_and_out_of_order_disabled(ui):
    window, mock = ui
    box = window.editor.fields[1][0]
    box.setValue(window.stored.points[0].temperature - 1)
    assert "cannot be applied" in window.preview_label.text()
    assert not window.apply_button.isEnabled()
    box.setValue(window.stored.points[1].temperature)
    assert not window.dirty
    assert not mutations(mock)


def test_confirm_apply_and_activate(ui, monkeypatch):
    window, mock = ui
    window.tabs.setCurrentIndex(1)
    wait_for(lambda: window.busy is None and window.fresh_curve)
    new_pwm = window.stored.points[1].pwm + 1
    window.editor.fields[1][1].setValue(new_pwm)
    monkeypatch.setattr(window, "confirm", lambda *_: False)
    window.apply_button.click()
    window.activate_button.click()
    assert not mutations(mock)
    monkeypatch.setattr(window, "confirm", lambda *_: True)
    window.apply_button.click()
    wait_for(lambda: window.busy is None)
    assert window.stored.points[1].pwm == new_pwm
    assert not window.dirty
    assert [r[:3] for r in mutations(mock)] == [bytes((2, 5, 1))]
    assert mock.active_profile == 0
    window.activate_button.click()
    wait_for(lambda: window.busy is None and window.active_profile == 1)
    assert [r[:3] for r in mutations(mock)][1:] == [bytes((2, 3, 1))]


def test_disconnect_reconnect_keeps_draft_without_write(ui):
    window, mock = ui
    window.editor.fields[1][1].setValue(54)
    draft = window.editor.draft
    mock.unplug()
    wait_for(lambda: not window.online)
    assert all(v.text() == "—" for v in window.values)
    assert not window.apply_button.isEnabled()
    assert not window.fresh_curve
    mock.plug()
    window.next_reconnect = 0
    window.tick()
    wait_for(lambda: window.online and window.fresh_curve and window.busy is None)
    assert window.dirty and window.editor.draft == draft
    assert not mutations(mock)


def test_stale_status_clears_last_values(ui, monkeypatch):
    window, _ = ui
    wait_for(lambda: window.values[0].text() != "—")
    monkeypatch.setattr(window.controller, "status", lambda: None)
    window.tick()
    assert "Telemetry unavailable" in window.connection_label.text()
    assert all(v.text() == "—" for v in window.values)
    assert not window.activate_button.isEnabled()
    assert window.editor.chart.live.count() == 0


def test_export_import_preview_and_restore(ui, monkeypatch, tmp_path):
    window, mock = ui
    backup = tmp_path / "backup.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(backup), ""))
    window.backup_action.trigger()
    wait_for(lambda: backup.exists() and window.busy is None)
    data = load_json(backup)
    assert data["source"] == "mock" and len(data["profiles"]) == 4

    curve_file = tmp_path / "preview.json"
    curve = curve_to_json(window.stored)
    curve["points"][1]["pwm"] += 1
    save_json(curve_file, curve)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(curve_file), ""))
    window.import_action.trigger()
    assert window.dirty
    assert window.editor.fields[1][1].value() == curve["points"][1]["pwm"]
    assert mutations(mock) == []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(backup), ""))
    monkeypatch.setattr(window, "confirm", lambda *_: False)
    window.restore_action.trigger()
    assert window.dirty and mutations(mock) == []
    monkeypatch.setattr(window, "confirm", lambda *_: True)
    window.apply_button.click()
    wait_for(lambda: window.busy is None)
    assert window.stored.points[1].pwm == curve["points"][1]["pwm"]
    window.restore_action.trigger()
    wait_for(lambda: window.busy is None and window.fresh_curve)
    assert not window.dirty
    assert window.stored.points[1].pwm == data["profiles"][0]["points"][1]["pwm"]
    assert [report[:3] for report in mutations(mock)] == [bytes((2, 5, 0))] * 2


def test_slow_curve_read_allows_live_updates_and_prompt_disconnect(ui):
    window, mock = ui
    wait_for(lambda: window.values[0].text() != "—")
    mock.drop_responses = True
    window.read_button.click()
    assert window.busy == "read"
    original = window.values[0].text()
    wait_for(lambda: window.values[0].text() != original)
    assert window.busy == "read" and window.connection_button.isEnabled()
    window.connection_button.click()
    wait_for(lambda: not window.online and window.busy is None, seconds=1)
    assert all(v.text() == "—" for v in window.values)
    assert not mutations(mock)


def test_close_with_unverified_write_leaves_error_visible(ui, monkeypatch):
    from threading import Event

    window, mock = ui
    monkeypatch.setattr(window, "confirm", lambda *_: True)
    release = Event()

    def fail_verification(*args, **kwargs):
        release.wait(2)
        raise RuntimeError("Curve read-back failed")

    monkeypatch.setattr(window.controller, "program_curve", fail_verification)
    window.editor.fields[1][1].setValue(54)
    window.apply_button.click()
    assert window.busy == "apply"
    window.close()
    assert window.close_after_mutation and window.isVisible()
    release.set()
    wait_for(lambda: window.isEnabled() and window.busy is None)
    assert "read-back failed" in window.statusBar().currentMessage()
    assert window.isVisible() and not window.fresh_curve
    assert not mutations(mock)


def test_close_cancels_pending_read(ui):
    window, mock = ui
    mock.drop_responses = True
    window.read_button.click()
    assert window.busy == "read"
    window.close()
    wait_for(lambda: not window.isVisible() and not window.worker.isRunning(), seconds=1)
    assert not mutations(mock)
