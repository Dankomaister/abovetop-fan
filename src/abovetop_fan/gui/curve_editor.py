# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later

"""QtCharts view of the stored curve, local preview and live operating point."""

from PySide6.QtCharts import QChart, QChartView, QLineSeries, QScatterSeries, QValueAxis
from PySide6.QtCore import QEvent, QMargins, QPointF, Qt, Signal
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import QDoubleSpinBox, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..models import Curve, Point


class CurveChart(QChartView):
    moved = Signal(int, float, float)

    def __init__(self):
        chart = QChart()
        super().__init__(chart)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setMouseTracking(True)
        self.setAccessibleName("Fan curve graph")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(270, 200)
        chart.setMargins(QMargins(3, 3, 3, 3))
        chart.setBackgroundRoundness(0)
        chart.legend().hide()
        self.x_axis, self.y_axis = QValueAxis(), QValueAxis()
        for axis, title, alignment in (
            (self.x_axis, "Controller temperature (°C)", Qt.AlignmentFlag.AlignBottom),
            (self.y_axis, "PWM duty (%)", Qt.AlignmentFlag.AlignLeft),
        ):
            axis.setRange(20 if axis is self.x_axis else 0, 100)
            axis.setTickCount(5 if axis is self.x_axis else 6)
            axis.setLabelFormat("%.0f")
            axis.setTitleText(title)
            chart.addAxis(axis, alignment)
        self.stored_line = QLineSeries()
        self.line = QLineSeries()
        self.handles = QScatterSeries()
        self.live = QScatterSeries()
        self.handles.setMarkerSize(11)
        self.live.setMarkerShape(QScatterSeries.MarkerShape.MarkerShapeRectangle)
        self.live.setMarkerSize(10)
        for series in (self.stored_line, self.line, self.handles, self.live):
            chart.addSeries(series)
            series.attachAxis(self.x_axis)
            series.attachAxis(self.y_axis)
        self.drag_index = None
        self.last_handle = None
        self.setToolTip("Drag a round point to edit the local preview. The square marks live telemetry.")
        self.apply_palette()

    def apply_palette(self):
        palette = self.palette()
        base = palette.color(QPalette.ColorRole.Base)
        text = palette.color(QPalette.ColorRole.Text)
        accent = palette.color(QPalette.ColorRole.Highlight)
        grid = palette.color(QPalette.ColorRole.Mid)
        self.chart().setBackgroundBrush(base)
        for axis in (self.x_axis, self.y_axis):
            axis.setLabelsColor(text)
            axis.setTitleBrush(text)
            axis.setGridLinePen(QPen(grid, 1, Qt.PenStyle.DotLine))
            axis.setLinePen(QPen(grid))
        self.line.setPen(QPen(accent, 2.5))
        self.stored_line.setPen(QPen(text, 1.5, Qt.PenStyle.DashLine))
        self.handles.setColor(accent)
        self.handles.setBorderColor(base)
        self.live.setColor(text)
        self.live.setBorderColor(base)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "live"):
            self.apply_palette()

    def _chart_position(self, event):
        scene = self.mapToScene(event.position().toPoint())
        return self.chart().mapFromScene(scene)

    def _near_point(self, pos):
        distances = []
        for index, value in enumerate(self.handles.points()):
            point = self.chart().mapToPosition(value, self.handles)
            distances.append(((point - pos).manhattanLength(), index))
        if not distances or min(distances)[0] > 15:
            return None
        # Identical coordinates occur on the hardware. Cycle coincident handles.
        nearest = min(distances)[0]
        candidates = [i for distance, i in distances if distance <= nearest + 0.01]
        if self.last_handle in candidates:
            return candidates[(candidates.index(self.last_handle) + 1) % len(candidates)]
        return candidates[0]

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_index = self._near_point(self._chart_position(event))
            if self.drag_index is not None:
                self.last_handle = self.drag_index
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = self._chart_position(event)
        if self.drag_index is not None:
            value = self.chart().mapToValue(pos, self.handles)
            temperature = round(min(self.x_axis.max(), max(self.x_axis.min(), value.x())), 1)
            pwm = round(min(100.0, max(0.0, value.y())), 1)
            self.moved.emit(self.drag_index, temperature, pwm)
            event.accept()
            return
        cursor = Qt.CursorShape.OpenHandCursor if self._near_point(pos) is not None else Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(cursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.drag_index is not None and event.button() == Qt.MouseButton.LeftButton:
            self.drag_index = None
            self.viewport().unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class NumberBox(QDoubleSpinBox):
    def textFromValue(self, value):
        # Keep small differences visible without filling each field with zeroes.
        return super().textFromValue(value).rstrip("0").rstrip(self.locale().decimalPoint())


class CurveEditor(QWidget):
    edited = Signal(object)

    def __init__(self):
        super().__init__()
        self.stored = None
        self.draft = None
        self._syncing = False
        self.chart = CurveChart()
        self.chart.moved.connect(self.drag_point)
        self.fields = []
        self.table = QWidget()
        grid = QGridLayout(self.table)
        grid.setContentsMargins(0, 0, 0, 0)
        for col, title in enumerate(("Point", "Temperature", "PWM")):
            grid.addWidget(QLabel(title), 0, col)
        for i in range(4):
            grid.addWidget(QLabel(str(i + 1)), i + 1, 0)
            row = []
            for axis, suffix in enumerate((" °C", " %")):
                box = NumberBox()
                box.setDecimals(5)
                box.setRange(20 if axis == 0 else 0, 100)
                box.setSuffix(suffix)
                box.setSingleStep(0.5)
                box.setKeyboardTracking(False)
                kind = "temperature" if axis == 0 else "PWM"
                box.setAccessibleName(f"Point {i + 1} {kind}")
                box.valueChanged.connect(lambda value, n=i, a=axis: self.edit_value(n, a, value))
                grid.addWidget(box, i + 1, axis + 1)
                row.append(box)
            self.fields.append(row)
        content = QGridLayout(self)
        content.setContentsMargins(0, 0, 0, 0)
        content.setHorizontalSpacing(18)
        content.addWidget(self.chart, 0, 0)
        sidebar = QVBoxLayout()
        sidebar.addWidget(self.table)
        sidebar.addStretch()
        content.addLayout(sidebar, 0, 1)
        content.setColumnStretch(0, 1)
        self.set_curve(None, None)

    def set_curve(self, stored, draft):
        self.stored, self.draft = stored, draft
        self.chart.drag_index = None
        self.table.setEnabled(draft is not None)
        self._refresh()

    @staticmethod
    def _coordinates(curve):
        return [QPointF(p.temperature, p.pwm) for p in curve.points] if curve else []

    def _line_points(self, points):
        if not points:
            return []
        axis = self.chart.x_axis
        line = points.copy()
        if points[0].x() > axis.min():
            line.insert(0, QPointF(axis.min(), points[0].y()))
        if points[-1].x() < axis.max():
            line.append(QPointF(axis.max(), points[-1].y()))
        return line

    def _refresh(self):
        self._syncing = True
        try:
            for i, row in enumerate(self.fields):
                for axis, box in enumerate(row):
                    if self.draft:
                        p = self.draft.points[i]
                        box.setValue(p.temperature if axis == 0 else p.pwm)
                    else:
                        box.clear()
            points = self._coordinates(self.draft)
            self.chart.handles.replace(points)
            self.chart.line.replace(self._line_points(points))
            stored = self._coordinates(self.stored) if self.draft != self.stored else []
            self.chart.stored_line.replace(self._line_points(stored))
        finally:
            self._syncing = False

    def set_operating_point(self, telemetry):
        points = [] if telemetry is None else [QPointF(telemetry.temperature, telemetry.pwm)]
        if points != self.chart.live.points():
            self.chart.live.replace(points)

    def edit_value(self, index, axis, value):
        if self._syncing or self.draft is None:
            return
        point = self.draft.points[index]
        self.drag_point(index, value if axis == 0 else point.temperature, point.pwm if axis == 0 else value)

    def drag_point(self, index, temperature, pwm):
        if self.draft is None:
            return
        points = list(self.draft.points)
        points[index] = Point(temperature, pwm)
        self.draft = Curve(tuple(points))
        self._refresh()
        self.edited.emit(self.draft)
