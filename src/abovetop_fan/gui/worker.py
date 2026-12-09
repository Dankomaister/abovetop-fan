# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

from queue import Queue

from PySide6.QtCore import QThread, Signal


class Worker(QThread):
    """Serializes device operations outside the Qt event loop."""

    finished_job = Signal(str, object, object)

    def __init__(self, controller, parent):
        super().__init__(parent)
        self.jobs = Queue()
        self.controller = controller

    def submit(self, name, operation):
        self.jobs.put((name, operation))

    def stop(self):
        self.jobs.put(None)

    def run(self):
        try:
            while (job := self.jobs.get()) is not None:
                name, operation = job
                try:
                    result = operation()
                except Exception as exc:
                    self.finished_job.emit(name, None, str(exc) or type(exc).__name__)
                else:
                    self.finished_job.emit(name, result, None)
        finally:
            self.controller.disconnect()
