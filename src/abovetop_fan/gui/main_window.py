# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

from functools import partial
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QFont, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow,
    QMenu, QMessageBox, QPushButton, QInputDialog, QStyle, QSystemTrayIcon, QTabBar,
    QVBoxLayout, QWidget,
)

from ..config import curve_from_json, load_json, parse_backup, save_json
from .curve_editor import CurveEditor
from .worker import Worker


def label(text="", *, heading=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if heading:
        font = widget.font()
        font.setPointSizeF(max(12.0, font.pointSizeF() * 1.6))
        font.setWeight(QFont.Weight.DemiBold)
        widget.setFont(font)
    return widget


class MainWindow(QMainWindow):
    def __init__(self, controller, backend="hidapi", selector=None, settings=None):
        super().__init__()
        self.controller = controller
        self.backend = backend
        self.selector = selector
        self.settings = settings if settings is not None else QSettings(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, "abovetop-fan", "gui"
        )
        self.setWindowTitle("Abovetop Fan Controller" + (" · Mock controller" if backend == "mock" else ""))
        self.setWindowIcon(QIcon.fromTheme("preferences-system-performance", self.style().standardIcon(
            QStyle.StandardPixmap.SP_ComputerIcon
        )))
        self.online = False
        self.device = None
        self.session = 0
        self.reconnecting = False
        self.next_reconnect = 0
        self.busy = None
        self.active_profile = None
        self.profile = 0
        self.stored = None
        self.import_source = None
        self.fresh_curve = False
        self.closing = False
        self.disconnect_pending = False
        self.close_after_mutation = False
        self.worker = Worker(controller, self)
        self.worker.finished_job.connect(self._finish)
        self.worker.finished.connect(self._worker_stopped)
        self._build()
        self.resize(self.settings.value("window/size", QSize(980, 734), type=QSize))
        self._buttons()
        self.worker.start()
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.discover(auto=True)

    def _build(self):
        file_menu = self.menuBar().addMenu("&File")
        self.import_action = file_menu.addAction("Import curve or backup into preview…", self.import_curve)
        self.backup_action = file_menu.addAction("Export controller backup…", self.export_backup)
        self.restore_action = file_menu.addAction("Restore controller backup…", self.restore_backup)
        file_menu.addSeparator()
        file_menu.addAction("Quit", self.close, QKeySequence.StandardKey.Quit)
        options = self.menuBar().addMenu("&Settings")
        self.factor_action = options.addAction("Fan speed factor…", self.set_factor)
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            menu = QMenu(self)
            menu.addAction("Show controller", self.reveal)
            menu.addAction("Quit", self.close)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda reason: self.reveal() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
            tray_option = QAction("Show tray icon", self, checkable=True)
            tray_option.setChecked(self.settings.value("tray", False, type=bool))
            tray_option.toggled.connect(self.toggle_tray)
            options.addAction(tray_option)
            self.tray.setVisible(tray_option.isChecked())
            hide_action = options.addAction("Hide to tray", self.hide)
            hide_action.setEnabled(tray_option.isChecked())
            tray_option.toggled.connect(hide_action.setEnabled)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(22, 14, 22, 14)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Controller", heading=True))
        top.addStretch()
        self.device_box = QComboBox()
        self.device_box.setAccessibleName("Device")
        self.device_box.setPlaceholderText("Select a controller")
        self.device_box.setMinimumContentsLength(18)
        top.addWidget(self.device_box)
        self.scan_button = QPushButton("Rescan")
        self.scan_button.clicked.connect(self.discover)
        top.addWidget(self.scan_button)
        self.connection_button = QPushButton("Connect")
        self.connection_button.clicked.connect(self.toggle_connection)
        top.addWidget(self.connection_button)
        layout.addLayout(top)
        self.connection_label = label("Discovering controllers…")
        layout.addWidget(self.connection_label)
        metrics = QFrame()
        metrics.setFrameShape(QFrame.Shape.StyledPanel)
        grid = QGridLayout(metrics)
        grid.setContentsMargins(15, 10, 15, 10)
        self.values = []
        for i, caption in enumerate(("Temperature", "Fan speed", "PWM duty", "Active profile")):
            grid.addWidget(label(caption), 0, i)
            v = label("—", heading=True)
            self.values.append(v)
            grid.addWidget(v, 1, i)
            grid.setColumnStretch(i, 1)
        self.values[1].setToolTip("Calculated from the controller’s raw speed and the configured speed factor.")
        layout.addWidget(metrics)
        layout.addSpacing(4)
        section = QHBoxLayout()
        section.addWidget(label("Fan curve", heading=True))
        section.addStretch()
        self.tabs = QTabBar()
        self.tabs.setAccessibleName("Profile to view")
        self.tabs.setDrawBase(False)
        for i in range(4):
            self.tabs.addTab(f"Profile {i + 1}")
        self.tabs.currentChanged.connect(self.view_profile)
        section.addWidget(self.tabs)
        layout.addLayout(section)
        self.editor = CurveEditor()
        self.editor.edited.connect(self.edited)
        layout.addWidget(self.editor, 1)
        self.preview_label = label()
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)
        row = QHBoxLayout()
        self.read_button = QPushButton("Read curve")
        self.read_button.clicked.connect(self.read_curve)
        row.addWidget(self.read_button)
        self.activate_button = QPushButton("Activate profile…")
        self.activate_button.clicked.connect(self.activate)
        row.addWidget(self.activate_button)
        row.addStretch()
        self.revert_button = QPushButton("Revert preview")
        self.revert_button.clicked.connect(self.revert)
        row.addWidget(self.revert_button)
        self.apply_button = QPushButton("Apply curve…")
        self.apply_button.clicked.connect(self.apply)
        row.addWidget(self.apply_button)
        layout.addLayout(row)
        self.setCentralWidget(body)
        self.statusBar().showMessage("Starting…")

    def toggle_tray(self, checked):
        self.tray.setVisible(checked)
        self.settings.setValue("tray", checked)

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def confirm(self, title, message):
        box = QMessageBox(QMessageBox.Icon.Question, title, "", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(message)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    @property
    def dirty(self):
        return self.editor.draft is not None and self.editor.draft != self.stored

    def _discard(self):
        return not self.dirty or self.confirm("Discard local edits?", "Discard the unapplied edits to this profile?")

    def _buttons(self):
        idle = self.busy is None and not self.closing
        ready = idle and self.online
        self.connection_button.setText("Disconnect" if self.online else ("Stop reconnecting" if self.reconnecting else "Connect"))
        self.device_box.setEnabled(idle and not self.online and not self.reconnecting)
        cancellable = self.online and self.busy in ("read", "restored read", "export") and not self.disconnect_pending
        self.connection_button.setEnabled(cancellable or (idle and (
            self.online or self.reconnecting or self.device_box.currentData() is not None)))
        self.scan_button.setEnabled(idle and not self.online and not self.reconnecting)
        self.factor_action.setEnabled(idle)
        self.tabs.setEnabled(ready)
        self.editor.setEnabled(idle)
        self.read_button.setEnabled(ready)
        self.import_action.setEnabled(ready and self.fresh_curve)
        self.backup_action.setEnabled(ready)
        self.restore_action.setEnabled(ready)
        self.activate_button.setEnabled(ready and self.active_profile is not None and self.active_profile != self.profile)
        self.revert_button.setEnabled(idle and self.dirty)
        preview = self.editor.draft
        valid = False
        if preview is None:
            message = "Read this profile to edit its curve."
        else:
            try:
                preview.validate()
                valid = True
                message = "Unapplied preview · Dashed line shows stored curve." if self.dirty else "Stored curve"
            except ValueError as exc:
                message = f"Preview cannot be applied · {exc}"
            if self.dirty and self.import_source:
                message += f" · Imported from {self.import_source}"
            if any(point.pwm == 0 for point in preview.points):
                message += " · 0% PWM may stop the fan."
            if not self.fresh_curve:
                message += " · Read again to refresh the stored curve."
        self.preview_label.setText(message)
        self.apply_button.setEnabled(ready and valid and self.dirty and self.fresh_curve)

    def edited(self, _curve):
        self._buttons()

    def _submit(self, name, operation, progress):
        if self.busy is not None or self.closing:
            return False
        self.busy = name
        self._buttons()
        self.statusBar().showMessage(progress)
        self.worker.submit(name, operation)
        return True

    def discover(self, checked=False, *, auto=False):
        self._submit("initial discovery" if auto else "discovery", self.controller.devices, "Scanning devices…")

    def toggle_connection(self):
        if self.online or self.reconnecting:
            if not self._discard():
                return
            self.reconnecting = False
            if self.busy in ("read", "restored read", "export"):
                self.disconnect_pending = True
                self.controller.request_disconnect()
                self._buttons()
                self.statusBar().showMessage("Disconnecting…")
            else:
                self._submit("disconnect", self.controller.disconnect, "Disconnecting…")
        else:
            if self.device is not None:
                if not self._discard():
                    return
                self._reset_curve()
            self._submit("connect", partial(self.controller.connect, self.device_box.currentData()), "Connecting…")

    def _finish(self, name, result, error):
        self.busy = None
        if self.closing:
            return
        if self.disconnect_pending:
            self.disconnect_pending = False
            self._submit("disconnect", self.controller.disconnect, "Disconnecting…")
            return
        if self.close_after_mutation:
            self.close_after_mutation = False
            if error is None:
                self._begin_close()
                return
            # Keep the verification error visible before the user leaves.
            self.setEnabled(True)
        if error is not None:
            self.statusBar().showMessage(error)
            if name in ("connect", "reconnect"):
                self.online = False
                self.next_reconnect = monotonic() + 5
            if name in ("apply", "restore", "read"):
                # A failed verification can leave the actual hardware state unknown.
                self.fresh_curve = False
            if not self.controller.connected and self.online:
                self._lost()
            self.tick()
            return
        if name in ("initial discovery", "discovery"):
            self.device_box.clear()
            for item in result:
                self.device_box.addItem(f"{item.product or 'Controller'} · {item.key}", item.key)
            choice = None
            if self.selector is not None:
                choice = next((item for item in result if self.selector in (item.key, item.serial)), None)
            elif len(result) == 1:
                choice = result[0]
            self.device_box.setCurrentIndex(self.device_box.findData(choice.key) if choice else -1)
            if name == "initial discovery" and (choice or self.selector is not None):
                # The transport resolves ambiguity for an explicitly supplied selector.
                self._submit("connect", partial(self.controller.connect, self.selector or choice.key), "Connecting…")
            else:
                self.statusBar().showMessage("Choose a device to connect." if result else "No matching device found.")
        elif name in ("connect", "reconnect"):
            self.online = True
            self.session += 1
            self.reconnecting = False
            self.device = result
            self.statusBar().showMessage("Connected.")
            self.read_curve()
        elif name == "disconnect":
            self.online = False
            self.session += 1
            self.device = None
            self._reset_curve()
            self.statusBar().showMessage("Disconnected.")
        elif name in ("read", "apply", "restored read"):
            draft = self.editor.draft if name == "read" and self.dirty else result
            self.stored = result
            self.fresh_curve = True
            self.editor.set_curve(result, draft)
            if draft == result:
                self.import_source = None
            self.statusBar().showMessage("Curve read from controller." if name == "read" else
                                         f"Configuration verified. Previous settings saved to {self.controller.last_backup_path}")
        elif name == "activate":
            self.statusBar().showMessage(f"Active profile verified. Previous settings saved to {self.controller.last_backup_path}")
        elif name == "export":
            self.statusBar().showMessage(f"Backup saved to {result}")
        elif name == "restore":
            self._reset_curve()
            self._submit("restored read", partial(self.controller.read_curve, self.profile), "Reading restored curve…")
        self.tick()

    def _reset_curve(self):
        self.stored = None
        self.import_source = None
        self.fresh_curve = False
        self.editor.set_curve(None, None)

    def _lost(self):
        self.online = False
        self.session += 1
        self.fresh_curve = False
        self.reconnecting = bool(self.device and self.device.serial)
        self.next_reconnect = monotonic() + 5
        self.statusBar().showMessage("Connection lost. Local preview retained.")

    def tick(self):
        if self.closing:
            return
        if self.online and not self.controller.connected and not self.disconnect_pending and self.busy != "disconnect":
            self._lost()
        elif self.reconnecting and self.busy is None and monotonic() >= self.next_reconnect:
            self._submit("reconnect", partial(self.controller.connect, self.device.serial), "Looking for the same controller…")
        sample = self.controller.status() if self.online else None
        if sample:
            text = (f"{sample.temperature:.1f} °C", f"{sample.rpm:,} RPM", f"{sample.pwm} %", str(sample.profile + 1))
            self.active_profile = sample.profile
        else:
            text = ("—",) * 4
            self.active_profile = None
        for field, value in zip(self.values, text):
            field.setText(value)
        self.editor.set_operating_point(sample if self.active_profile == self.profile else None)
        source = "Mock simulator" if self.backend == "mock" else f"USB · {self.backend}"
        if self.online:
            state = "Connected · Live telemetry" if sample else "Connected · Telemetry unavailable"
        else:
            state = "Disconnected · Reconnecting" if self.reconnecting else "Disconnected"
        self.connection_label.setText(f"{source}   /   {state}")
        self._buttons()

    def view_profile(self, profile):
        if profile == self.profile:
            return
        if self.busy or not self._discard():
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(self.profile)
            self.tabs.blockSignals(False)
            return
        self.profile = profile
        self._reset_curve()
        if self.online:
            self.read_curve()
        else:
            self._buttons()

    def read_curve(self):
        self._submit("read", partial(self.controller.read_curve, self.profile), "Reading stored curve…")

    def revert(self):
        if self._discard():
            self.editor.set_curve(self.stored, self.stored)
            self.import_source = None
            self._buttons()

    def _same_session(self, session):
        return self.online and self.controller.connected and self.session == session and self.busy is None

    def apply(self):
        if not self.apply_button.isEnabled():
            return
        session = self.session
        profile, curve = self.profile, self.editor.draft
        summary = ", ".join(f"{p.temperature:g} °C → {p.pwm:g}%" for p in curve.points)
        text = f"Write these four points to profile {profile + 1}?\n\n{summary}"
        if self.import_source:
            text += f"\n\nImported from {self.import_source}."
        text += "\n\nLow fan duty can provide insufficient cooling. Monitor temperature after applying."
        if any(p.pwm == 0 for p in curve.points):
            text += " A 0% duty setting may stop the fan."
        if not self.confirm(f"Program profile {profile + 1}?", text):
            return
        if self._same_session(session):
            self._submit("apply", partial(self.controller.program_curve, profile, curve, confirmed=True),
                         "Backing up, programming and verifying…")

    def activate(self):
        session, profile = self.session, self.profile
        text = f"Use the stored curve in profile {profile + 1} for cooling? Monitor temperature after switching."
        if self.dirty:
            text += "\n\nYour local edits are still unapplied."
        if self.stored and any(p.pwm == 0 for p in self.stored.points):
            text += "\n\nThis profile includes 0% PWM, which may stop the fan."
        if self.confirm("Activate stored profile?", text) and self._same_session(session):
            self._submit("activate", partial(self.controller.select_profile, profile, confirmed=True), "Activating stored profile…")

    def set_factor(self):
        value, ok = QInputDialog.getDouble(self, "Fan speed factor", "Raw speed divisor",
                                            self.controller.speed_factor, 0.000001, 1e9, 6)
        if ok:
            self.controller.speed_factor = value
            self.settings.setValue("speed_factor", value)

    def import_curve(self):
        session = self.session
        path, _ = QFileDialog.getOpenFileName(self, "Import preview", "", "JSON (*.json)")
        if not path or not self._same_session(session):
            return
        try:
            data = load_json(Path(path))
            if isinstance(data, dict) and "profiles" in data:
                curve = parse_backup(data)[1][self.profile]
                source = f"{data['source']} backup {Path(path).name}, profile {self.profile + 1}"
            else:
                curve = curve_from_json(data)
                source = Path(path).name
                if data.get("backend") == "mock":
                    source = f"synthetic mock curve {source}"
        except (OSError, ValueError, TypeError) as exc:
            self.statusBar().showMessage(f"Import failed · {exc}")
            return
        if self._discard() and self._same_session(session):
            self.import_source = source
            self.editor.set_curve(self.stored, curve)
            self._buttons()
            self.statusBar().showMessage("Imported into local preview.")

    def export_backup(self):
        session = self.session
        path, _ = QFileDialog.getSaveFileName(self, "Export controller backup", "fan-backup.json", "JSON (*.json)")
        if path and self._same_session(session):
            def backup():
                save_json(Path(path), self.controller.backup())
                return path
            self._submit("export", backup, "Reading four profiles for backup…")

    def restore_backup(self):
        session = self.session
        path, _ = QFileDialog.getOpenFileName(self, "Restore controller backup", "", "JSON (*.json)")
        if not path or not self._same_session(session):
            return
        try:
            data = load_json(Path(path))
            active, curves = self.controller.validate_restore(data)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            self.statusBar().showMessage(f"Restore failed · {exc}")
            return
        text = (f"Restore all four profiles from {path} and activate profile {active + 1}?\n\n"
                "This changes hardware cooling. Check the curves for sufficient fan duty and monitor temperature after restoring.")
        zero_profiles = [str(i + 1) for i, curve in enumerate(curves) if any(p.pwm == 0 for p in curve.points)]
        if zero_profiles:
            text += f"\n\nProfiles with 0% PWM ({', '.join(zero_profiles)}) may stop the fan."
        if self._discard() and self.confirm("Restore controller configuration?", text) and self._same_session(session):
            self._submit("restore", partial(self.controller.restore, data, confirmed=True), "Restoring and verifying profiles…")

    def shutdown(self):
        if not self.closing:
            self._begin_close()
        self.worker.wait()

    def _worker_stopped(self):
        if self.closing:
            self.close()

    def closeEvent(self, event):
        if self.closing and not self.worker.isRunning():
            event.accept()
            return
        event.ignore()
        if self.closing or self.close_after_mutation or not self._discard():
            return
        if self.busy in ("apply", "activate", "restore"):
            self.close_after_mutation = True
            self.setEnabled(False)
            self.statusBar().showMessage("Waiting for configuration verification before closing…")
            return
        self._begin_close()

    def _begin_close(self):
        self.closing = True
        self.timer.stop()
        if self.busy in ("read", "restored read", "export"):
            self.controller.request_disconnect()
        self.settings.setValue("window/size", self.size())
        self.settings.sync()
        self.setEnabled(False)
        self.statusBar().showMessage("Closing connection…")
        self.worker.stop()
