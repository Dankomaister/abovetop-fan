# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Qt frontend is loaded only when the GUI is requested."""


def run_gui(backend="hidapi", selector=None, speed_factor=None):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from ..config import read_speed_factor
    from ..controller import Controller
    from ..transport import make_transport
    from .main_window import MainWindow

    app = QApplication.instance() or QApplication(["abovetop-fan"])
    app.setApplicationName("Abovetop Fan Controller")
    app.setDesktopFileName("abovetop-fan")
    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "abovetop-fan", "gui")
    if speed_factor is not None:
        factor = speed_factor
    elif settings.contains("speed_factor"):
        factor = settings.value("speed_factor", type=float)
    else:
        factor = read_speed_factor()
    controller = Controller(make_transport(backend), speed_factor=factor)
    window = MainWindow(controller, backend, selector, settings)
    app.aboutToQuit.connect(window.shutdown)
    window.show()
    try:
        return app.exec()
    finally:
        window.shutdown()
