"""Two fixed columns of ADwin cards. Only resize and user actions place widgets."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, QRect

from rapidpy_common.glass import GLASS


GAP = 10
HEADER = 40
RAIL = 36
DEFAULT_SPLITS = {"columns": .41, "left": .64, "right": .64}
TITLES = {"controls": "Controls", "console": "Console & Self-Test", "plot": "Loopback Signal Plot"}


def valid_workspace(record: dict) -> bool:
    slots = record.get("slots")
    splits = record.get("splits")
    collapsed = record.get("collapsed")
    return (
        isinstance(slots, dict) and slots.keys() == {"left", "right"}
        and all(isinstance(column, list) and 1 <= len(column) <= 2 for column in slots.values())
        and all(isinstance(key, str) for column in slots.values() for key in column)
        and sorted(slots["left"] + slots["right"]) == sorted(TITLES)
        and isinstance(splits, dict) and splits.keys() == DEFAULT_SPLITS.keys()
        and all(type(value) in (float, int) and 0 < value < 1 for value in splits.values())
        and isinstance(collapsed, dict) and collapsed.keys() == TITLES.keys()
        and all(type(value) is bool for value in collapsed.values())
        and type(record.get("side_collapsed")) is bool
    )


class Divider(QtWidgets.QSlider):
    """Use the native slider's focus and accessibility with a thin painted track."""

    def __init__(self, workspace, name):
        self.across = name == "columns"
        super().__init__(Qt.Horizontal if self.across else Qt.Vertical, workspace)
        self.setAccessibleName("Left column width" if self.across else f"{name.title()} column top height")
        self.setToolTip("Drag or use arrow keys to resize. Home resets this divider.")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.SizeHorCursor if self.across else Qt.SizeVerCursor)
        self.setSingleStep(16)
        self.setInvertedAppearance(not self.across)
        self.name = name
        self.extent = 1
        self.valueChanged.connect(self._changed)

    def position(self, extent, low, high, fraction):
        self.extent = max(1, extent)
        with QtCore.QSignalBlocker(self):
            self.setRange(low, max(low, extent - high))
            self.setValue(round(extent * fraction))
        return self.value()

    def _changed(self, value):
        self.parentWidget().set_split(self.name, value / self.extent)

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        active = self.underMouse() or self.isSliderDown() or self.hasFocus()
        color = QtGui.QColor(GLASS.maroon) if active else QtGui.QColor(60, 34, 40, 40)
        inset = (GAP - 2) // 2
        dx, dy = (inset, 12) if self.across else (12, inset)
        painter.fillRect(self.rect().adjusted(dx, dy, -dx, -dy), color)

    def _coordinate(self, event):
        point = event.globalPosition().toPoint()
        return point.x() if self.across else point.y()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = self._coordinate(event) - self.value()
            self.setSliderDown(True)
            self.update()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.setValue(self._coordinate(event) - self.origin)

    def mouseReleaseEvent(self, event):
        self.setSliderDown(False)
        self.update()

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Home:
            self.parentWidget().set_split(self.name, DEFAULT_SPLITS[self.name])
        elif event.key() in (Qt.Key_Left, Qt.Key_Up):
            self.setValue(self.value() - self.singleStep())
        elif event.key() in (Qt.Key_Right, Qt.Key_Down):
            self.setValue(self.value() + self.singleStep())
        else:
            super().keyPressEvent(event)


