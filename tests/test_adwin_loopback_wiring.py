"""The ADwin tester ships the DAC1 -> ADC01 loopback wiring diagram and shows it in its tooltips."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtGui  # noqa: E402

import sys

# Source checkout: the shared backend and sibling modules sit next to this repository.
sys.path[:0] = [str(p) for p in Path(__file__).resolve().parents[1:3]]

from adwin_comms import app as comms  # noqa: E402

REPO = Path(__file__).resolve().parents[3]


class LoopbackWiringDiagramTests(unittest.TestCase):
    def test_diagram_assets_exist_and_name_the_pins(self):
        image = comms.loopback_wiring_image()
        self.assertTrue(image.is_file(), image)
        svg = (image.parent / "loopback_wiring.svg").read_text(encoding="utf-8")
        for label in ("pin 1 DAC1", "pin 5 ADC01 (+)", "pin 20 AGND DAC", "pin 23 ADC01 (−)", "18, 19, 36"):
            self.assertIn(label, svg)
        if (REPO / "docs" / "site").is_dir():  # the website copy ships with RAPID
            self.assertTrue((REPO / "docs" / "site" / "images" / "adwin-light16-loopback-wiring.png").is_file())

    def test_png_is_a_readable_image(self):
        _app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication([])
        img = QtGui.QImage(str(comms.loopback_wiring_image()))
        self.assertFalse(img.isNull())
        self.assertEqual((img.width(), img.height()), (1520, 900))

    def test_tooltip_embeds_the_diagram(self):
        tip = comms.loopback_wiring_tooltip("Line one\nLine <two>")
        self.assertTrue(tip.startswith("<qt>"))
        self.assertIn("Line one<br>Line &lt;two&gt;", tip)
        self.assertIn("<img src=\"file:", tip)
        self.assertIn("loopback_wiring.png", tip)

    def test_tooltip_falls_back_to_text_without_the_image(self):
        from unittest import mock
        with mock.patch.object(comms, "loopback_wiring_image", return_value=Path("missing.png")):
            tip = comms.loopback_wiring_tooltip("Intro")
        self.assertNotIn("<img", tip)
        self.assertIn("pin 1 DAC1 to pin 5 ADC01(+)", tip)


if __name__ == "__main__":
    unittest.main()
