"""Past loopback runs, read from the station's AF history. Reading never touches the board."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from PySide6 import QtCore, QtWidgets

from rapidpy_common.af_history import AfHistory
from rapidpy_common.adwin_af import AdwinDenseCaptureResult

_LIMIT = 500
_READER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="run-history")
_COILS = {"off": "None", "axial": "Axial", "transverse": "Transverse"}
_COLUMNS = ("Time", "Test", "Coil", "Frequency", "Drive", "ADC", "ADC / drive", "Duration", "Result")


def saved_capture(trace) -> AdwinDenseCaptureResult:
    """A saved run in the form the signal plot, zoom and CSV export already use."""
    data = trace.metadata
    count = min(len(trace.monitor_v), len(trace.drive_v))
    if not count:
        raise ValueError("This run was saved without its waveform.")
    start = min(int(data.get("ramp_up_last_point") or 0), count - 1)
    stop = min(int(data.get("ramp_down_first_point") or count), count)
    return AdwinDenseCaptureResult(
        trace.time_s[:count], trace.drive_v[:count], trace.monitor_v[:count], count, count, start, stop,
        float(data["timestep_s"]), float(data.get("points_per_period") or 0), start, stop)


def run_label(data) -> str:
    when = datetime.fromisoformat(data["utc"]).astimezone()
    ramp = data.get("ramp") or {}
    return f"{when:%Y-%m-%d %H:%M:%S} · {_test(data)} · {_COILS.get(data.get('coil'), 'Unknown')} · {ramp.get('sine_freq_hz', 0):g} Hz"


def _test(data) -> str:
    kind = data.get("operation")
    if kind == "af_ramp_calibrated":
        peak = data.get("commanded_peak_mT")
        return f"Ramp to {peak:g} mT" if isinstance(peak, (int, float)) else "Calibrated ramp"
    if kind == "af_ramp_uncalibrated":
        return f"Ramp to {(data.get('ramp') or {}).get('peak_monitor_voltage', 0):g} V ADC"
    return "Constant sine"


def _seconds(data) -> str:
    seconds = (data.get("ramp") or {}).get("duration_s")
    if seconds is None and data.get("input_count") and data.get("timestep_s"):
        seconds = data["input_count"] * data["timestep_s"]
    return f"{seconds:.3g} s" if seconds else "-"


def _row(data):
    def volts(value):
        return f"{value:.3f} V" if isinstance(value, (int, float)) else "-"

    ramp = data.get("ramp") or {}
    ratio = data.get("readback_drive_ratio")
    when = datetime.fromisoformat(data["utc"]).astimezone()
    return (f"{when:%Y-%m-%d %H:%M:%S}", _test(data), _COILS.get(data.get("coil"), "Unknown"),
            f"{ramp.get('sine_freq_hz', 0):g} Hz", volts(data.get("drive_peak_v")), volts(data.get("measured_peak_v")),
            f"{ratio:.3f}" if isinstance(ratio, (int, float)) else "-", _seconds(data),
            "OK" if data.get("outcome") == "ok" else data.get("message") or str(data.get("outcome")))


class RunHistoryPanel(QtWidgets.QWidget):
    """List this tester's saved loopback runs. Selecting one offers its waveform to the plot."""

    opened = QtCore.Signal(object, str)
    _listed = QtCore.Signal(int, object, str)
    _loaded = QtCore.Signal(int, object, str)

    def __init__(self, parent=None, *, history=None):
        super().__init__(parent)
        self._history = history or AfHistory()
        self._listing = self._loading = 0
        self._ids = []
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(5)
        self.table = QtWidgets.QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setAccessibleName("Saved loopback runs, newest first")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(60)
        self.table.itemSelectionChanged.connect(self._open_selected)
        layout.addWidget(self.table, 1)
        footer = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel()
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        button = QtWidgets.QPushButton("Refresh")
        button.setObjectName("compactBtn")
        button.setAccessibleName("Refresh saved runs")
        button.clicked.connect(self.refresh)
        footer.addWidget(button)
        layout.addLayout(footer)
        self._listed.connect(self._show_runs)
        self._loaded.connect(self._show_run)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def _read(self, signal, token, read):
        def work():
            try:
                result, error = read(), ""
            except Exception as exc:
                result, error = None, str(exc) or type(exc).__name__
            try:
                signal.emit(token, result, error)
            except RuntimeError:
                pass  # the window closed meanwhile

        _READER.submit(work)

    def refresh(self):
        self._listing += 1
        self._read(self._listed, self._listing,
                   lambda: self._history.list_firings(source="adwin_comms", limit=_LIMIT))

    def _show_runs(self, token, runs, error):
        if token != self._listing:
            return
        if error:
            self.status.setText(f"Saved runs could not be read. {error}")
            return
        selected = self.selected_id()
        with QtCore.QSignalBlocker(self.table):
            self._ids = [run["id"] for run in runs]
            self.table.setRowCount(len(runs))
            for row, run in enumerate(runs):
                for column, text in enumerate(_row(run)):
                    self.table.setItem(row, column, QtWidgets.QTableWidgetItem(text))
            self.table.resizeColumnsToContents()
            self.table.clearSelection()
            if selected in self._ids:
                self.table.selectRow(self._ids.index(selected))
        self.status.setText("Select a run to show it on the signal plot." if runs else "No loopback runs are saved yet.")

    def selected_id(self):
        rows = self.table.selectionModel().selectedRows()
        return self._ids[rows[0].row()] if rows and rows[0].row() < len(self._ids) else None

    def cancel_open(self):
        """A new run is about to use the plot, so a saved one still being read must not replace it."""
        self._loading += 1
        with QtCore.QSignalBlocker(self.table):
            self.table.clearSelection()

    def _open_selected(self):
        firing = self.selected_id()
        if firing is None:
            return
        self._loading += 1
        self.status.setText("Opening the saved run…")

        def read():
            trace = self._history.load_waveform(firing)
            return saved_capture(trace), run_label(trace.metadata)

        self._read(self._loaded, self._loading, read)

    def _show_run(self, token, result, error):
        if token != self._loading:
            return
        if error:
            self.status.setText(f"That run could not be opened. {error}")
            return
        self.status.setText("Select a run to show it on the signal plot.")
        self.opened.emit(*result)