class Chevron(QtWidgets.QToolButton):
    def __init__(self, symbol, action):
        super().__init__()
        self.setObjectName("cardToggle")
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setText(symbol)
        self.setToolTip(action)
        self.setAccessibleName(action)

    def paintEvent(self, event):
        # Keep all four symbols optically centered regardless of font fallback.
        painter = QtWidgets.QStylePainter(self)
        option = QtWidgets.QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ""
        painter.drawComplexControl(QtWidgets.QStyle.CC_ToolButton, option)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.translate(13, 13)
        painter.rotate({"⌃": 0, "⌄": 180, "‹": -90, "›": 90}[self.text()])
        color = GLASS.maroon if self.underMouse() or self.hasFocus() else GLASS.muted
        painter.setPen(QtGui.QPen(QtGui.QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline([QtCore.QPoint(-4, 2), QtCore.QPoint(0, -2), QtCore.QPoint(4, 2)])


class CardHeader(QtWidgets.QWidget):
    def __init__(self, workspace, key):
        super().__init__()
        self.workspace = workspace
        self.key = key
        self.press = None
        self.revealed_side = False
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Drag to move or swap cards. Esc cancels.")
        self.setFixedHeight(HEADER - 2)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(14, 0, 9, 0)
        row.setSpacing(6)
        row.addSpacing(18)
        title = QtWidgets.QLabel(TITLES[key])
        title.setObjectName("panelTitle")
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(title, 1)
        self.side = Chevron("‹", "Collapse left column")
        self.side.clicked.connect(lambda: workspace.collapse_side(True))
        row.addWidget(self.side)
        self.toggle = Chevron("⌃", "")
        self.toggle.clicked.connect(lambda: workspace.toggle(key))
        row.addWidget(self.toggle)

    def paintEvent(self, event):
        # Draw ⠿ at device resolution even without a Braille fallback font.
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor(75, 55, 60, 140))
        for x in (15, 20):
            for y in (-5, 0, 5):
                painter.drawEllipse(QtCore.QPointF(x, self.height() / 2 + y), 1.35, 1.35)
        if not self.parentWidget().body.isHidden():
            painter.fillRect(12, self.height() - 1, self.width() - 24, 1, QtGui.QColor(46, 27, 32, 26))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.press = event.globalPosition().toPoint()
            self.setFocus()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.press is None:
            return
        point = event.globalPosition().toPoint()
        if self.workspace.overlay.isHidden():
            if (point - self.press).manhattanLength() < QtWidgets.QApplication.startDragDistance():
                return
            self.revealed_side = self.workspace.side_collapsed
            if self.revealed_side:
                self.workspace.collapse_side(False)
            self.workspace.begin_drag(self.key)
        self.workspace.overlay.highlight(self.workspace.mapFromGlobal(point))

    def finish_drag(self, target=None):
        self.press = None
        self.setCursor(Qt.OpenHandCursor)
        self.workspace.overlay.hide()
        if target:
            self.workspace.move_card(self.key, *target)
        if self.revealed_side and (not target or target[0] != "left"):
            self.workspace.collapse_side(True)
        self.revealed_side = False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.press is not None:
            self.finish_drag()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        if self.press is not None:
            self.finish_drag()
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event):
        if self.press is None or event.button() != Qt.LeftButton:
            return
        overlay = self.workspace.overlay
        pos = self.workspace.mapFromGlobal(event.globalPosition().toPoint())
        target = None if overlay.isHidden() else overlay.hit(pos)
        self.finish_drag(target)


class Card(QtWidgets.QFrame):
    def __init__(self, workspace, key, body):
        super().__init__(workspace)
        self.setObjectName("workspaceCard")
        self.setAccessibleName(TITLES[key])
        self.header = CardHeader(workspace, key)
        # Controls already scroll per tab. Keep plot and console actions reachable
        # when the available height is less than the two cards' combined minimum.
        if key != "controls":
            scroll = QtWidgets.QScrollArea()
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(body)
            body = scroll
        self.body = body
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(body, 1)


