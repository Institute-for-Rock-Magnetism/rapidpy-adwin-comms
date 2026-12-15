from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if sys.platform == "win32":
    ctypes.windll.kernel32.SetErrorMode(0x8003)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

# Source checkout: the shared backend and sibling modules sit next to this repository.
sys.path[:0] = [str(p) for p in Path(__file__).resolve().parents[1:3]]

from adwin_comms import app as comms
from rapidpy_common.dense_plot import DensePlot, DenseSeries, nearest_sample, waveform_curve


class DensePlotTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def dispose(self, widget):
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def waveform(self):
        plot = pg.PlotWidget()
        self.addCleanup(self.dispose, plot)
        plot.resize(640, 320)
        plot.setLabel("bottom", "Time", units="s")
        plot.setLabel("left", "Voltage", units="V")
        renderer = DensePlot(plot)
        times = np.linspace(0, 10, 10_001)
        data = DenseSeries(times, np.sin(times * 40) * (1 + times / 10))
        renderer.set_series([(waveform_curve(plot), data)])
        plot.show()
        renderer.fit()
        self.app.processEvents()
        return plot, renderer, data

    def point(self, plot, axis=None, x=0.5, y=0.5):
        item = plot.getViewBox() if axis is None else plot.getAxis(axis)
        rect = item.sceneBoundingRect()
        return plot.mapFromScene(rect.left() + x * rect.width(), rect.top() + y * rect.height())

    def wheel(self, plot, pos, delta=120, modifiers=QtCore.Qt.KeyboardModifier.NoModifier):
        viewport = plot.viewport()
        event = QtGui.QWheelEvent(
            QtCore.QPointF(pos), QtCore.QPointF(viewport.mapToGlobal(pos)),
            QtCore.QPoint(), QtCore.QPoint(0, delta), QtCore.Qt.MouseButton.NoButton,
            modifiers, QtCore.Qt.ScrollPhase.NoScrollPhase, False,
        )
        QtWidgets.QApplication.sendEvent(viewport, event)

    def drag(self, plot, start, end, button=QtCore.Qt.MouseButton.LeftButton,
             modifiers=QtCore.Qt.KeyboardModifier.NoModifier):
        viewport = plot.viewport()
        QtTest.QTest.mousePress(viewport, button, modifiers, pos=start)
        QtTest.QTest.mouseMove(viewport, end)
        QtTest.QTest.mouseRelease(viewport, button, modifiers, pos=end)

    def test_wheel_axes_anchor_and_manual_y_without_resampling(self):
        plot, renderer, data = self.waveform()
        view = renderer.view
        initial_x, initial_y = view.viewRange()
        ctrl = QtCore.Qt.KeyboardModifier.ControlModifier
        bottom = self.point(plot, "bottom", x=0.3, y=0.9)
        anchor = view.mapSceneToView(plot.mapToScene(bottom))
        self.wheel(plot, bottom, modifiers=ctrl)
        x, y = view.viewRange()
        np.testing.assert_allclose(x, anchor.x() + (np.array(initial_x) - anchor.x()) / 1.2)
        self.assertEqual(y, initial_y)
        self.app.processEvents()
        x, y = view.viewRange()

        with patch.object(data, "visible", wraps=data.visible) as visible:
            left = self.point(plot, "left", x=0.1, y=0.4)
            anchor = view.mapSceneToView(plot.mapToScene(left))
            self.wheel(plot, left)
            self.app.processEvents()
            self.assertFalse(renderer.auto_y)
            self.assertEqual(view.viewRange()[0], x)
            np.testing.assert_allclose(view.viewRange()[1], anchor.y() + (np.array(y) - anchor.y()) / 1.2)
            visible.assert_not_called()

            renderer.fit()
            self.app.processEvents()
            x, y = view.viewRange()
            visible.reset_mock()
            center = self.point(plot, x=0.55, y=0.3)
            anchor = view.mapSceneToView(plot.mapToScene(center))
            self.wheel(plot, center, modifiers=ctrl)
            self.app.processEvents()
            self.assertFalse(renderer.auto_y)
            self.assertEqual(view.viewRange()[0], x)
            np.testing.assert_allclose(view.viewRange()[1], anchor.y() + (np.array(y) - anchor.y()) / 1.2)
            visible.assert_not_called()
        manual_y = view.viewRange()[1]
        self.wheel(plot, self.point(plot))
        self.app.processEvents()
        self.assertEqual(view.viewRange()[1], manual_y)

    def test_axis_plot_and_keyboard_pan(self):
        plot, renderer, _ = self.waveform()
        view = renderer.view
        keys = QtCore.Qt.Key
        self.wheel(plot, self.point(plot))
        self.app.processEvents()
        x, y = view.viewRange()
        move = QtCore.QPoint(25, 15)
        plot_start = self.point(plot)
        self.drag(plot, plot_start, plot_start + move, QtCore.Qt.MouseButton.MiddleButton)
        self.app.processEvents()
        self.assertTrue(renderer.auto_y)
        self.assertLess(view.viewRange()[0][0], x[0])
        x, y = view.viewRange()

        left = self.point(plot, "left", x=0.1)
        self.drag(plot, left, left + move)
        self.assertFalse(renderer.auto_y)
        self.assertEqual(view.viewRange()[0], x)
        self.assertGreater(view.viewRange()[1][0], y[0])
        x, y = view.viewRange()

        bottom = self.point(plot, "bottom", y=0.8)
        self.drag(plot, bottom, bottom - move)
        self.assertGreater(view.viewRange()[0][0], x[0])
        self.assertEqual(view.viewRange()[1], y)
        x, y = view.viewRange()

        plot_start = self.point(plot)
        self.drag(plot, plot_start, plot_start + move)
        self.assertLess(view.viewRange()[0][0], x[0])
        self.assertGreater(view.viewRange()[1][0], y[0])
        x, y = view.viewRange()

        self.assertTrue(plot.hasFocus())
        QtTest.QTest.keyClick(plot, keys.Key_Right)
        np.testing.assert_allclose(view.viewRange()[0], np.array(x) + 0.1 * (x[1] - x[0]))
        QtTest.QTest.keyClick(plot, keys.Key_Left)
        np.testing.assert_allclose(view.viewRange()[0], x)
        QtTest.QTest.keyClick(plot, keys.Key_Up)
        np.testing.assert_allclose(view.viewRange()[1], np.array(y) + 0.1 * (y[1] - y[0]))
        QtTest.QTest.keyClick(plot, keys.Key_Down)
        np.testing.assert_allclose(view.viewRange()[1], y)
        QtTest.QTest.keyClick(plot, keys.Key_Plus)
        self.assertLess(np.ptp(view.viewRange()[0]), np.ptp(x))
        QtTest.QTest.keyClick(plot, keys.Key_Minus)
        np.testing.assert_allclose(view.viewRange()[0], x)
        QtTest.QTest.keyClick(plot, keys.Key_F)
        np.testing.assert_allclose(view.viewRange()[0], renderer.x_bounds())
        self.assertTrue(renderer.auto_y)

    def test_box_zoom_tiny_cancel_and_reset(self):
        plot, renderer, _ = self.waveform()
        view = renderer.view
        viewport = plot.viewport()
        right = QtCore.Qt.MouseButton.RightButton
        left = QtCore.Qt.MouseButton.LeftButton
        shift = QtCore.Qt.KeyboardModifier.ShiftModifier
        no_modifiers = QtCore.Qt.KeyboardModifier.NoModifier
        self.assertFalse(view.menuEnabled())
        self.assertFalse(plot.getPlotItem().menuEnabled())
        full = view.viewRange()
        start = self.point(plot, x=0.25, y=0.2)
        end = self.point(plot, x=0.78, y=0.7)
        self.drag(plot, start, start + QtCore.QPoint(3, 20), right)
        self.assertEqual(view.viewRange(), full)
        self.assertTrue(renderer.auto_y)

        QtTest.QTest.mousePress(viewport, right, pos=start)
        QtTest.QTest.mouseMove(viewport, end)
        self.assertTrue(view.rbScaleBox.isVisible())
        QtTest.QTest.keyClick(plot, QtCore.Qt.Key.Key_Escape)
        self.assertFalse(view.rbScaleBox.isVisible())
        QtTest.QTest.mouseRelease(viewport, right, pos=end)
        self.assertEqual(view.viewRange(), full)

        for button, modifiers in ((right, no_modifiers), (left, shift)):
            with self.subTest(button=button):
                start = self.point(plot, x=0.75, y=0.68)
                end = self.point(plot, x=0.23, y=0.21)
                a, b = (view.mapSceneToView(plot.mapToScene(p)) for p in (start, end))
                self.drag(plot, start, end, button, modifiers)
                self.app.processEvents()
                np.testing.assert_allclose(view.viewRange(), [[b.x(), a.x()], [a.y(), b.y()]])
                self.assertFalse(renderer.auto_y)
                self.assertFalse(view.rbScaleBox.isVisible())
                if button == right:
                    QtTest.QTest.mouseDClick(viewport, left, pos=self.point(plot))
                else:
                    QtTest.QTest.keyClick(plot, QtCore.Qt.Key.Key_Home)
                np.testing.assert_allclose(view.viewRange(), full)
                self.assertTrue(renderer.auto_y)

    def test_zoom_limits(self):
        plot, renderer, _ = self.waveform()
        view = renderer.view
        self.wheel(plot, self.point(plot), delta=-3600)
        self.assertAlmostEqual(np.ptp(view.viewRange()[0]), 10.5)
        self.wheel(plot, self.point(plot), delta=9600)
        self.assertAlmostEqual(np.ptp(view.viewRange()[0]), 0.004)
        ctrl = QtCore.Qt.KeyboardModifier.ControlModifier
        self.wheel(plot, self.point(plot), delta=9600, modifiers=ctrl)
        self.assertAlmostEqual(np.ptp(view.viewRange()[1]), 0.001)
        limited = view.viewRange()
        self.wheel(plot, self.point(plot, x=0.2, y=0.2))
        self.wheel(plot, self.point(plot, x=0.2, y=0.2), modifiers=ctrl)
        np.testing.assert_allclose(view.viewRange(), limited, rtol=0, atol=1e-12)

    def test_peak_envelope_and_partial_blocks(self):
        times = np.arange(100_003, dtype=float)
        values = np.sin(times * 0.33)
        values[[11, 12, 67157, -2]] = [-12, 17, -23, 27]
        data = DenseSeries(times, values)
        for low, high in ((0, 100002), (11, 99001), (13, 100001), (410, 1000)):
            with self.subTest(low=low, high=high):
                x, y = data.visible(low, high, 160)
                self.assertLessEqual(len(x), 160)
                self.assertTrue(np.all(np.diff(x) >= 0))
                np.testing.assert_array_equal(y, values[x.astype(int)])
                inside = y[(x >= low) & (x <= high)]
                expected = values[low:high + 1]
                self.assertEqual((inside.min(), inside.max()), (expected.min(), expected.max()))

    def test_nearest_sample(self):
        times = np.array([0, 2, 5, 9], dtype=float)
        self.assertIsNone(nearest_sample([], 0))
        for target, index in ((-1, 0), (1, 0), (3.51, 2), (9, 3), (999, 3)):
            self.assertEqual(nearest_sample(times, target), index)

    def test_curve_gets_only_pixel_bounded_data_and_exact_samples_when_zoomed(self):
        plot = pg.PlotWidget()
        self.addCleanup(self.dispose, plot)
        plot.resize(640, 320)
        plot.show()
        self.app.processEvents()
        curve = waveform_curve(plot, pen=pg.mkPen("r"))
        renderer = DensePlot(plot, auto_y=True)
        times = np.arange(3_000_000, dtype=float) / 50_000
        values = np.sin(times * 123)
        values[0], values[-1] = -7, 8
        renderer.set_series([(curve, DenseSeries(times, values))])
        renderer.fit()
        self.assertLessEqual(len(curve.xData), 2 * int(renderer.view.width()))
        self.assertEqual((curve.yData.min(), curve.yData.max()), (-7, 8))
        self.assertTrue(curve.opts["clipToView"])
        self.assertTrue(curve.opts["skipFiniteCheck"])
        self.assertFalse(curve.opts["antialias"])
        self.assertEqual(curve.opts["connect"], "all")
        plot.setXRange(times[100_015], times[100_050], padding=0)
        self.app.processEvents()
        np.testing.assert_array_equal(curve.xData, times[100_014:100_052])
        self.assertLess(renderer.view.viewRange()[1][1], 1.2)

    def test_tester_capture_navigation_and_clear(self):
        with tempfile.TemporaryDirectory() as directory, (
            patch.object(comms, "CONFIG_PATH", Path(directory) / "tester.json")
        ), patch.object(comms.AdwinCommsApp, "_try_init_dll", new=lambda self: None):
            window = comms.AdwinCommsApp()
            try:
                window.show()
                times = np.arange(110_001, dtype=float) * 0.00002
                drive = np.cos(times * 2 * np.pi * 100)
                adc = drive / 2
                count = len(times)
                capture = comms.AdwinDenseCaptureResult(
                    times, drive, adc, count, count, 0, count, 0.00002, 500, 0, count,
                )
                window._on_capture_ready(capture)
                deadline = time.monotonic() + 3
                while not window._dense_plot.series and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.005)
                self.assertIs(window._capture, capture)
                self.assertEqual(window._dense_plot.x_bounds(), (times[0], times[-1]))
                view = window._dense_plot.view
                window._overview_region.setRegion((0.3, 0.7))
                self.app.processEvents()
                np.testing.assert_allclose(view.viewRange()[0], (0.3, 0.7))
                sample = 25003
                scene = view.mapViewToScene(QtCore.QPointF(times[sample] + 0.000003, 0))
                window._on_plot_hover((scene,))
                self.assertEqual(window._cursor_time, times[sample])
                self.assertIn(f"ADC {adc[sample]:+.4f} V", window._plot_readout.text())
                window._btn_periods.click()
                np.testing.assert_allclose(view.viewRange()[0], times[sample] + np.array([-0.025, 0.025]))
                window._btn_fit_plot.click()
                np.testing.assert_allclose(window._overview_region.getRegion(), (times[0], times[-1]))

                plot = window._plot
                self.drag(plot, self.point(plot, x=0.25, y=0.25), self.point(plot, x=0.75, y=0.75),
                          QtCore.Qt.MouseButton.RightButton)
                np.testing.assert_allclose(view.viewRange()[0], (0.55, 1.65), atol=0.02)
                self.assertFalse(window._dense_plot.auto_y)
                self.wheel(plot, self.point(plot))
                np.testing.assert_allclose(window._overview_region.getRegion(), view.viewRange()[0])
                window._btn_fit_plot.click()
                self.assertTrue(window._dense_plot.auto_y)
                self.wheel(plot, self.point(plot), delta=-120)
                np.testing.assert_allclose(window._overview_region.getRegion(), view.viewRange()[0])

                window._clear_plot()
                self.assertIsNone(window._capture)
                self.assertFalse(window._overview_region.isVisible())
                self.assertIsNone(window._curve_dac.xData)
            finally:
                self.dispose(window)


if __name__ == "__main__":
    unittest.main()
