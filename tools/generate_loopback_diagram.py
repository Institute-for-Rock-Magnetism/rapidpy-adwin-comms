"""Generate the ADwin-light-16 DAC1 -> ADC01 loopback wiring diagram.

Writes ``RapidPy/adwin_comms/assets/loopback_wiring.svg`` and a 2x PNG used by the
tester's tooltips, and copies the PNG to ``docs/site/images`` for the website.

Pin numbers come from ADwin's Pin Assignments document (2026-10-28), pages 3-4,
archived in ``docs/vendor/adwin``. Run::

    python RapidPy/adwin_comms/tools/generate_loopback_diagram.py
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]
SVG_PATH = APP_DIR / "assets" / "loopback_wiring.svg"
PNG_PATH = APP_DIR / "assets" / "loopback_wiring.png"
SITE_PNG = REPO_ROOT / "docs" / "site" / "images" / "adwin-light16-loopback-wiring.png"

W, H = 760, 450
PITCH = 30
TOP_Y, BOTTOM_Y = 150, 195
INK, MUTED, PIN = "#2C2C2A", "#5F5E5A", "#888780"
DAC_COL, DAC_FILL = "#D85A30", "#FAECE7"
GND_COL, GND_FILL = "#1D9E75", "#E1F5EE"
WARN_COL, WARN_FILL = "#E24B4A", "#FCEBEB"
FONT = "Segoe UI, Arial, sans-serif"
_font = FONT  # QtSvg does not resolve a family list, so the PNG uses one family

JUMPER_DAC = (1, 5)      # DAC1 -> ADC01(+)
JUMPER_GND = (20, 23)    # AGND DAC -> ADC01(-)
SUPPLY = (18, 19, 36)    # +12 V, +5 V, -12 V outputs


def pin_xy(pin: int) -> tuple[float, float]:
    """Female socket seen from the front: wide row 1..19 right to left, 20..37 below."""
    if 1 <= pin <= 19:
        return 650 - (pin - 1) * PITCH, TOP_Y
    if 20 <= pin <= 37:
        return 635 - (pin - 20) * PITCH, BOTTOM_Y
    raise ValueError(pin)


def text(x, y, s, size=14, weight=400, fill=INK, anchor="start") -> str:
    return (f'<text x="{x}" y="{y}" font-family="{_font}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}">{s}</text>')


def build_svg(font: str = FONT) -> str:
    global _font
    _font = font
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           f'<rect width="{W}" height="{H}" rx="10" fill="#FFFFFF"/>',
           text(30, 38, "ADwin-light-16 DAC → ADC self-loopback (37-pin D-sub)", 18, 600),
           '<polygon points="75,120 685,120 668,225 92,225" fill="#F1EFE8" stroke="#5F5E5A" stroke-width="1.5"/>']
    special = {*JUMPER_DAC, *JUMPER_GND, *SUPPLY}
    for pin in range(1, 38):
        if pin in special:
            continue
        x, y = pin_xy(pin)
        out.append(f'<circle cx="{x}" cy="{y}" r="7" fill="#FFFFFF" stroke="{PIN}" stroke-width="1"/>')
    for pin in SUPPLY:
        x, y = pin_xy(pin)
        out.append(f'<circle cx="{x}" cy="{y}" r="8" fill="{WARN_FILL}" stroke="{WARN_COL}" stroke-width="2"/>')
        out.append(f'<line x1="{x-5}" y1="{y-5}" x2="{x+5}" y2="{y+5}" stroke="{WARN_COL}" stroke-width="1.5"/>')
    for (a, b), col, fill, up in ((JUMPER_DAC, DAC_COL, DAC_FILL, True), (JUMPER_GND, GND_COL, GND_FILL, False)):
        (xa, ya), (xb, yb) = pin_xy(a), pin_xy(b)
        for x, y in ((xa, ya), (xb, yb)):
            out.append(f'<circle cx="{x}" cy="{y}" r="9" fill="{fill}" stroke="{col}" stroke-width="2.5"/>')
        dy = -62 if up else 62
        y0 = ya + (-9 if up else 9)
        out.append(f'<path d="M{xa} {y0} C {xa} {y0+dy}, {xb} {y0+dy}, {xb} {y0}" fill="none" '
                   f'stroke="{col}" stroke-width="3.5" stroke-linecap="round"/>')
    # Pin-number landmarks and jumper end labels
    out += [text(696, TOP_Y + 5, "1", 13, 600, MUTED), text(690, BOTTOM_Y + 5, "20", 13, 600, MUTED),
            text(64, TOP_Y + 5, "19", 13, 600, MUTED, "end"), text(80, BOTTOM_Y + 5, "37", 13, 600, MUTED, "end")]
    x1, _ = pin_xy(1); x5, _ = pin_xy(5); x20, _ = pin_xy(20); x23, _ = pin_xy(23)
    out += [text((x1 + x5) / 2, 80, "Jumper A: pin 1 DAC1 → pin 5 ADC01 (+)", 14, 600, DAC_COL, "middle"),
            text((x20 + x23) / 2, 285, "Jumper B: pin 20 AGND DAC → pin 23 ADC01 (−)", 14, 600, GND_COL, "middle")]
    # Legend / instructions
    y = 322
    out.append(f'<circle cx="40" cy="{y-5}" r="8" fill="{WARN_FILL}" stroke="{WARN_COL}" stroke-width="2"/>')
    out.append(text(58, y, "Pins 18, 19, 36 are +12 V, +5 V and −12 V supply outputs. Never connect them.", 14, 600, WARN_COL))
    lines = [
        "1. Click Recover Outputs Off, then unplug the station cable from the ADwin's 37-pin socket.",
        "2. Fit both jumpers (a male DB-37 breakout or a wired plug). ADC inputs are differential: both are needed.",
        "3. In the tester keep DAC 1 and ADC 1, then Run Self-Test and Sine Loopback (1, 3, 6, 9 V).",
        "View: looking into the ADwin's female socket, wide row on top. Check the numbers moulded beside the holes.",
    ]
    for i, s in enumerate(lines):
        out.append(text(30, 356 + i * 22, s, 13, 400, INK if i < 3 else MUTED))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def render_png(png_path: Path, scale: int = 2) -> None:
    from PySide6 import QtCore, QtGui, QtSvg
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1])
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(build_svg("Segoe UI").encode("utf-8")))
    image = QtGui.QImage(W * scale, H * scale, QtGui.QImage.Format_ARGB32)
    image.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
    renderer.render(painter)
    painter.end()
    if not image.save(str(png_path)):
        raise SystemExit(f"Could not write {png_path}")
    del app


def main() -> int:
    SVG_PATH.write_text(build_svg(), encoding="utf-8")
    render_png(PNG_PATH)
    SITE_PNG.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PNG_PATH, SITE_PNG)
    for p in (SVG_PATH, PNG_PATH, SITE_PNG):
        print(p.relative_to(REPO_ROOT), p.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
