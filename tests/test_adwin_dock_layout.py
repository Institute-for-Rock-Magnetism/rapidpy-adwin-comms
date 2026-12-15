"""Offscreen tests of the ADwin tester workspace, without a hardware controller."""

from itertools import permutations
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys

# Source checkout: the shared backend and sibling modules sit next to this repository.
sys.path[:0] = [str(p) for p in Path(__file__).resolve().parents[1:3]]

from adwin_comms import app as comms
from PySide6.QtTest import QTest
from rapidpy_common.relay_wiring import RelayWiring, save_relay_wiring

QtCore, QtGui, QtWidgets = comms.QtCore, comms.QtGui, comms.QtWidgets


class AdwinCardLayoutTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        original_font = self.app.font()
        font_path = Path("C:/Windows/Fonts/segoeui.ttf")
        if font_path.exists():
            font_id = QtGui.QFontDatabase.addApplicationFont(str(font_path))
            self.addCleanup(QtGui.QFontDatabase.removeApplicationFont, font_id)
        self.app.setFont(QtGui.QFont("Segoe UI", 10))
        self.addCleanup(self.app.setFont, original_font)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config_path = Path(directory.name) / "tester.json"
        for patcher in (
            patch.dict(os.environ, RAPID_STATION_DATA_DIR=directory.name),
            patch.object(comms, "CONFIG_PATH", self.config_path),
            patch.object(comms.AdwinCommsApp, "_try_init_dll", new=lambda self: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_window(self):
        window = comms.AdwinCommsApp()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        self.app.processEvents()
        return window

    def assert_default_layout(self, window):
        workspace = window._workspace
        self.assertEqual(workspace.slots, {"left": ["controls", "console"], "right": ["plot"]})
        self.assertFalse(workspace.side_collapsed)
        self.assertFalse(any(workspace.collapsed.values()))
        self.assertTrue(all(card.isVisible() for card in workspace.cards.values()))
        left, bottom, right = (workspace.cards[key].geometry() for key in ("controls", "console", "plot"))
        self.assertEqual(left.left(), bottom.left())
        self.assertEqual(left.width(), bottom.width())
        self.assertLess(left.bottom(), bottom.top())
        self.assertLess(left.right(), right.left())
        self.assertEqual(right.top(), left.top())
        self.assertEqual(right.bottom(), bottom.bottom())

    def test_default_cards_have_only_collapse_controls(self):
        window = self.make_window()
        self.assert_default_layout(window)
        self.assertFalse(window.findChildren(QtWidgets.QDockWidget))
        for key, card in window._workspace.cards.items():
            self.assertFalse(card.isWindow())
            buttons = card.header.findChildren(QtWidgets.QAbstractButton)
            self.assertCountEqual(buttons, [card.header.side, card.header.toggle])
            self.assertEqual(card.header.side.isVisible(), key == "controls")
            self.assertEqual(card.header.cursor().shape(), QtCore.Qt.OpenHandCursor)
        self.assertIsNone(window._workspace.cards["plot"].graphicsEffect())

    def test_move_above_below_and_swap(self):
        window = self.make_window()
        workspace = window._workspace
        workspace.move_card("console", "right", 1)
        self.assertEqual(workspace.slots, {"left": ["controls"], "right": ["plot", "console"]})
        self.assertLess(workspace.cards["plot"].geometry().bottom(), workspace.cards["console"].y())
        workspace.move_card("plot", "left", 0)
        self.assertEqual(workspace.slots, {"left": ["plot", "controls"], "right": ["console"]})
        workspace.move_card("controls", "right", 0, swap=True)
        self.assertEqual(workspace.slots, {"left": ["plot", "console"], "right": ["controls"]})
        workspace.move_card("controls", "left", 0, swap=True)
        self.assert_default_layout(window)

    def test_sample_readout_does_not_relayout_the_plot(self):
        window = self.make_window()
        requests = []

        class LayoutFilter(QtCore.QObject):
            def eventFilter(self, watched, event):
                if event.type() == QtCore.QEvent.LayoutRequest:
                    requests.append(watched)
                return False

        watcher = LayoutFilter(window)
        self.app.processEvents()
        for widget in (window._plot.parentWidget(), window._workspace.cards["plot"], window._workspace):
            widget.installEventFilter(watcher)
        for sample in range(10):
            window._plot_readout.setText(f"Sample {sample}  ADC +0.1234 V")
            self.app.processEvents()
        self.assertEqual(requests, [])

    def test_escape_restores_temporarily_revealed_column(self):
        window = self.make_window()
        workspace = window._workspace
        workspace.collapse_side(True)
        header = workspace.cards["plot"].header
        QTest.mousePress(header, QtCore.Qt.LeftButton, pos=header.rect().center())
        QTest.mouseMove(header, QtCore.QPoint(30, 90))
        self.assertFalse(workspace.side_collapsed)
        self.assertIn(("left", 0, True), workspace.overlay.targets)
        QTest.keyClick(header, QtCore.Qt.Key_Escape)
        QTest.mouseRelease(header, QtCore.Qt.LeftButton)
        self.assertTrue(workspace.side_collapsed)
        self.assertFalse(workspace.overlay.isVisible())

    def test_header_drag_and_escape(self):
        window = self.make_window()
        workspace = window._workspace
        header = workspace.cards["console"].header
        plot = workspace.cards["plot"].geometry()
        target = header.mapFrom(workspace, QtCore.QPoint(plot.center().x(), plot.bottom() - 20))
        for cancel in (True, False):
            QTest.mousePress(header, QtCore.Qt.LeftButton, pos=header.rect().center())
            QTest.mouseMove(header, target)
            self.assertTrue(workspace.overlay.isVisible())
            self.assertEqual(workspace.overlay.active, ("right", 1, False))
            self.assertEqual(header.cursor().shape(), QtCore.Qt.ClosedHandCursor)
            if cancel:
                QTest.keyClick(header, QtCore.Qt.Key_Escape)
                self.assertFalse(workspace.overlay.isVisible())
            QTest.mouseRelease(header, QtCore.Qt.LeftButton, pos=target)
            self.assertFalse(workspace.overlay.isVisible())
            self.assertEqual(header.cursor().shape(), QtCore.Qt.OpenHandCursor)
            if cancel:
                self.assert_default_layout(window)
        self.assertEqual(workspace.slots["right"], ["plot", "console"])

    def test_split_keyboard_mouse_limits_and_home(self):
        window = self.make_window()
        window.resize(1280, 800)
        self.app.processEvents()
        workspace = window._workspace
        for name, key, delta in (("columns", QtCore.Qt.Key_Right, 16),
                                 ("left", QtCore.Qt.Key_Up, -16),
                                 ("right", QtCore.Qt.Key_Up, -16)):
            if name == "right":
                workspace.move_card("console", "right", 1)
            handle = workspace.dividers[name]
            self.assertTrue(handle.isVisible())
            self.assertTrue(handle.focusPolicy() & QtCore.Qt.TabFocus)
            handle.setFocus()
            initial = handle.value()
            QTest.keyClick(handle, key)
            self.assertEqual(handle.value(), initial + delta)
            self.assertEqual(handle.x() if name == "columns" else handle.y(), handle.value())
            handle.setValue(0)
            self.assertGreater(handle.value(), 0)
            handle.setValue(handle.extent)
            self.assertLess(handle.value(), handle.extent)
            QTest.keyClick(handle, QtCore.Qt.Key_Home)
            self.assertEqual(handle.value(), initial)
        handle = workspace.dividers["columns"]
        previous = handle.value()
        center = handle.rect().center()
        QTest.mousePress(handle, QtCore.Qt.LeftButton, pos=center)
        QTest.mouseMove(handle, center + QtCore.QPoint(23, 0))
        QTest.mouseRelease(handle, QtCore.Qt.LeftButton, pos=center)
        self.assertEqual(handle.value(), previous + 23)

    def test_collapse_cards_overview_and_column_preserves_split(self):
        window = self.make_window()
        workspace = window._workspace
        sizes = {key: card.geometry() for key, card in workspace.cards.items()}
        for key in ("console", "controls"):
            card = workspace.cards[key]
            card.header.toggle.click()
            self.assertTrue(card.header.isVisible())
            self.assertTrue(card.body.isHidden())
            self.assertLessEqual(card.height(), card.header.height() + 2)
            self.assertTrue(workspace.dividers["left"].isHidden())
            card.header.toggle.click()
            self.assertTrue(card.body.isVisible())
        for visible in (False, True):
            workspace.cards["plot"].header.toggle.click()
            self.assertEqual(window._overview.isVisible(), visible)
            self.assertTrue(window._plot.isVisible())
        workspace.cards["controls"].header.side.click()
        self.assertTrue(workspace.expand.isVisible())
        self.assertTrue(workspace.dividers["columns"].isHidden())
        self.assertFalse(workspace.cards["controls"].isVisible())
        self.assertFalse(workspace.cards["console"].isVisible())
        self.assertGreater(workspace.cards["plot"].width(), sizes["plot"].width())
        workspace.expand.click()
        self.assertEqual({key: card.geometry() for key, card in workspace.cards.items()}, sizes)

    def test_close_and_reopen_restores_slots_splits_collapses_and_tabs(self):
        window = self.make_window()
        window.move(20, 24)
        window.resize(744, 560)
        workspace = window._workspace
        workspace.move_card("console", "right", 1)
        workspace.set_split("columns", .48)
        workspace.set_split("right", .53)
        workspace.toggle("controls")
        workspace.toggle("plot")
        workspace.collapse_side(True)
        window.show_control_tab("sine")
        window._diag_tabs.setCurrentIndex(1)
        self.app.processEvents()
        geometry = window.geometry()
        state = workspace.snapshot()
        sizes = [card.geometry() for card in workspace.cards.values() if card.isVisible()]
        self.assertTrue(window.close())
        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn("dock_state", saved)
        self.assertEqual(saved["layout"]["version"], comms.LAYOUT_VERSION)
        reopened = self.make_window()
        self.assertEqual(reopened.geometry(), geometry)
        self.assertEqual(reopened._workspace.snapshot(), state)
        self.assertEqual([card.geometry() for card in reopened._workspace.cards.values()
                          if card.isVisible()], sizes)
        self.assertEqual(reopened._control_nav.currentItem().data(QtCore.Qt.UserRole), "sine")
        self.assertEqual(reopened._diag_tabs.currentIndex(), 1)

    def test_old_or_corrupt_record_is_discarded_as_a_whole(self):
        window = self.make_window()
        window._workspace.move_card("console", "right", 1)
        window._workspace.toggle("controls")
        window.show_control_tab("sine")
        window._save_layout()
        state = window._cfg.layout
        for invalid in (None, "broken", dict(state, version=comms.LAYOUT_VERSION - 1),
                        dict(state, slots={"left": ["plot", "plot"], "right": ["console"]}),
                        dict(state, splits=dict(state["splits"], left=-1)),
                        dict(state, geometry=[0, 0, 99999999999999, 0]),
                        dict(state, collapsed={"plot": 1}),
                        dict(state, tabs=dict(state["tabs"], diagnostics=50))):
            with self.subTest(record=invalid):
                payload = {"layout": invalid, "dock_state": "obsolete", "controls_tab": "sine"}
                self.config_path.write_text(json.dumps(payload), encoding="utf-8")
                reopened = self.make_window()
                self.assert_default_layout(reopened)
                self.assertEqual(reopened._control_nav.currentRow(), 0)
                reopened.hide()

    def test_reset_shortcut_clears_layout_and_keeps_other_settings(self):
        window = self.make_window()
        window._workspace.move_card("console", "right", 1)
        window._workspace.collapse_side(True)
        window._workspace.toggle("console")
        window.show_control_tab("sine")
        window._diag_tabs.setCurrentIndex(1)
        legacy = {"dock_state": "old", "controls_tab": "sine", "board_num": 2}
        self.config_path.write_text(json.dumps(legacy), encoding="utf-8")
        window._save_layout()
        self.assertEqual(window._reset_layout_action.shortcut().toString(), "Ctrl+Shift+R")
        self.app.setActiveWindow(window)
        QTest.keyClick(window, QtCore.Qt.Key_R, QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)
        self.app.processEvents()
        self.assert_default_layout(window)
        self.assertEqual(window._control_nav.currentRow(), 0)
        self.assertEqual(window._diag_tabs.currentIndex(), 0)
        self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8")), {"board_num": 2})
        self.assert_default_layout(self.make_window())

    def test_offscreen_window_is_clamped(self):
        window = self.make_window()
        window.move(-5000, -5000)
        self.assertTrue(window.close())
        reopened = self.make_window()
        self.assertTrue(reopened.screen().availableGeometry().contains(reopened.frameGeometry()))

    def test_fixed_strip_in_every_arrangement_and_wiring_warning(self):
        setup = Mock()
        with patch.object(comms.AdwinCommsApp, "_open_relay_wiring_setup", new=lambda self: setup()):
            window = self.make_window()
        fixed = (
            window.header, window._lbl_digout, window._lbl_adc_result, window._lbl_drive_mode,
            window._btn_stop_sig, window._btn_recover_outputs, window._wiring_banner,
            window._btn_wiring_setup_warning,
        )
        workspace = window._workspace
        for widget in fixed:
            self.assertTrue(window.centralWidget().isAncestorOf(widget))
            self.assertFalse(workspace.isAncestorOf(widget))
        window.show_control_tab("relays")
        for order in permutations(workspace.cards):
            for count in (1, 2):
                state = workspace.snapshot()
                state["slots"] = {"left": list(order[:count]), "right": list(order[count:])}
                workspace.restore(state)
                for collapsed in (False, True):
                    workspace.collapse_side(collapsed)
                    self.app.processEvents()
                    for widget in fixed:
                        self.assertTrue(widget.isVisible())
                        self.assertLess(widget.mapTo(window, widget.rect().bottomRight()).y(), workspace.mapTo(window, QtCore.QPoint()).y())
        window._btn_wiring_setup_warning.setEnabled(True)
        window._btn_wiring_setup_warning.click()
        setup.assert_called_once()
        save_relay_wiring(RelayWiring().confirmed_in_tester())
        window._refresh_wiring_controls()
        self.assertTrue(window._wiring_banner.isHidden())
        save_relay_wiring(RelayWiring())
        window._refresh_wiring_controls()
        self.assertTrue(window._wiring_banner.isVisible())