class DropOverlay(QtWidgets.QWidget):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.targets = {}
        self.active = None

    def hit(self, pos):
        return next((key for key, (rect, _) in self.targets.items() if rect.contains(pos)), None)

    def highlight(self, pos):
        self.active = self.hit(pos)
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor(255, 251, 248, 125))
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        accent = QtGui.QColor(GLASS.maroon)
        for key, (rect, label) in self.targets.items():
            active = key == self.active
            fill = QtGui.QColor(accent)
            fill.setAlpha(55 if active else 31)
            painter.setPen(QtGui.QPen(accent, 3 if active else 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 14, 14)
            badge = painter.fontMetrics().boundingRect(label).adjusted(-14, -6, 14, 6)
            badge.moveCenter(rect.center())
            painter.setBrush(accent if active else QtGui.QColor("#fffbf8"))
            painter.drawRoundedRect(badge, 8, 8)
            painter.setPen(Qt.white if active else accent)
            painter.drawText(badge, Qt.AlignCenter, label)


class Workspace(QtWidgets.QWidget):
    """Slots are ordered top to bottom. A single card gets its entire column."""

    def __init__(self, controls, console, plot, overview):
        super().__init__()
        self.overview = overview
        self.cards = {key: Card(self, key, body) for key, body in
                      (("controls", controls), ("console", console), ("plot", plot))}
        self.dividers = {name: Divider(self, name) for name in DEFAULT_SPLITS}
        self.rail = QtWidgets.QFrame(self)
        self.rail.setObjectName("workspaceCard")
        self.expand = Chevron("›", "Expand left column")
        self.expand.setParent(self.rail)
        self.expand.move(5, 7)
        self.expand.clicked.connect(lambda: self.collapse_side(False))
        self.overlay = DropOverlay(self)
        self.reset()

    def reset(self):
        self.restore(dict(slots={"left": ["controls", "console"], "right": ["plot"]},
                          collapsed=dict.fromkeys(TITLES, False), side_collapsed=False,
                          splits=DEFAULT_SPLITS.copy()))

    def restore(self, state):
        for card in self.cards.values():
            if card.header.press is not None:
                card.header.finish_drag()
        self.slots = {k: v.copy() for k, v in state["slots"].items()}
        self.splits = state["splits"].copy()
        self.collapsed = state["collapsed"].copy()
        self.side_collapsed = state["side_collapsed"]
        self._sync_cards()

    def snapshot(self):
        return dict(slots={k: v.copy() for k, v in self.slots.items()}, splits=self.splits.copy(),
                    collapsed=self.collapsed.copy(), side_collapsed=self.side_collapsed)

    def collapse_side(self, collapsed):
        self.side_collapsed = collapsed
        self._sync_cards()

    def toggle(self, key):
        self.collapsed[key] = not self.collapsed[key]
        self._sync_cards()

    def _sync_cards(self):
        self.rail.setVisible(self.side_collapsed)
        for key, card in self.cards.items():
            card.setVisible(not (self.side_collapsed and key in self.slots["left"]))
            card.header.side.setVisible(key == self.slots["left"][0])
            collapsed = self.collapsed[key]
            target = self.overview if key == "plot" else card.body
            target.setVisible(not collapsed)
            name = "plot overview" if key == "plot" else TITLES[key]
            button = card.header.toggle
            button.setText("⌄" if collapsed else "⌃")
            button.setToolTip(("Expand " if collapsed else "Collapse ") + name)
            button.setAccessibleName(button.toolTip())
            card.header.update()
        self._place()

    def set_split(self, name, fraction):
        self.splits[name] = fraction
        self._place()

    def resizeEvent(self, event):
        self._place()

    def _place(self):
        width, height = self.width() - GAP, self.height()
        split = self.dividers["columns"]
        split.setVisible(not self.side_collapsed)
        self.rail.setGeometry(0, 0, RAIL, height)
        left = RAIL
        if not self.side_collapsed:
            limits = [440 if "plot" in self.slots[side] else 344 for side in ("left", "right")]
            if sum(limits) + 48 > width:
                limits = [round(width * .44)] * 2
            left = split.position(width, *limits, self.splits["columns"])
            split.setGeometry(left, 0, GAP, height)
        self.columns = {"left": QRect(0, 0, left, height),
                        "right": QRect(left + GAP, 0, width - left, height)}
        for side, rect in self.columns.items():
            keys = self.slots[side]
            handle = self.dividers[side]
            folded = [k != "plot" and self.collapsed[k] for k in keys]
            hidden = self.side_collapsed and side == "left"
            adjustable = len(keys) == 2 and not any(folded) and not hidden
            handle.setVisible(adjustable)
            if hidden:
                continue
            available = height - GAP
            if adjustable:
                limits = [{"controls": 160, "console": 196, "plot": 320}[k] for k in keys]
                # Keep travel for the divider even on a small screen. Bodies
                # scroll when the preferred minima cannot both fit.
                if sum(limits) + 48 > available:
                    limits = [round(available * .40)] * 2
                top = handle.position(available, *limits, self.splits[side])
                handle.setGeometry(rect.x(), top, rect.width(), GAP)
            elif len(keys) == 1:
                top = height
            else:
                top = HEADER if folded[0] else available - HEADER
            self.cards[keys[0]].setGeometry(rect.x(), 0, rect.width(), HEADER if folded[0] else top)
            if len(keys) == 2:
                bottom = HEADER if folded[1] else available - top
                self.cards[keys[1]].setGeometry(rect.x(), top + GAP, rect.width(), bottom)
        self.update()

    def paintEvent(self, event):
        # Shadow the outlines only. A QGraphicsEffect would rasterize the live plot.
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        for card in (*self.cards.values(), self.rail):
            if not card.isHidden():
                rect = card.geometry().translated(0, 2)
                for width in (10, 6, 3):
                    painter.setPen(QtGui.QPen(QtGui.QColor(70, 27, 37, 10), width))
                    painter.drawRoundedRect(rect, 16, 16)

    def move_card(self, key, side, row, swap=False):
        source = next(column for column in self.slots.values() if key in column)
        dest = self.slots[side]
        if swap or (source is not dest and len(dest) == 2):
            index = source.index(key)
            source[index], dest[row] = dest[row], key
        else:
            source.remove(key)
            dest.insert(row, key)
        self._sync_cards()

    def begin_drag(self, key):
        overlay = self.overlay
        overlay.setGeometry(self.rect())
        overlay.targets.clear()
        for side, rect in self.columns.items():
            if side == "left" and self.side_collapsed:
                continue
            keys = self.slots[side]
            if len(keys) == 1 and key not in keys:
                # Outer thirds insert above/below, middle exchanges the two cards.
                other = TITLES[keys[0]]
                zones = [(0, False, f"Above {other}"), (0, True, f"Swap with {other}"),
                         (1, False, f"Below {other}")]
            else:
                zones = [(i, True, f"Swap with {TITLES[k]}") for i, k in enumerate(keys)]
            for i, (row, swap, label) in enumerate(zones):
                if swap and keys[row] == key:
                    continue
                if len(keys) == 2:
                    target = self.cards[keys[row]].geometry()
                else:
                    target = QRect(rect)
                    target.setTop(i * rect.height() // len(zones))
                    target.setBottom((i + 1) * rect.height() // len(zones) - 1)
                overlay.targets[side, row, swap] = target.adjusted(4, 4, -4, -4), label
        overlay.show()
        overlay.raise_()
