from __future__ import annotations

import collections
import csv
import ctypes
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg


# ---------------------------------------------------------------------------
# Bootstrap path so rapidpy_common is importable from any working directory.
# ---------------------------------------------------------------------------
def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap()

from rapidpy_common.adwin_af import (  # noqa: E402
    AdwinAFController,
    AdwinBoardConfig,
    AdwinDenseCaptureRequest,
    AdwinDenseCaptureResult,
    AdwinError,
    _find_adwin_btl_folder,
    _find_adwin_dll,
    find_btl_files,
)
from rapidpy_common.af_history import run_observed  # noqa: E402
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
    set_status_chip,
    style_glass_plot,
)
from rapidpy_common.ui import (  # noqa: E402
    workspace_window_size,
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
)
from rapidpy_common.af_diagnostic_safety import (  # noqa: E402
    af_diagnostic_operation, recover_af_diagnostic, ManualAdwinDiagnostic,
)
from rapidpy_common.hardware_safety import HardwareSafetyError  # noqa: E402


# App-local glass theme
# ---------------------------------------------------------------------------
_ADWIN_COMMS_QSS = f"""
QWidget#glassBackdrop QFrame#glassHeader {{
    border-radius: 16px;
}}
QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    font-size: 19px;
    font-weight: 780;
}}
QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    font-size: 11px;
}}
QWidget#glassBackdrop QLabel#statusChip {{
    font-size: 11px;
    padding: 3px 9px;
    border-radius: 9px;
    font-weight: 700;
}}
QWidget#glassBackdrop QFrame#telemetryStrip {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.78), stop:1 rgba(255, 255, 255, 0.54));
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-bottom: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 14px;
}}
QWidget#glassBackdrop QFrame#telemetryCell {{
    background: rgba(255, 255, 255, 0.58);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
}}
QWidget#glassBackdrop QLabel#telemetryKey {{
    color: {GLASS.muted};
    font-size: 9px;
    font-weight: 720;
    letter-spacing: 0.6px;
}}
QWidget#glassBackdrop QLabel#rangeHint {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QWidget#glassBackdrop QLabel#fieldLabel {{
    color: {GLASS.ink};
    font-weight: 600;
}}
QWidget#glassBackdrop QLineEdit,
QWidget#glassBackdrop QSpinBox,
QWidget#glassBackdrop QDoubleSpinBox {{
    min-height: 18px;
    padding: 3px 8px;
    border-radius: 9px;
}}
QWidget#glassBackdrop QSpinBox,
QWidget#glassBackdrop QDoubleSpinBox {{
    padding-right: 26px;
}}
QWidget#glassBackdrop QLabel#adcReadout {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 255, 255, 0.64));
    border: 1px solid rgba(122, 2, 25, 0.24);
    border-radius: 9px;
    padding: 3px 9px;
    color: {GLASS.maroon_dark};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 12px;
    font-weight: 750;
}}
QWidget#glassBackdrop QLabel#digoutBadge {{
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 9px;
    padding: 3px 9px;
    color: {GLASS.ink};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11px;
    font-weight: 700;
}}
QWidget#glassBackdrop QPushButton#safetyStop {{
    color: #7c2d12;
    background: rgba(254, 243, 199, 0.92);
    border: 1px solid rgba(180, 83, 9, 0.55);
    border-radius: 10px;
    padding: 5px 13px;
    font-weight: 750;
}}
QWidget#glassBackdrop QPushButton#safetyStop:hover:enabled {{
    background: rgba(253, 230, 138, 0.98);
    border-color: rgba(180, 83, 9, 0.82);
}}
QWidget#glassBackdrop QPushButton#safetyStop:disabled {{
    color: rgba(73, 59, 62, 0.62);
    background: rgba(255, 255, 255, 0.42);
    border: 1px dashed rgba(122, 2, 25, 0.28);
    font-weight: 600;
}}
QWidget#glassBackdrop QPushButton#safetyRecover {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #b91c1c, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(255, 255, 255, 0.45);
    border-radius: 10px;
    padding: 5px 13px;
    font-weight: 750;
}}
QWidget#glassBackdrop QPushButton#safetyRecover:hover:enabled {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #dc2626, stop:1 #6b0218);
}}
QWidget#glassBackdrop QPushButton#safetyRecover:focus:enabled {{
    border: 2px solid {GLASS.gold};
}}
QWidget#glassBackdrop QPushButton#safetyRecover:disabled {{
    color: rgba(127, 29, 29, 0.64);
    background: rgba(254, 226, 226, 0.48);
    border: 1px dashed rgba(185, 28, 28, 0.36);
    font-weight: 620;
}}
QWidget#glassBackdrop QPushButton#relayToggle {{
    min-height: 31px;
    padding: 3px 6px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 680;
}}
QWidget#glassBackdrop QPushButton#compactBtn,
QWidget#glassBackdrop QPushButton#accent {{
    padding: 5px 11px;
    border-radius: 10px;
}}
QWidget#glassBackdrop QFrame#card {{
    border-radius: 16px;
}}
QWidget#glassBackdrop QLabel#cardTitle {{
    font-size: 13px;
    font-weight: 760;
}}
QWidget#glassBackdrop QFrame#plotContainer {{
    background: rgba(255, 255, 255, 0.55);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 11px;
}}
QWidget#glassBackdrop QTabWidget#diagTabs::pane {{
    background: transparent;
    border: none;
    border-top: 1px solid rgba(122, 2, 25, 0.14);
    top: -1px;
}}
QWidget#glassBackdrop QTabWidget#diagTabs QTabBar::tab {{
    padding: 5px 13px;
    border-radius: 9px;
    margin: 0px 4px 5px 0px;
    font-size: 12px;
}}
"""


# ---------------------------------------------------------------------------
# Config persistence
# ---------------------------------------------------------------------------
CONFIG_PATH = Path.home() / ".rapidpy_adwin_comms.json"

_DEFAULT_BIT_LABELS: dict[str, str] = {
    "0": "IRM Relay",
    "1": "Trans AF Relay",
    "2": "Axial AF Relay",
    "3": "ARM Polarity",
    "4": "Bit 4",
    "5": "Bit 5",
}


@dataclass
class AdwinCommsConfig:
    board_num: int = 1
    btl_file: str = ""         # full path to .btl file, e.g. C:\ADwin\BTL\ADwin9.btl
    # kept for JSON migration compat — derived from btl_file at runtime
    bin_folder: str = ""
    boot_file: str = "ADwin9.btl"
    dac_chan_direct: int = 1
    adc_chan_direct: int = 1
    dac_chan_sig: int = 1
    adc_chan_sig: int = 1
    sig_freq: float = 5.0
    sig_amp: float = 1.0
    sig_duration: float = 5.0
    sig_io_rate: float = 1000.0
    bit_labels: dict = field(default_factory=lambda: dict(_DEFAULT_BIT_LABELS))
    window_geometry: str = ""


def _load_config() -> AdwinCommsConfig:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            raw = json.load(fh)
        cfg = AdwinCommsConfig()
        for k, v in raw.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        # Migrate the original placeholder sine defaults to values that are
        # visually meaningful on the loopback plot. VB6 assumes IORate/Freq
        # sets points-per-cycle; 100 Hz @ 500 Hz was only 5 samples/cycle.
        if raw.get("sig_freq") == 100.0 and raw.get("sig_io_rate") == 500.0:
            cfg.sig_freq = 5.0
            cfg.sig_io_rate = 1000.0
        return cfg
    except Exception:
        return AdwinCommsConfig()


def _save_config(cfg: AdwinCommsConfig) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    except Exception:
        pass


def _split_btl_path(
    btl_file: str,
    fallback_folder: str,
    fallback_boot: str,
) -> tuple[str, str]:
    """Split a full BTL path into (bin_folder, boot_filename).

    If *btl_file* is a valid path string, it is split into directory + name.
    Otherwise falls back to the legacy separate fields.
    """
    if btl_file:
        p = Path(btl_file)
        return str(p.parent), p.name
    if fallback_folder:
        return fallback_folder, fallback_boot
    # Last resort: use auto-detected folder
    auto = _find_adwin_btl_folder()
    return (auto or ""), fallback_boot


def _default_process_file() -> str:
    candidate = Path(__file__).resolve().parents[3] / "VB6" / "ADwin" / "sineout.T91"
    return str(candidate) if candidate.is_file() else ""


# ---------------------------------------------------------------------------
# Sine loopback worker (background thread)
# ---------------------------------------------------------------------------
class SineLoopbackWorker(QtCore.QObject):
    """Runs a board-timed dense sine capture using the legacy ADwin process."""

    capture_ready = QtCore.Signal(object)
    finished = QtCore.Signal()
    settled = QtCore.Signal()
    failed = QtCore.Signal(str)

    def __init__(
        self,
        ctrl: AdwinAFController,
        freq: float,
        amp: float,
        duration: float,
        io_rate: float,
        dac_chan: int,
        adc_chan: int,
        parent: QtCore.QObject | None = None,
        *, history_warning=None, firmware_version=None,
    ) -> None:
        super().__init__(parent)
        self._ctrl = ctrl
        self._freq = freq
        self._amp = amp
        self._duration = duration
        self._io_rate = max(io_rate, 1.0)
        self._dac_chan = dac_chan
        self._adc_chan = adc_chan
        self._stop = False
        self._history_warning = history_warning
        self._firmware_version = firmware_version

    def stop(self) -> None:
        self._stop = True

    @QtCore.Slot()
    def run(self) -> None:
        try:
            if self._stop:
                raise InterruptedError("Loopback cancelled before output initialization.")
            request = AdwinDenseCaptureRequest(
                sine_freq_hz=self._freq, amplitude_v=self._amp, io_rate_hz=self._io_rate,
                duration_s=self._duration, dac_chan=self._dac_chan, adc_chan=self._adc_chan,
            )
            with af_diagnostic_operation(self._ctrl, {"action": "sine_loopback", "request": asdict(request)}) as observations:
                result = run_observed(self._ctrl, self._ctrl.run_dense_loopback, request, source="adwin_comms",
                                      operation="sine_loopback", should_stop=lambda: self._stop,
                                      warning=self._history_warning, firmware_version=self._firmware_version)
                observations.append({"capture": asdict(result)})
            if self._stop:
                raise InterruptedError("Loopback stopped; output cleanup verified.")
            self.capture_ready.emit(result)
            self.finished.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        finally:
            self.settled.emit()


# ---------------------------------------------------------------------------
# Self-test worker
# ---------------------------------------------------------------------------
class SelfTestWorker(QtCore.QObject):
    """Runs a sequenced hardware self-test without blocking the UI.

    Tests performed (all require a booted board; analog loopback tests require
    a short DAC→ADC patch cable):

    1. DLL / driver presence
    2. Board communication / digital-I/O readiness
    3. DAC write + ADC read-back at ±5 V and 0 V (requires loopback cable)
    4. Digital output set/get round-trip (relay bits 0..5 only)
    5. PAR write/read round-trip (PAR 79 — unlikely used by a real process)
    6. FPAR write/read round-trip (FPAR 79)
    """

    progress = QtCore.Signal(str)           # one-line status message
    step_done = QtCore.Signal(str, bool)    # (name, passed)
    all_done = QtCore.Signal(int, int)      # (passed, total)
    failed = QtCore.Signal(str)
    settled = QtCore.Signal()

    def __init__(
        self,
        ctrl: AdwinAFController,
        dac_ch: int,
        adc_ch: int,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctrl = ctrl
        self._dac_ch = dac_ch
        self._adc_ch = adc_ch
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def _step(self, name: str, fn) -> bool:  # type: ignore[type-arg]
        if self._stop:
            raise InterruptedError("ADwin self-test stopped by operator.")
        self.progress.emit(f"  Testing: {name}…")
        try:
            ok, detail = fn()
            self._observations.append({"step": name, "passed": bool(ok), "detail": detail})
            self.step_done.emit(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", ok)
            return ok
        except Exception as exc:
            self._observations.append({"step": name, "passed": False, "error": str(exc)})
            self.step_done.emit(f"FAIL  {name}: exception — {exc}", False)
            return False

    @QtCore.Slot()
    def run(self) -> None:
        try:
            if self._stop:
                raise InterruptedError("Self-test cancelled before output initialization.")
            with af_diagnostic_operation(self._ctrl, {"action": "io_self_test", "dac_channel": self._dac_ch, "adc_channel": self._adc_ch}) as observations:
                self._observations = observations
                self._ctrl.recover_safe_field()
                passed = 0
                total = 0

                # ── Test 1: DLL loaded ──────────────────────────────────────────────
                def t_dll():
                    return True, "DLL loaded"
                total += 1
                if self._step("DLL / driver", t_dll):
                    passed += 1

                # ── Test 2: Board communication / digital-I/O readiness ───────────
                def t_ver():
                    ver = self._ctrl.test_version()
                    dig = self._ctrl.get_digout() & 0x3F
                    if ver != 0:
                        return True, f"Test_Version={ver}; Get_Digout=0x{dig:02X}"
                    return True, f"Test_Version=0; digital I/O still responds (Get_Digout=0x{dig:02X})"
                total += 1
                if self._step("Board communication / I/O", t_ver):
                    passed += 1

                # ── Test 3a: DAC → ADC loopback at +5 V ────────────────────────────
                def t_dac_pos():
                    self._ctrl.set_dac(self._dac_ch, 5.0)
                    time.sleep(0.05)
                    v = self._ctrl.get_adc(self._adc_ch)
                    self._ctrl.set_dac(self._dac_ch, 0.0)
                    ok = abs(v - 5.0) < 0.5
                    hint = ""
                    if abs(v) < 0.05:
                        hint = "  Likely no DAC→ADC loopback cable, wrong ADC channel, or open input."
                    return ok, f"wrote +5.000V  read {v:+.3f}V  (Δ={v-5:.3f}V){hint}"
                total += 1
                if self._step("DAC→ADC loopback +5V", t_dac_pos):
                    passed += 1

                # ── Test 3b: DAC → ADC loopback at −5 V ────────────────────────────
                def t_dac_neg():
                    self._ctrl.set_dac(self._dac_ch, -5.0)
                    time.sleep(0.05)
                    v = self._ctrl.get_adc(self._adc_ch)
                    self._ctrl.set_dac(self._dac_ch, 0.0)
                    ok = abs(v - (-5.0)) < 0.5
                    hint = ""
                    if abs(v) < 0.05:
                        hint = "  Likely no DAC→ADC loopback cable, wrong ADC channel, or open input."
                    return ok, f"wrote -5.000V  read {v:+.3f}V  (Δ={v+5:.3f}V){hint}"
                total += 1
                if self._step("DAC→ADC loopback −5V", t_dac_neg):
                    passed += 1

                # ── Test 3c: DAC → ADC at 0 V ──────────────────────────────────────
                def t_dac_zero():
                    self._ctrl.set_dac(self._dac_ch, 0.0)
                    time.sleep(0.05)
                    v = self._ctrl.get_adc(self._adc_ch)
                    ok = abs(v) < 0.3
                    return ok, f"wrote 0.000V   read {v:+.3f}V"
                total += 1
                if self._step("DAC→ADC loopback 0V", t_dac_zero):
                    passed += 1

                # ── Test 4: Digital output set/get round-trip ───────────────────────
                def t_digout():
                    # VB6 only uses relay bits 0..5, so keep test patterns within 0x00..0x3F.
                    initial = self._ctrl.get_digout() & 0x3F
                    results = []
                    ok = True
                    for pattern in (0x2A, 0x15, 0x00):
                        self._ctrl.set_digout(pattern)
                        time.sleep(0.02)
                        got = self._ctrl.get_digout() & 0x3F
                        ok = ok and (got == pattern)
                        results.append(f"set 0x{pattern:02X} got 0x{got:02X}")
                    self._ctrl.set_digout(initial)
                    return ok, " | ".join(results) + f" | restored 0x{initial:02X}"
                total += 1
                if self._step("Digout set/get", t_digout):
                    passed += 1

                # ── Test 5: PAR write/read round-trip ───────────────────────────────
                def t_par():
                    self._ctrl.set_par(79, 0xDEAD)
                    got = self._ctrl.get_par(79)
                    ok = got == 0xDEAD
                    self._ctrl.set_par(79, 0)
                    return ok, f"wrote 0xDEAD={57005}  read {got}"
                total += 1
                if self._step("PAR[79] write/read", t_par):
                    passed += 1

                # ── Test 6: FPAR write/read round-trip ──────────────────────────────
                def t_fpar():
                    import ctypes
                    test_val = 3.14159
                    self._ctrl.set_fpar(79, test_val)
                    got = self._ctrl.get_fpar(79)
                    self._ctrl.set_fpar(79, 0.0)
                    ok = abs(got - test_val) < 0.001
                    return ok, f"wrote {test_val:.5f}  read {got:.5f}  (Δ={got-test_val:.6f})"
                total += 1
                if self._step("FPAR[79] write/read", t_fpar):
                    passed += 1

            if self._stop:
                raise InterruptedError("Self-test stopped; output cleanup verified.")
            self.all_done.emit(passed, total)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.settled.emit()


# ---------------------------------------------------------------------------
# USB presence check (no DLL required)
# ---------------------------------------------------------------------------

def _check_adwin_usb_present() -> bool:
    """Return True if an ADwin USB device is listed in Windows Device Manager.

    Uses ``pnputil`` (built into Windows Vista+) — no extra packages needed.
    Falls back to True (assume present) if the check cannot be run so that
    the caller still attempts a connection.
    """
    try:
        import subprocess
        result = subprocess.run(
            ["pnputil", "/enum-devices"],
            capture_output=True, text=True, timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return "adwin" in result.stdout.lower()
    except Exception:
        return True  # can't check → optimistically assume present


def _probe_adwin_device_numbers(max_device_num: int = 10) -> list[dict[str, object]]:
    """Probe candidate ADwin device numbers using the runtime DLL only.

    This is intentionally low-level diagnostic logic. It does not assume that
    a nonzero ``ADTest_Version`` return means success; it also inspects the
    ADwin error channel after each call.
    """
    dll_path = _find_adwin_dll()
    if not dll_path:
        raise AdwinError("ADwin runtime DLL not found. Install the ADwin driver first.")

    try:
        dll = ctypes.WinDLL(dll_path)
    except OSError as exc:
        raise AdwinError(f"Unable to load {dll_path}: {exc}") from exc

    test_version = dll.ADTest_Version
    test_version.argtypes = [ctypes.c_int, ctypes.c_int]
    test_version.restype = ctypes.c_int

    get_digout = dll.Get_Digout
    get_digout.argtypes = [ctypes.c_int]
    get_digout.restype = ctypes.c_long

    get_error_code = dll.ADGetErrorCode
    get_error_code.argtypes = []
    get_error_code.restype = ctypes.c_long

    get_error_text = dll.ADGetErrorText
    get_error_text.argtypes = [ctypes.c_long, ctypes.c_char_p, ctypes.c_long]
    get_error_text.restype = ctypes.c_long

    def read_error() -> tuple[int, str]:
        code = int(get_error_code())
        if code == 0:
            return 0, ""
        buf = ctypes.create_string_buffer(512)
        get_error_text(code, buf, len(buf))
        return code, buf.value.decode(errors="replace").strip()

    results: list[dict[str, object]] = []
    for device_num in range(1, max_device_num + 1):
        version_raw = int(test_version(device_num, 0))
        version_err_code, version_err_text = read_error()

        digout_raw = int(get_digout(device_num))
        digout_err_code, digout_err_text = read_error()

        errors: list[str] = []
        if version_err_code != 0:
            errors.append(f"Test_Version: {version_err_text or f'error {version_err_code}'}")
        if digout_err_code != 0:
            errors.append(f"Get_Digout: {digout_err_text or f'error {digout_err_code}'}")

        if not errors:
            status = "Booted" if version_raw != 0 else "Reachable, not booted"
            detail = "No ADwin error reported."
        elif version_err_code == 11 and digout_err_code == 11:
            status = "Unknown device"
            detail = "The device No. is not known."
        else:
            status = "Mixed / partial"
            detail = " | ".join(errors)

        results.append(
            {
                "device_num": device_num,
                "version_raw": version_raw,
                "digout_raw": digout_raw,
                "status": status,
                "detail": detail,
                "version_err_code": version_err_code,
                "digout_err_code": digout_err_code,
            }
        )

    return results


# ---------------------------------------------------------------------------
# Background connection worker
# ---------------------------------------------------------------------------

class AdwinConnectWorker(QtCore.QThread):
    """Attempts DLL load + board connection in a background thread.

    Emits
    -----
    log_msg(str)
        Progress messages for the console.
    connected(int, str)
        Board is responding: (test_version_code, btl_path_used).
        btl_path_used is "" when already booted (no reflash needed).
    failed(str, list)
        Could not connect: (human_readable_reason, list_of_suggestions).
    """

    log_msg   = QtCore.Signal(str)
    connected = QtCore.Signal(int, str)   # (version, btl_path)
    failed    = QtCore.Signal(str, list)  # (reason, suggestions)

    # Friendly hardware name hints shown in the error dialog
    _BTL_HINTS: dict[str, str] = {
        "adwin9.btl":   "ADwin Pro II  (T9 / T10)",
        "adwin10.btl":  "ADwin Pro II  (T10)",
        "adwin11.btl":  "ADwin Pro  /  Gold II  (T11)",
        "adwin12.btl":  "ADwin Pro II  (T12)",
        "adwin121.btl": "ADwin Pro II  (T12.1)",
        "adwins9.btl":  "ADwin Pro II Slot  (S9)",
    }

    def __init__(
        self,
        cfg: "AdwinCommsConfig",
        btl_override: str = "",
        force_reboot: bool = False,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._btl_override = btl_override.strip()
        self._force_reboot = force_reboot
        # ctrl is built inside run() to keep DLL load on the worker thread
        self.ctrl: AdwinAFController | None = None

    def run(self) -> None:
        self.log_msg.emit("Loading ADwin driver and probing the configured board...")
        try:
            cfg = self._cfg
            bin_folder, boot_file = _split_btl_path(self._btl_override or cfg.btl_file, cfg.bin_folder, cfg.boot_file)
            ctrl = AdwinAFController(board=AdwinBoardConfig(board_num=cfg.board_num, bin_folder=bin_folder, boot_file=boot_file))
            ctrl.board.process_file = _default_process_file() or ctrl.board.process_file
            self.ctrl = ctrl  # Recovery remains available after a partial boot.
            if self.isInterruptionRequested():
                raise InterruptedError("Connection cancelled before output initialization.")
            if self._force_reboot:
                with af_diagnostic_operation(ctrl, {"action": "explicit_board_boot", "boot_file": boot_file, "bin_folder": bin_folder}) as observations:
                    ctrl.boot_board()
                    if self.isInterruptionRequested():
                        raise InterruptedError("Connection stopped after boot; verifying outputs off.")
                    version, word = ctrl.test_version(), ctrl.get_digout()
                    if not 0 <= word <= 63:
                        raise AdwinError("Boot returned an unsupported digital output word.")
                    observations.append({"version": version, "digital_word": word})
                used_file = str(Path(bin_folder) / boot_file) if bin_folder else boot_file
            else:
                # Startup and ordinary Connect are read-only. Firmware is
                # selected explicitly; never try unrelated BTL files in turn.
                version, word = ctrl.test_version(), ctrl.get_digout()
                if not 0 <= word <= 63:
                    raise AdwinError("Probe returned an unsupported digital output word.")
                used_file = ""
            self.log_msg.emit(f"Configured board responds: version={version}, digital word=0x{word:02X}.")
            self.connected.emit(version, used_file)
        except Exception as exc:
            self.failed.emit(str(exc), ["Check the configured board, cable, driver and firmware path.",
                                       "Connect probes only; select explicit firmware boot when initialization is required.",
                                       "If an operation is unfinished, recover its original board/profile before retrying output work."])


class AdwinCommsApp(QtWidgets.QMainWindow):
    history_warning = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._cfg = _load_config()
        self._ctrl: Optional[AdwinAFController] = None
        self._booted = False
        self._history_firmware_version = None
        self._worker: Optional[SineLoopbackWorker] = None
        self._worker_thread: Optional[QtCore.QThread] = None
        self._selftest_thread: Optional[QtCore.QThread] = None
        self._selftest_worker: Optional[SelfTestWorker] = None
        self._manual_diagnostic = None
        self._close_after_cleanup = False
        self._digout_state: int = 0  # tracked locally

        # Rolling data buffers for plot
        _max = 100_000
        self._t_buf: collections.deque = collections.deque(maxlen=_max)
        self._dac_buf: collections.deque = collections.deque(maxlen=_max)
        self._adc_buf: collections.deque = collections.deque(maxlen=_max)

        self._build_ui()
        self.history_warning.connect(self._log)
        self._restore_geometry()
        self._fit_to_screen()

        # Timer to flush accumulated samples to the plot
        self._plot_timer = QtCore.QTimer(self)
        self._plot_timer.setInterval(50)
        self._plot_timer.timeout.connect(self._flush_plot)
        self._plot_timer.start()

        self._try_init_dll()

    # -----------------------------------------------------------------------
    # Connection helpers
    # -----------------------------------------------------------------------
    _connect_worker: "AdwinConnectWorker | None" = None

    def _try_init_dll(self) -> None:
        """Auto-connect at startup in a background thread — never blocks the UI."""
        self._set_boot_status("Connecting\u2026", "active")
        self._log("Auto-connecting to ADwin board\u2026")
        self._start_connect_worker(force_reboot=False, startup=True)

    def _start_connect_worker(
        self,
        force_reboot: bool = False,
        startup: bool = False,
    ) -> None:
        """Spin up an AdwinConnectWorker; wire its signals and start it."""
        # Cancel any still-running worker (guard against deleted C++ object)
        if self._connect_worker is not None:
            try:
                if self._connect_worker.isRunning():
                    self._log("A connection probe is already running.")
                    return
            except RuntimeError:
                pass  # C++ object already deleted — nothing to stop
            self._connect_worker = None

        btl_override = "" if startup else self._edit_btl.text().strip()
        worker = AdwinConnectWorker(
            cfg=self._cfg,
            btl_override=btl_override,
            force_reboot=force_reboot,
            parent=self,
        )
        worker.log_msg.connect(self._log)
        worker.connected.connect(self._on_connected)
        worker.failed.connect(
            lambda reason, tips: self._on_connect_failed(reason, tips, startup=startup)
        )
        worker.finished.connect(self._on_connect_settled)
        # NOTE: do NOT connect finished→deleteLater; parent=self keeps Qt ownership
        # safe, and deleteLater would invalidate the Python reference before we
        # access worker.ctrl in _on_connected.
        self._connect_worker = worker
        worker.start()

    def _on_connected(self, ver: int, btl_path: str) -> None:
        """Slot \u2014 called from worker when board is live."""
        if self._connect_worker is not None:
            self._ctrl = self._connect_worker.ctrl
        self._booted = True
        self._history_firmware_version = ver
        if ver != 0:
            self._set_boot_status(f"Connected (v{ver})", "ready")
        else:
            self._set_boot_status("Connected (I/O ready)", "ready")
        if btl_path:
            self._edit_btl.setText(btl_path)
            self._cfg.btl_file = btl_path
            _save_config(self._cfg)
        self._update_hw_enabled()

    def _on_connect_failed(
        self, reason: str, suggestions: list, *, startup: bool
    ) -> None:
        """Slot \u2014 called from worker when all connection attempts failed."""
        self._ctrl = self._connect_worker.ctrl if self._connect_worker is not None else None
        self._booted = False
        self._set_boot_status("Not connected", "error")
        first_line = reason.splitlines()[0] if reason else "Unknown error"
        self._log(f"[ERROR] {first_line}")
        self._update_hw_enabled()
        if "not found" in reason.lower() and ("dll" in reason.lower() or "adwin" in reason.lower()):
            title = "ADwin Driver Not Installed"
        elif "device manager" in reason.lower() or "usb" in reason.lower():
            title = "ADwin Board Not Detected on USB"
        elif "boot" in reason.lower():
            title = "ADwin Firmware Boot Failed"
        else:
            title = "ADwin Connection Failed"
        if not self._close_after_cleanup:
            self._show_adwin_error_dialog(title, reason, suggestions)

    def _set_boot_status(self, text: str, level: str) -> None:
        set_status_chip(self._lbl_boot_status, text, level)
        self.header.set_status(f"ADwin {text}", level)

    def _on_connect_settled(self):
        self._set_manual_binding_controls()
        if self._close_after_cleanup:
            QtCore.QTimer.singleShot(0, self.close)

    def _show_adwin_error_dialog(
        self,
        title: str,
        detail: str,
        suggestions: list,
    ) -> None:
        """Modal error dialog with structured fix instructions."""
        dlg = QtWidgets.QDialog(self)
        dlg.setObjectName("glassDialog")
        dlg.setWindowTitle(f"ADwin  \u2014  {title}")
        dlg.setMinimumWidth(540)
        dlg.setMaximumWidth(720)
        vl = QtWidgets.QVBoxLayout(dlg)
        vl.setSpacing(10)
        vl.setContentsMargins(18, 16, 18, 16)

        banner = QtWidgets.QLabel(f"\u26a0\u2009\u2009{title}")
        banner.setStyleSheet(
            "font-weight: bold; font-size: 14px; color: #b91c1c; padding-bottom: 4px;"
        )
        vl.addWidget(banner)

        if detail:
            detail_box = QtWidgets.QPlainTextEdit(detail)
            detail_box.setReadOnly(True)
            detail_box.setMaximumHeight(130)
            detail_box.setStyleSheet(
                "font-family: Consolas, monospace; font-size: 11px;"
                "background: #f8f4f4; border: 1px solid #e0c8c8; border-radius: 6px;"
            )
            vl.addWidget(detail_box)

        if suggestions:
            vl.addWidget(QtWidgets.QLabel("<b>How to fix:</b>"))
            for i, s in enumerate(suggestions, 1):
                lbl = QtWidgets.QLabel(f"  {i}.\u2002{s}")
                lbl.setWordWrap(True)
                lbl.setTextInteractionFlags(
                    QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
                )
                vl.addWidget(lbl)

        vl.addSpacing(6)
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        btns.accepted.connect(dlg.accept)
        vl.addWidget(btns)
        dlg.exec()

    def _outputs_owned(self) -> bool:
        return self._manual_diagnostic is not None and self._manual_diagnostic.active

    def _has_active_work(self) -> bool:
        return any(thread is not None and thread.isRunning() for thread in
                   (self._worker_thread, self._selftest_thread, self._connect_worker))

    def _set_manual_binding_controls(self) -> None:
        available = not self._outputs_owned() and not self._has_active_work() and not self._close_after_cleanup
        for widget in (self._spin_board, self._edit_btl, self._chk_force_reboot, self._btn_boot):
            widget.setEnabled(available)
        self._btn_recover_outputs.setEnabled(self._ctrl is not None and not self._has_active_work())

    def _manual_write(self, request, action):
        if self._has_active_work() or self._close_after_cleanup:
            raise HardwareSafetyError("Wait for the active diagnostic to settle before changing outputs.")
        if not self._outputs_owned():
            self._manual_diagnostic = ManualAdwinDiagnostic(self._ctrl)
        try:
            return self._manual_diagnostic.write(request, action)
        finally:
            self._set_manual_binding_controls()

    def _update_hw_enabled(self) -> None:
        enabled = self._ctrl is not None
        booted = enabled and self._booted
        for w in self._hw_widgets:
            w.setEnabled(enabled)
        for w in self._booted_widgets:
            w.setEnabled(booted)
        self._set_manual_binding_controls()

    # -----------------------------------------------------------------------
    # UI construction
    # -----------------------------------------------------------------------
    def _fit_to_screen(self, screen=None) -> None:
        screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        width, height = max(1, min(1680, int(area.width() * .92))), max(1, min(940, int(area.height() * .90)))
        self.setMinimumSize(min(800, width), min(620, height))
        self.setMaximumSize(area.width(), area.height())
        self.resize(width, height)
        frame = self.frameGeometry()
        self.move(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
                  max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))
        self._set_compact_layout(self.width() < 1120)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_compact_tabs"):
            self._set_compact_layout(self.width() < 1120)

    def _set_compact_layout(self, compact) -> None:
        if self._compact_layout == compact:
            return
        self._compact_layout = compact
        if compact:
            self._compact_tabs.addTab(self._controls_scroll, "Controls")
            self._compact_tabs.addTab(self._plot_card, "Plots & Diagnostics")
            self._splitter.hide()
            self._compact_tabs.show()
        else:
            while self._compact_tabs.count():
                self._compact_tabs.removeTab(0)
            self._splitter.addWidget(self._controls_scroll)
            self._splitter.addWidget(self._plot_card)
            self._compact_tabs.hide()
            self._controls_scroll.show()
            self._plot_card.show()
            self._splitter.show()
            left_w = max(560, min(640, int(self.width() * 0.44)))
            self._splitter.setSizes([left_w, max(480, self.width() - left_w)])

    def _build_ui(self) -> None:
        self.setWindowTitle("ADwin Communication Tester")
        self.setMinimumSize(960, 640)
        self.resize(1280, 800)
        self.setStyleSheet(_ADWIN_COMMS_QSS)

        # ── Root ────────────────────────────────────────────────────────────
        root = QtWidgets.QWidget()
        root_layout = QtWidgets.QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(6)
        self.header = install_glass_shell(
            self,
            root,
            title="ADwin Communication Tester",
            subtitle="Board boot, relay outputs, direct DAC/ADC and board-timed sine loopback for the AF waveform controller.",
            margins=10,
        )
        if isinstance(self.header.layout(), QtWidgets.QHBoxLayout):
            self.header.layout().setContentsMargins(14, 7, 12, 7)
        if self.centralWidget() is not None and self.centralWidget().layout() is not None:
            self.centralWidget().layout().setSpacing(6)
        # Add subtle app icon mark to the left of the glass header title
        assets_dir = Path(__file__).resolve().parent.parent / "assets"
        icon = load_app_icon("adwin_icon.png", assets_dir)
        if not icon.isNull() and isinstance(self.header.layout(), QtWidgets.QHBoxLayout):
            mark = QtWidgets.QLabel()
            mark.setPixmap(icon.pixmap(32, 32))
            mark.setFixedSize(32, 32)
            mark.setAccessibleName("ADwin Communication Tester icon")
            self.header.layout().insertWidget(0, mark)

        # Lists populated by card builders, used in _update_hw_enabled
        self._hw_widgets: list[QtWidgets.QWidget] = []
        self._booted_widgets: list[QtWidgets.QWidget] = []

        # ── Readouts and safety controls ────────────────────
        root_layout.addWidget(self._build_readout_strip())

        # ── Horizontal splitter: left = hardware controls | right = plot + diagnostics ──
        h_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        h_splitter.setHandleWidth(6)
        h_splitter.setChildrenCollapsible(False)
        self._splitter = h_splitter
        self._compact_layout = False
        self._compact_tabs = QtWidgets.QTabWidget()
        self._compact_tabs.setAccessibleName("Compact workspace view selector")
        self._compact_tabs.hide()
        root_layout.addWidget(self._compact_tabs, 1)
        root_layout.addWidget(h_splitter, 1)

        # ── LEFT: scrollable control cards (all 4 primary cards visible at 1280x800) ──
        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        left_scroll.setMinimumWidth(540)
        left_scroll.setMaximumWidth(660)
        left_container = QtWidgets.QWidget()
        ctrl_grid = QtWidgets.QGridLayout(left_container)
        ctrl_grid.setContentsMargins(2, 1, 6, 4)
        ctrl_grid.setSpacing(7)
        ctrl_grid.setColumnStretch(0, 1)
        ctrl_grid.setColumnStretch(1, 1)
        left_scroll.setWidget(left_container)

        # Row 0: Board Config | Relay Test
        ctrl_grid.addWidget(self._build_board_card(), 0, 0)
        ctrl_grid.addWidget(self._build_relay_card(), 0, 1)
        # Row 1: Direct DAC / ADC (spans both columns)
        ctrl_grid.addWidget(self._build_dac_adc_card(), 1, 0, 1, 2)
        # Row 2: Sine Loopback Test (spans both columns)
        ctrl_grid.addWidget(self._build_siggen_card(), 2, 0, 1, 2)
        # Row 3: Device # Diagnostics (troubleshooting — expands cleanly on tall screens)
        ctrl_grid.addWidget(self._build_device_diag_card(), 3, 0, 1, 2)
        ctrl_grid.setRowStretch(3, 1)

        # ── RIGHT: vertical splitter — dominant plot (top) + Console/Self-Test tabs (bottom) ──
        v_splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        v_splitter.setHandleWidth(6)
        v_splitter.setChildrenCollapsible(False)

        v_splitter.addWidget(self._build_plot_panel())
        v_splitter.addWidget(self._build_diagnostics_tabs_panel())

        # Plot ~63%, Console / Self-Test tabs ~37%
        v_splitter.setSizes([460, 260])
        v_splitter.setStretchFactor(0, 3)
        v_splitter.setStretchFactor(1, 2)

        self._controls_scroll = left_scroll
        self._plot_card = v_splitter
        h_splitter.addWidget(left_scroll)
        h_splitter.addWidget(v_splitter)

        h_splitter.setSizes([585, 675])
        h_splitter.setStretchFactor(0, 0)
        h_splitter.setStretchFactor(1, 1)

    # ── Readouts & always-visible safety controls ─────────────────────────
    def _build_readout_strip(self) -> QtWidgets.QFrame:
        strip = QtWidgets.QFrame()
        strip.setObjectName("telemetryStrip")
        apply_glass_shadow(strip, blur=20, offset_y=4, alpha=24)
        lay = QtWidgets.QHBoxLayout(strip)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(8)

        def make_cell(key_text: str, value_widget: QtWidgets.QWidget) -> QtWidgets.QFrame:
            cell = QtWidgets.QFrame()
            cell.setObjectName("telemetryCell")
            cl = QtWidgets.QVBoxLayout(cell)
            cl.setContentsMargins(9, 3, 9, 3)
            cl.setSpacing(0)
            k = QtWidgets.QLabel(key_text)
            k.setObjectName("telemetryKey")
            cl.addWidget(k)
            cl.addWidget(value_widget)
            return cell

        self._lbl_digout = QtWidgets.QLabel("Digout: 0x00")
        self._lbl_digout.setObjectName("digoutBadge")
        self._lbl_digout.setAccessibleName("Digital output hex word")
        lay.addWidget(make_cell("DIGITAL OUTPUTS", self._lbl_digout))

        self._lbl_adc_result = QtWidgets.QLabel("—  V")
        self._lbl_adc_result.setObjectName("adcReadout")
        self._lbl_adc_result.setAccessibleName("Latest direct ADC voltage reading")
        lay.addWidget(make_cell("LAST ADC READ", self._lbl_adc_result))

        lay.addStretch(1)

        # Always-visible abort / output-recovery controls
        self._btn_stop_sig = QtWidgets.QPushButton("■  Stop Capture")
        self._btn_stop_sig.setObjectName("safetyStop")
        self._btn_stop_sig.setEnabled(False)
        self._btn_stop_sig.setToolTip("Request cancellation of the active ADwin sine loopback capture.")
        self._btn_stop_sig.setAccessibleName("Stop active sine loopback capture")
        self._btn_stop_sig.clicked.connect(self._stop_sig)
        lay.addWidget(self._btn_stop_sig)

        self._btn_recover_outputs = QtWidgets.QPushButton("Recover Outputs Off")
        self._btn_recover_outputs.setObjectName("safetyRecover")
        self._btn_recover_outputs.setToolTip(
            "Stop ADwin processes, zero both DAC outputs, clear all relays, and release manual output ownership."
        )
        self._btn_recover_outputs.setAccessibleName(
            "Recover ADwin outputs off, zero DACs and clear relays"
        )
        self._btn_recover_outputs.clicked.connect(self._all_relays_off)
        self._booted_widgets.append(self._btn_recover_outputs)
        lay.addWidget(self._btn_recover_outputs)

        return strip

    # ── Card helpers ─────────────────────────────────────────────────────────
    @staticmethod
    def _card(title: str) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        apply_glass_shadow(frame, blur=22, offset_y=5, alpha=26)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(11, 8, 11, 9)
        layout.setSpacing(5)
        lbl = QtWidgets.QLabel(title)
        lbl.setObjectName("cardTitle")
        layout.addWidget(lbl)
        return frame, layout

    @staticmethod
    def _row(*widgets: QtWidgets.QWidget) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        for ww in widgets:
            h.addWidget(ww)
        return w

    # ── Board card ───────────────────────────────────────────────────────────
    def _build_board_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Board Configuration")

        # Board number
        row_b = QtWidgets.QHBoxLayout()
        row_b.setSpacing(6)
        lbl_board = QtWidgets.QLabel("Board #:")
        lbl_board.setObjectName("fieldLabel")
        row_b.addWidget(lbl_board)
        self._spin_board = QtWidgets.QSpinBox()
        self._spin_board.setRange(1, 10)
        self._spin_board.setValue(self._cfg.board_num)
        self._spin_board.setFixedWidth(64)
        self._spin_board.setToolTip("ADwin device number (1–10; almost always 1)")
        self._spin_board.setAccessibleName("ADwin board number, 1 to 10")
        lbl_board.setBuddy(self._spin_board)
        row_b.addWidget(self._spin_board)
        row_b.addStretch(1)
        layout.addLayout(row_b)

        # BTL file — single path that identifies both the folder and the firmware file
        auto_folder = _find_adwin_btl_folder()
        default_btl = str(Path(auto_folder) / "ADwin9.btl") if auto_folder else ""
        stored = self._cfg.btl_file or (
            str(Path(self._cfg.bin_folder) / self._cfg.boot_file)
            if self._cfg.bin_folder else default_btl
        )
        lbl_btl = QtWidgets.QLabel("BTL firmware file:")
        lbl_btl.setObjectName("fieldLabel")
        layout.addWidget(lbl_btl)
        row_btl = QtWidgets.QHBoxLayout()
        row_btl.setSpacing(6)
        self._edit_btl = QtWidgets.QLineEdit(stored)
        self._edit_btl.setMinimumWidth(110)
        self._edit_btl.setPlaceholderText(
            default_btl if default_btl else "e.g. C:\\ADwin\\BTL\\ADwin9.btl"
        )
        self._edit_btl.setToolTip(
            "Full path to the ADwin firmware boot file (.btl).\n"
            "Typically C:\\ADwin\\BTL\\ADwin9.btl"
        )
        self._edit_btl.setAccessibleName("ADwin BTL firmware file path")
        lbl_btl.setBuddy(self._edit_btl)
        row_btl.addWidget(self._edit_btl, 1)
        self._btn_browse_btl = QtWidgets.QPushButton("Browse…")
        self._btn_browse_btl.setObjectName("compactBtn")
        self._btn_browse_btl.setAccessibleName("Browse for ADwin BTL firmware file")
        self._btn_browse_btl.clicked.connect(self._browse_btl)
        row_btl.addWidget(self._btn_browse_btl)
        layout.addLayout(row_btl)

        self._chk_force_reboot = QtWidgets.QCheckBox("Force reboot (reflash firmware)")
        self._chk_force_reboot.setToolTip(
            "Always call ADboot even if the board is already running.\n"
            "Only needed after a firmware upgrade or a hardware reset."
        )
        self._chk_force_reboot.setAccessibleName("Force reboot and reflash ADwin firmware")
        layout.addWidget(self._chk_force_reboot)

        # Boot + Self-test action row
        row_actions = QtWidgets.QHBoxLayout()
        row_actions.setSpacing(6)
        self._btn_boot = QtWidgets.QPushButton("Connect / Boot")
        self._btn_boot.setObjectName("accent")
        self._btn_boot.setToolTip(
            "Probe the configured board without changing outputs.\n"
            "Select Force reboot to explicitly boot the configured firmware and verify outputs off."
        )
        self._btn_boot.setAccessibleName("Connect or boot ADwin board")
        self._btn_boot.clicked.connect(self._boot_board)
        row_actions.addWidget(self._btn_boot, 1)

        self._btn_selftest = QtWidgets.QPushButton("Run Self-Test")
        self._btn_selftest.setObjectName("compactBtn")
        self._btn_selftest.setToolTip(
            "Runs automated hardware verification tests.\n"
            "Requires: board booted + DAC→ADC loopback cable."
        )
        self._btn_selftest.setAccessibleName("Run ADwin hardware self-test")
        self._btn_selftest.clicked.connect(self._run_selftest)
        self._booted_widgets.append(self._btn_selftest)
        row_actions.addWidget(self._btn_selftest, 1)
        layout.addLayout(row_actions)

        # Connection status chip
        self._lbl_boot_status = QtWidgets.QLabel()
        self._lbl_boot_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
        )
        set_status_chip(self._lbl_boot_status, "Not connected")
        layout.addWidget(self._lbl_boot_status)
        layout.addStretch(1)

        return frame

    # ── Relay card ───────────────────────────────────────────────────────────
    def _build_relay_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Relay Test (Digital Outputs)")

        info = QtWidgets.QLabel(
            "Boot the board, then toggle relays below.\n"
            "Verify physically by watching the relay box LEDs."
        )
        info.setWordWrap(True)
        info.setObjectName("hint")
        layout.addWidget(info)

        # 6 toggle buttons (bits 0–5)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(4)
        self._relay_btns: list[QtWidgets.QPushButton] = []
        for bit in range(6):
            btn = QtWidgets.QPushButton()
            btn.setCheckable(True)
            btn.setChecked(False)
            btn.setToolTip(f"Toggle digital output bit {bit}")
            btn.setMinimumHeight(33)
            btn.setObjectName("relayToggle")
            btn.toggled.connect(lambda checked, b=bit: self._relay_toggled(b, checked))
            self._relay_btns.append(btn)
            self._booted_widgets.append(btn)
            grid.addWidget(btn, bit // 2, bit % 2)
            self._update_relay_button(bit)
        layout.addLayout(grid)

        self._btn_read_dig = QtWidgets.QPushButton("Read State")
        self._btn_read_dig.setObjectName("compactBtn")
        self._btn_read_dig.setAccessibleName("Read digital output relay state")
        self._btn_read_dig.clicked.connect(self._read_digout)
        self._booted_widgets.append(self._btn_read_dig)
        layout.addWidget(self._btn_read_dig, alignment=QtCore.Qt.AlignRight)

        return frame

    # ── Device-number diagnostics card ─────────────────────────────────────
    def _build_device_diag_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Device # Diagnostics")

        info = QtWidgets.QLabel(
            "Scans candidate ADwin device numbers (1–10) using the DLL only. "
            "Valid devices report no ADwin error (ADTest_Version alone can return nonzero on unknown devices)."
        )
        info.setWordWrap(True)
        info.setObjectName("hint")
        layout.addWidget(info)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self._btn_diag_scan = QtWidgets.QPushButton("Scan 1–10")
        self._btn_diag_scan.setObjectName("compactBtn")
        self._btn_diag_scan.setAccessibleName("Scan ADwin device numbers 1 through 10")
        self._btn_diag_scan.clicked.connect(self._scan_device_numbers)
        row.addWidget(self._btn_diag_scan)

        self._btn_diag_apply = QtWidgets.QPushButton("Use Selected #")
        self._btn_diag_apply.setObjectName("compactBtn")
        self._btn_diag_apply.setEnabled(False)
        self._btn_diag_apply.setAccessibleName("Apply selected ADwin device number")
        self._btn_diag_apply.clicked.connect(self._apply_selected_device_number)
        row.addWidget(self._btn_diag_apply)
        row.addStretch(1)

        self._lbl_diag_summary = QtWidgets.QLabel("No scan run yet.")
        self._lbl_diag_summary.setObjectName("hint")
        self._lbl_diag_summary.setAccessibleName("Device number scan summary")
        row.addWidget(self._lbl_diag_summary)
        layout.addLayout(row)

        self._tbl_diag = QtWidgets.QTableWidget(0, 5)
        self._tbl_diag.setAccessibleName("ADwin device number diagnostic scan table")
        self._tbl_diag.setHorizontalHeaderLabels(["Dev #", "Test", "DigOut", "Status", "Detail"])
        self._tbl_diag.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self._tbl_diag.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self._tbl_diag.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self._tbl_diag.setAlternatingRowColors(True)
        self._tbl_diag.setMinimumHeight(140)
        self._tbl_diag.verticalHeader().setVisible(False)
        self._tbl_diag.horizontalHeader().setStretchLastSection(True)
        self._tbl_diag.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self._tbl_diag.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self._tbl_diag.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self._tbl_diag.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self._tbl_diag.itemSelectionChanged.connect(self._update_device_diag_buttons)
        self._tbl_diag.itemDoubleClicked.connect(lambda _item: self._apply_selected_device_number())
        layout.addWidget(self._tbl_diag)

        return frame

    # ── Direct DAC / ADC card ────────────────────────────────────────────────
    def _build_dac_adc_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Direct DAC / ADC")

        note = QtWidgets.QLabel(
            "No process file required — works immediately after board boot.\n"
            "Manual outputs remain owned until Recover Outputs Off verifies cleanup."
        )
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 1, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(5)

        # Row 0: Direct DAC write
        lbl_dac_ch = QtWidgets.QLabel("DAC Ch:")
        lbl_dac_ch.setObjectName("fieldLabel")
        self._spin_dac_direct = QtWidgets.QSpinBox()
        self._spin_dac_direct.setRange(1, 2)
        self._spin_dac_direct.setValue(self._cfg.dac_chan_direct)
        self._spin_dac_direct.setFixedWidth(64)
        self._spin_dac_direct.setAccessibleName("Direct DAC channel, 1 to 2")
        self._spin_dac_direct.setToolTip("DAC output channel (1–2)")
        lbl_dac_ch.setBuddy(self._spin_dac_direct)

        lbl_dac_v = QtWidgets.QLabel("Output (V):")
        lbl_dac_v.setObjectName("fieldLabel")
        self._spin_dac_v = QtWidgets.QDoubleSpinBox()
        self._spin_dac_v.setRange(-10.0, 10.0)
        self._spin_dac_v.setDecimals(3)
        self._spin_dac_v.setSingleStep(0.1)
        self._spin_dac_v.setFixedWidth(120)
        self._spin_dac_v.setAccessibleName("Direct DAC output voltage in volts, minus 10 to plus 10")
        self._spin_dac_v.setToolTip("DAC output setpoint in volts (−10.000 V to +10.000 V)")
        lbl_dac_v.setBuddy(self._spin_dac_v)

        lbl_dac_range = QtWidgets.QLabel("±10 V")
        lbl_dac_range.setObjectName("rangeHint")

        self._btn_write_dac = QtWidgets.QPushButton("Write DAC")
        self._btn_write_dac.setObjectName("compactBtn")
        self._btn_write_dac.setMinimumWidth(94)
        self._btn_write_dac.setAccessibleName("Write direct DAC output voltage")
        self._btn_write_dac.clicked.connect(self._write_dac)
        self._booted_widgets.append(self._btn_write_dac)

        grid.addWidget(lbl_dac_ch, 0, 0)
        grid.addWidget(self._spin_dac_direct, 0, 1)
        grid.addWidget(lbl_dac_v, 0, 2)
        grid.addWidget(self._spin_dac_v, 0, 3)
        grid.addWidget(lbl_dac_range, 0, 4)
        grid.addWidget(self._btn_write_dac, 0, 6)

        # Row 1: Direct ADC read
        lbl_adc_ch = QtWidgets.QLabel("ADC Ch:")
        lbl_adc_ch.setObjectName("fieldLabel")
        self._spin_adc_direct = QtWidgets.QSpinBox()
        self._spin_adc_direct.setRange(1, 16)
        self._spin_adc_direct.setValue(self._cfg.adc_chan_direct)
        self._spin_adc_direct.setFixedWidth(64)
        self._spin_adc_direct.setAccessibleName("Direct ADC channel, 1 to 16")
        self._spin_adc_direct.setToolTip("ADC input channel (1–16)")
        lbl_adc_ch.setBuddy(self._spin_adc_direct)

        lbl_adc_range = QtWidgets.QLabel("Approx. ±10 V")
        lbl_adc_range.setObjectName("rangeHint")

        self._btn_read_adc = QtWidgets.QPushButton("Read ADC")
        self._btn_read_adc.setObjectName("compactBtn")
        self._btn_read_adc.setMinimumWidth(94)
        self._btn_read_adc.setAccessibleName("Read direct ADC input voltage")
        self._btn_read_adc.clicked.connect(self._read_adc)
        self._booted_widgets.append(self._btn_read_adc)

        grid.addWidget(lbl_adc_ch, 1, 0)
        grid.addWidget(self._spin_adc_direct, 1, 1)
        grid.addWidget(lbl_adc_range, 1, 2, 1, 3)
        grid.addWidget(self._btn_read_adc, 1, 6)
        grid.setColumnStretch(5, 1)
        layout.addLayout(grid)

        return frame

    # ── Signal generation card ───────────────────────────────────────────────
    def _build_siggen_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Sine Loopback Test")

        warn = QtWidgets.QLabel(
            "⚠  Do NOT connect coils or amplifier. "
            "Connect DAC output → ADC input with a short BNC cable only."
        )
        warn.setWordWrap(True)
        warn.setAccessibleName("Sine loopback safety warning")
        set_status_chip(warn, warn.text(), "warning")
        layout.addWidget(warn)

        # Horizontal split: waveform parameters on the left, channels + run on the right
        content_row = QtWidgets.QHBoxLayout()
        content_row.setSpacing(14)
        content_row.setContentsMargins(0, 2, 0, 0)

        # ── Left: waveform parameters (form layout with readable units) ────
        left_form = QtWidgets.QFormLayout()
        left_form.setSpacing(4)
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        left_form.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)

        self._spin_freq = QtWidgets.QDoubleSpinBox()
        self._spin_freq.setRange(0.1, 10000.0)
        self._spin_freq.setDecimals(1)
        self._spin_freq.setSingleStep(0.5)
        self._spin_freq.setValue(self._cfg.sig_freq)
        self._spin_freq.setSuffix(" Hz")
        self._spin_freq.setMinimumWidth(108)
        self._spin_freq.setAccessibleName("Sine loopback frequency in hertz, 0.1 to 10000")
        left_form.addRow("Frequency:", self._spin_freq)

        self._spin_amp = QtWidgets.QDoubleSpinBox()
        self._spin_amp.setRange(0.001, 9.999)
        self._spin_amp.setDecimals(3)
        self._spin_amp.setValue(self._cfg.sig_amp)
        self._spin_amp.setSuffix(" V")
        self._spin_amp.setMinimumWidth(108)
        self._spin_amp.setAccessibleName("Sine loopback amplitude in volts, 0.001 to 9.999")
        left_form.addRow("Amplitude:", self._spin_amp)

        self._spin_dur = QtWidgets.QDoubleSpinBox()
        self._spin_dur.setRange(0.1, 3600.0)
        self._spin_dur.setDecimals(1)
        self._spin_dur.setValue(self._cfg.sig_duration)
        self._spin_dur.setSuffix(" s")
        self._spin_dur.setMinimumWidth(108)
        self._spin_dur.setAccessibleName("Sine loopback duration in seconds, 0.1 to 3600")
        left_form.addRow("Duration:", self._spin_dur)

        self._spin_iorate = QtWidgets.QDoubleSpinBox()
        self._spin_iorate.setRange(1.0, 50000.0)
        self._spin_iorate.setDecimals(0)
        self._spin_iorate.setSingleStep(100.0)
        self._spin_iorate.setValue(self._cfg.sig_io_rate)
        self._spin_iorate.setSuffix(" Hz")
        self._spin_iorate.setMinimumWidth(108)
        self._spin_iorate.setAccessibleName("ADwin IO rate in hertz, 1 to 50000")
        left_form.addRow("IO Rate:", self._spin_iorate)

        content_row.addLayout(left_form, 1)

        # ── Right: channels, sampling readout, run control & status ────────
        right_vlay = QtWidgets.QVBoxLayout()
        right_vlay.setSpacing(5)
        right_vlay.setContentsMargins(0, 0, 0, 0)

        ch_row = QtWidgets.QHBoxLayout()
        ch_row.setSpacing(5)
        lbl_dac_s = QtWidgets.QLabel("DAC Ch:")
        lbl_dac_s.setObjectName("fieldLabel")
        ch_row.addWidget(lbl_dac_s)
        self._spin_dac_sig = QtWidgets.QSpinBox()
        self._spin_dac_sig.setRange(1, 2)
        self._spin_dac_sig.setValue(self._cfg.dac_chan_sig)
        self._spin_dac_sig.setFixedWidth(62)
        self._spin_dac_sig.setAccessibleName("Sine loopback DAC channel, 1 to 2")
        lbl_dac_s.setBuddy(self._spin_dac_sig)
        ch_row.addWidget(self._spin_dac_sig)
        ch_row.addSpacing(4)
        lbl_adc_s = QtWidgets.QLabel("ADC Ch:")
        lbl_adc_s.setObjectName("fieldLabel")
        ch_row.addWidget(lbl_adc_s)
        self._spin_adc_sig = QtWidgets.QSpinBox()
        self._spin_adc_sig.setRange(1, 16)
        self._spin_adc_sig.setValue(self._cfg.adc_chan_sig)
        self._spin_adc_sig.setFixedWidth(62)
        self._spin_adc_sig.setAccessibleName("Sine loopback ADC channel, 1 to 16")
        lbl_adc_s.setBuddy(self._spin_adc_sig)
        ch_row.addWidget(self._spin_adc_sig)
        ch_row.addStretch(1)
        right_vlay.addLayout(ch_row)

        self._lbl_sig_hint = QtWidgets.QLabel()
        self._lbl_sig_hint.setWordWrap(True)
        self._lbl_sig_hint.setObjectName("hint")
        self._lbl_sig_hint.setAccessibleName("Sine loopback sampling density assessment")
        right_vlay.addWidget(self._lbl_sig_hint)

        self._spin_freq.valueChanged.connect(self._update_sig_hint)
        self._spin_iorate.valueChanged.connect(self._update_sig_hint)
        self._update_sig_hint()

        self._btn_run_sig = QtWidgets.QPushButton("▶  Run Sine Loopback")
        self._btn_run_sig.setObjectName("accent")
        self._btn_run_sig.setAccessibleName("Run ADwin sine loopback capture")
        self._btn_run_sig.clicked.connect(self._run_sig)
        self._booted_widgets.append(self._btn_run_sig)
        right_vlay.addWidget(self._btn_run_sig)

        self._lbl_sig_status = QtWidgets.QLabel("Idle")
        self._lbl_sig_status.setObjectName("hint")
        self._lbl_sig_status.setWordWrap(True)
        self._lbl_sig_status.setAccessibleName("Sine loopback status")
        right_vlay.addWidget(self._lbl_sig_status)
        right_vlay.addStretch(1)

        content_row.addLayout(right_vlay, 1)
        layout.addLayout(content_row)

        return frame

    # ── Bottom-right Diagnostics & Activity tabs card ────────────────────────
    def _build_diagnostics_tabs_panel(self) -> QtWidgets.QFrame:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        apply_glass_shadow(frame, blur=24, offset_y=6, alpha=28)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        self._diag_tabs = QtWidgets.QTabWidget()
        self._diag_tabs.setObjectName("diagTabs")
        self._diag_tabs.setAccessibleName("Activity console and self-test results")

        # Tab 0: Console Log
        console_tab = QtWidgets.QWidget()
        console_lay = QtWidgets.QVBoxLayout(console_tab)
        console_lay.setContentsMargins(0, 6, 0, 0)
        console_lay.setSpacing(5)
        self._console = QtWidgets.QPlainTextEdit()
        self._console.setReadOnly(True)
        self._console.setMinimumHeight(80)
        self._console.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding
        )
        self._console.setObjectName("console")
        self._console.setPlaceholderText(
            "Timestamped ADwin driver, relay, direct DAC/ADC, self-test, and loopback events will appear here."
        )
        self._console.setAccessibleName("ADwin activity console log")
        console_lay.addWidget(self._console, 1)
        console_footer = QtWidgets.QHBoxLayout()
        console_hint = QtWidgets.QLabel("Timestamped driver, relay, DAC/ADC, and capture events.")
        console_hint.setObjectName("hint")
        console_footer.addWidget(console_hint, 1)
        self._btn_clear_console = QtWidgets.QPushButton("Clear Console")
        self._btn_clear_console.setObjectName("compactBtn")
        self._btn_clear_console.setAccessibleName("Clear console log")
        self._btn_clear_console.clicked.connect(self._console.clear)
        console_footer.addWidget(self._btn_clear_console)
        console_lay.addLayout(console_footer)
        self._diag_tabs.addTab(console_tab, "Console Log")

        # Tab 1: Hardware Self-Test Results
        selftest_tab = QtWidgets.QWidget()
        selftest_lay = QtWidgets.QVBoxLayout(selftest_tab)
        selftest_lay.setContentsMargins(0, 6, 0, 0)
        selftest_lay.setSpacing(5)
        self._lbl_selftest_summary = QtWidgets.QLabel()
        self._lbl_selftest_summary.setWordWrap(True)
        self._lbl_selftest_summary.setAccessibleName("Hardware self-test summary")
        set_status_chip(self._lbl_selftest_summary, "Not run yet — click Run Self-Test in Board Configuration after booting.")
        selftest_lay.addWidget(self._lbl_selftest_summary)
        self._selftest_list = QtWidgets.QListWidget()
        self._selftest_list.setMinimumHeight(60)
        self._selftest_list.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding
        )
        self._selftest_list.setFont(QtGui.QFont("Consolas", 9))
        self._selftest_list.setAccessibleName("Hardware self-test step results")
        selftest_lay.addWidget(self._selftest_list, 1)
        self._diag_tabs.addTab(selftest_tab, "Hardware Self-Test Results")

        layout.addWidget(self._diag_tabs, 1)
        return frame

    # ── Plot panel ───────────────────────────────────────────────────────────
    def _build_plot_panel(self) -> QtWidgets.QWidget:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        apply_glass_shadow(frame, blur=24, offset_y=6, alpha=28)
        vlay = QtWidgets.QVBoxLayout(frame)
        vlay.setContentsMargins(12, 10, 12, 10)
        vlay.setSpacing(6)

        title_row = QtWidgets.QHBoxLayout()
        title_row.setSpacing(6)
        plot_title = QtWidgets.QLabel("Loopback Signal Plot")
        plot_title.setObjectName("cardTitle")
        title_row.addWidget(plot_title)
        title_row.addStretch(1)
        self._btn_save_plot = QtWidgets.QPushButton("Save Plot")
        self._btn_save_plot.setObjectName("compactBtn")
        self._btn_save_plot.setMinimumWidth(84)
        self._btn_save_plot.setAccessibleName("Save loopback plot image")
        self._btn_save_plot.clicked.connect(self._save_plot_image)
        title_row.addWidget(self._btn_save_plot)
        self._btn_save_csv = QtWidgets.QPushButton("Save CSV")
        self._btn_save_csv.setObjectName("compactBtn")
        self._btn_save_csv.setMinimumWidth(84)
        self._btn_save_csv.setAccessibleName("Save loopback samples as CSV")
        self._btn_save_csv.clicked.connect(self._save_plot_csv)
        title_row.addWidget(self._btn_save_csv)
        self._btn_clear_plot = QtWidgets.QPushButton("Clear Plot")
        self._btn_clear_plot.setObjectName("compactBtn")
        self._btn_clear_plot.setMinimumWidth(84)
        self._btn_clear_plot.setAccessibleName("Clear loopback plot and reset axes")
        self._btn_clear_plot.clicked.connect(self._clear_plot)
        title_row.addWidget(self._btn_clear_plot)
        vlay.addLayout(title_row)

        help_lbl = QtWidgets.QLabel(
            "Left-drag to zoom box · Double-click plot to auto-rescale · "
            "Maroon = DAC output (V), Teal = ADC input (V)."
        )
        help_lbl.setWordWrap(True)
        help_lbl.setObjectName("hint")
        vlay.addWidget(help_lbl)

        plot_frame = QtWidgets.QFrame()
        plot_frame.setObjectName("plotContainer")
        plot_frame_lay = QtWidgets.QVBoxLayout(plot_frame)
        plot_frame_lay.setContentsMargins(4, 4, 4, 4)

        pg.setConfigOptions(antialias=True)
        self._plot = pg.PlotWidget()
        self._plot.setAccessibleName("Loopback signal waveform plot")
        self._plot.setAccessibleDescription(
            "Time in seconds on horizontal axis versus DAC output and ADC input voltage in volts on vertical axis."
        )
        style_glass_plot(self._plot)
        self._plot.setLabel("bottom", "Time", units="s", color=GLASS.ink)
        self._plot.setLabel("left", "Voltage", units="V", color=GLASS.ink)
        self._plot.addLegend(offset=(10, 10), labelTextColor=GLASS.ink)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.getViewBox().setMouseMode(pg.ViewBox.RectMode)
        self._plot.scene().sigMouseClicked.connect(self._on_plot_mouse_clicked)

        self._curve_dac = self._plot.plot(pen=pg.mkPen(GLASS.maroon, width=2), name="DAC out (V)")
        self._curve_adc = self._plot.plot(pen=pg.mkPen(GLASS.teal, width=2), name="ADC in (V)")

        plot_frame_lay.addWidget(self._plot)
        vlay.addWidget(plot_frame, 1)
        self._reset_plot_view()
        return frame

    # -----------------------------------------------------------------------
    # Browse helpers
    # -----------------------------------------------------------------------
    def _browse_btl(self) -> None:
        start = self._edit_btl.text() or _find_adwin_btl_folder() or ""
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select ADwin firmware file", start,
            "ADwin boot files (*.btl);;All files (*)"
        )
        if path:
            self._edit_btl.setText(path)

    def _update_device_diag_buttons(self) -> None:
        self._btn_diag_apply.setEnabled(self._tbl_diag.currentRow() >= 0)

    def _scan_device_numbers(self) -> None:
        self._log("Scanning ADwin device numbers 1..10…")
        self._btn_diag_scan.setEnabled(False)
        self._btn_diag_apply.setEnabled(False)
        self._lbl_diag_summary.setText("Scanning…")
        self._tbl_diag.setRowCount(0)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            results = _probe_adwin_device_numbers(10)
        except Exception as exc:
            self._lbl_diag_summary.setText("Scan failed")
            self._log(f"[ERROR] Device-number scan failed: {exc}")
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            self._btn_diag_scan.setEnabled(True)

        current_board = self._spin_board.value()
        selectable_rows: list[int] = []
        for row_idx, result in enumerate(results):
            self._tbl_diag.insertRow(row_idx)
            items = [
                QtWidgets.QTableWidgetItem(str(result["device_num"])),
                QtWidgets.QTableWidgetItem(str(result["version_raw"])),
                QtWidgets.QTableWidgetItem(f"0x{int(result['digout_raw']) & 0xFF:02X}"),
                QtWidgets.QTableWidgetItem(str(result["status"])),
                QtWidgets.QTableWidgetItem(str(result["detail"])),
            ]
            for col_idx, item in enumerate(items):
                self._tbl_diag.setItem(row_idx, col_idx, item)

            if result["status"] != "Unknown device":
                selectable_rows.append(row_idx)
            if int(result["device_num"]) == current_board:
                for item in items:
                    item.setBackground(QtGui.QColor("#fff7cc"))

        if selectable_rows:
            first_row = selectable_rows[0]
            self._tbl_diag.selectRow(first_row)
            candidates = ", ".join(
                str(results[idx]["device_num"]) for idx in selectable_rows
            )
            self._lbl_diag_summary.setText(f"Reachable candidates: {candidates}")
            self._log(f"Device scan complete. Reachable candidates: {candidates}")
        else:
            self._lbl_diag_summary.setText("No reachable device number found")
            self._log(
                "Device scan complete. ADwin reported 'device No. is not known' "
                "for every probed device number."
            )

        self._update_device_diag_buttons()

    def _apply_selected_device_number(self) -> None:
        if self._outputs_owned() or self._has_active_work():
            self._log("Recover outputs and wait for the active diagnostic before selecting a different board.")
            return
        row = self._tbl_diag.currentRow()
        if row < 0:
            return
        item = self._tbl_diag.item(row, 0)
        if item is None:
            return
        device_num = int(item.text())
        self._spin_board.setValue(device_num)
        self._sync_cfg()
        _save_config(self._cfg)
        self._log(f"Board # set to {device_num} from diagnostics panel.")

    def _update_relay_button(self, bit: int) -> None:
        btn = self._relay_btns[bit]
        label = self._cfg.bit_labels.get(str(bit), f"Bit {bit}")
        is_on = btn.isChecked()
        state = "ON" if is_on else "OFF"
        btn.setText(f"{label}\n{state}")
        btn.setAccessibleName(f"Relay bit {bit}: {label}, {state}")

    def _refresh_relay_buttons(self) -> None:
        for bit in range(len(self._relay_btns)):
            self._update_relay_button(bit)

    def _update_sig_hint(self) -> None:
        freq = max(self._spin_freq.value(), 0.1)
        io_rate = max(self._spin_iorate.value(), 1.0)
        points_per_cycle = io_rate / freq
        if points_per_cycle >= 40:
            quality = "smooth"
            color = "#14532d"
        elif points_per_cycle >= 20:
            quality = "usable"
            color = "#9a6700"
        else:
            quality = "jagged"
            color = "#b91c1c"
        self._lbl_sig_hint.setStyleSheet(f"color: {color}; font-weight: 600;")
        self._lbl_sig_hint.setText(
            f"{points_per_cycle:.1f} samples/cycle ({quality}). This uses the ADwin-side process, "
            f"so the requested IO rate is board-timed rather than host-polled. Aim for at least 20, "
            f"preferably 40+, for a smooth plotted sine."
        )

    # -----------------------------------------------------------------------
    # Board operations
    # -----------------------------------------------------------------------
    def _apply_board_cfg(self) -> None:
        if self._outputs_owned() or self._has_active_work():
            self._log("Recover manual outputs or wait for the active operation before changing board settings.")
            return False
        if self._ctrl is None:
            return True
        self._ctrl.board.board_num = self._spin_board.value()
        btl = self._edit_btl.text().strip()
        bin_folder, boot_file = _split_btl_path(btl, "", "ADwin9.btl")
        self._ctrl.board.bin_folder = bin_folder
        self._ctrl.board.boot_file = boot_file
        return True

    def _boot_board(self) -> None:
        """Connect / Boot button handler — launches background worker."""
        if not self._apply_board_cfg():
            return
        force = self._chk_force_reboot.isChecked()
        self._set_boot_status("Connecting…", "active")
        self._log(f"{'Force-rebooting' if force else 'Connecting to'} ADwin board…")
        self._start_connect_worker(force_reboot=force, startup=False)

    # -----------------------------------------------------------------------
    # Relay operations
    # -----------------------------------------------------------------------
    def _relay_toggled(self, bit: int, checked: bool) -> None:
        if not self._booted or self._ctrl is None:
            return
        prev_state = self._digout_state
        if checked:
            self._digout_state |= (1 << bit)
        else:
            self._digout_state &= ~(1 << bit)
        self._digout_state &= 0x3F
        try:
            target = self._digout_state
            def write():
                self._ctrl.set_digout(target)
                actual = self._ctrl.get_digout()
                if actual != target:
                    raise AdwinError("Manual relay readback did not match the requested word.")
                return actual
            self._manual_write({"action": "digital_output", "word": target}, write)
            self._lbl_digout.setText(f"Digout: 0x{self._digout_state:02X}")
            label = self._cfg.bit_labels.get(str(bit), f"Bit {bit}")
            self._log(f"Bit {bit} ({label}) → {'ON' if checked else 'OFF'}  (word=0x{self._digout_state:02X})")
            self._refresh_relay_buttons()
        except Exception as exc:
            self._digout_state = prev_state
            btn = self._relay_btns[bit]
            btn.blockSignals(True)
            btn.setChecked(bool(prev_state & (1 << bit)))
            btn.blockSignals(False)
            self._refresh_relay_buttons()
            self._log(f"[ERROR] {exc}")

    def _read_digout(self) -> None:
        if self._ctrl is None:
            return
        try:
            raw_val = self._ctrl.get_digout()
            val = raw_val & 0x3F
            self._digout_state = val
            self._lbl_digout.setText(f"Digout: 0x{val:02X}")
            if raw_val != val:
                self._log(
                    f"Read digout → raw 0x{raw_val:02X}; using relay bits 0..5 only → 0x{val:02X}"
                )
            else:
                self._log(f"Read digout → 0x{val:02X} (binary: {val:08b})")
            # Sync toggle buttons without re-triggering hardware writes
            for bit, btn in enumerate(self._relay_btns):
                btn.blockSignals(True)
                btn.setChecked(bool(val & (1 << bit)))
                btn.blockSignals(False)
            self._refresh_relay_buttons()
        except AdwinError as exc:
            self._log(f"[ERROR] {exc}")

    def _all_relays_off(self) -> None:
        if self._ctrl is None:
            return
        if self._has_active_work():
            self._log("Stop the active diagnostic and wait for cleanup before recovering outputs.")
            return
        try:
            if self._outputs_owned():
                self._manual_diagnostic.close()
                self._manual_diagnostic = None
            else:
                recover_af_diagnostic(self._ctrl)
            self._digout_state = 0
            self._lbl_digout.setText("Digout: 0x00")
            for btn in self._relay_btns:
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
            self._refresh_relay_buttons()
            self._log("Processes stopped, both DAC outputs zeroed and relay clear verified.")
        except Exception as exc:
            self._log(f"[ERROR] {exc}")
        finally:
            self._set_manual_binding_controls()

    # -----------------------------------------------------------------------
    # Direct DAC / ADC
    # -----------------------------------------------------------------------
    def _write_dac(self) -> None:
        if self._ctrl is None or not self._booted:
            return
        ch = self._spin_dac_direct.value()
        v = self._spin_dac_v.value()
        try:
            self._manual_write({"action": "dac_output", "channel": ch, "voltage": v}, lambda: self._ctrl.set_dac(ch, v))
            self._log(f"DAC ch{ch} → {v:+.3f} V")
        except Exception as exc:
            self._log(f"[ERROR] {exc}")

    def _read_adc(self) -> None:
        if self._ctrl is None:
            return
        ch = self._spin_adc_direct.value()
        try:
            v = self._ctrl.get_adc(ch)
            if self._outputs_owned():
                self._manual_diagnostic.observe({"action": "adc_readback", "channel": ch, "voltage": v})
            self._lbl_adc_result.setText(f"{v:+.4f} V")
            self._log(f"ADC ch{ch} → {v:+.4f} V")
        except Exception as exc:
            self._log(f"[ERROR] {exc}")



    # -----------------------------------------------------------------------
    # Signal generation
    # -----------------------------------------------------------------------
    def _run_sig(self) -> None:
        if self._ctrl is None or not self._booted:
            return
        if self._has_active_work() or self._outputs_owned() or self._close_after_cleanup:
            self._log("Reset held outputs and wait for the active diagnostic before starting capture.")
            return

        freq = self._spin_freq.value()
        amp = self._spin_amp.value()
        dur = self._spin_dur.value()
        io_rate = self._spin_iorate.value()
        dac_ch = self._spin_dac_sig.value()
        adc_ch = self._spin_adc_sig.value()
        points_per_cycle = io_rate / max(freq, 0.1)
        process_file = _default_process_file()
        if not process_file:
            self._lbl_sig_status.setText("Process file missing.")
            self._log("[ERROR] Dense ADwin process file not found: VB6/ADwin/sineout.T91")
            return
        self._ctrl.board.process_file = process_file

        # Clear old data
        self._t_buf.clear()
        self._dac_buf.clear()
        self._adc_buf.clear()
        self._reset_plot_view()

        self._worker = SineLoopbackWorker(
            self._ctrl, freq, amp, dur, io_rate, dac_ch, adc_ch,
            history_warning=self.history_warning.emit, firmware_version=self._history_firmware_version,
        )
        self._worker_thread = QtCore.QThread(self)
        self._worker.moveToThread(self._worker_thread)
        self._worker_thread.started.connect(self._worker.run)
        self._worker.capture_ready.connect(self._on_capture_ready)
        self._worker.finished.connect(self._on_sig_finished)
        self._worker.failed.connect(self._on_sig_failed)
        self._worker.settled.connect(self._worker_thread.quit)
        self._worker_thread.finished.connect(self._cleanup_worker)

        self._btn_run_sig.setEnabled(False)
        self._btn_stop_sig.setEnabled(True)
        self._lbl_sig_status.setText(
            f"Running on ADwin…  {freq:.1f} Hz, {amp:.3f} V, {dur:.1f} s, {points_per_cycle:.1f} samples/cycle"
        )
        if points_per_cycle < 20:
            self._log(
                f"[WARNING] Dense capture sampling is sparse: {points_per_cycle:.1f} samples/cycle. "
                "The plot will look jagged. Increase IO Rate or lower Frequency."
            )
        self._log(
            f"Dense ADwin capture started: freq={freq}Hz amp={amp}V dur={dur}s "
            f"DAC→ch{dac_ch} ADC←ch{adc_ch} ({points_per_cycle:.1f} samples/cycle)"
        )
        self._worker_thread.start()
        self._set_manual_binding_controls()

    def _stop_sig(self) -> None:
        if self._worker is not None:
            self._worker.stop()
        self._lbl_sig_status.setText("Stopping ADwin capture…")

    @QtCore.Slot(object)
    def _on_capture_ready(self, result: object) -> None:
        capture = result if isinstance(result, AdwinDenseCaptureResult) else None
        if capture is None:
            return
        self._t_buf.clear()
        self._dac_buf.clear()
        self._adc_buf.clear()
        self._t_buf.extend(capture.time_s)
        self._dac_buf.extend(capture.dac_v)
        self._adc_buf.extend(capture.adc_v)
        self._flush_plot()
        self._log(
            "Dense ADwin capture received: "
            f"{len(capture.time_s)} points, dt={capture.timestep_s * 1000.0:.3f} ms, "
            f"{capture.points_per_period:.1f} samples/cycle"
        )

    @QtCore.Slot()
    def _on_sig_finished(self) -> None:
        self._lbl_sig_status.setText("Done.")
        self._log("Dense ADwin capture finished.")

    @QtCore.Slot(str)
    def _on_sig_failed(self, msg: str) -> None:
        self._lbl_sig_status.setText("Error.")
        self._log(f"[ERROR] Dense ADwin capture: {msg}")

    def _cleanup_worker(self) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        if self._worker_thread is not None:
            self._worker_thread.deleteLater()
        self._worker_thread = None
        self._worker = None
        self._btn_run_sig.setEnabled(self._booted and self._ctrl is not None)
        self._btn_stop_sig.setEnabled(False)
        self._set_manual_binding_controls()
        if self._close_after_cleanup:
            QtCore.QTimer.singleShot(0, self.close)

    # -----------------------------------------------------------------------
    # Self-test
    # -----------------------------------------------------------------------
    def _run_selftest(self) -> None:
        if self._ctrl is None or not self._booted:
            self._log("[SELFTEST] Board must be booted before running self-test.")
            return
        if self._has_active_work() or self._outputs_owned() or self._close_after_cleanup:
            self._log("[SELFTEST] Reset held outputs and wait for the active diagnostic.")
            return

        dac_ch = self._spin_dac_direct.value()
        adc_ch = self._spin_adc_direct.value()

        self._selftest_list.clear()
        set_status_chip(self._lbl_selftest_summary, "Self-test running…", "active")
        self._btn_selftest.setEnabled(False)
        self._log(f"[SELFTEST] Starting — DAC ch{dac_ch} → ADC ch{adc_ch} (loopback cable needed)")

        self._selftest_worker = SelfTestWorker(self._ctrl, dac_ch, adc_ch)
        self._selftest_thread = QtCore.QThread(self)
        self._selftest_worker.moveToThread(self._selftest_thread)
        self._selftest_thread.started.connect(self._selftest_worker.run)
        self._selftest_worker.progress.connect(self._log)
        self._selftest_worker.step_done.connect(self._on_selftest_step)
        self._selftest_worker.all_done.connect(self._on_selftest_done)
        self._selftest_worker.failed.connect(self._on_selftest_failed)
        self._selftest_worker.settled.connect(self._selftest_thread.quit)
        self._selftest_thread.finished.connect(self._cleanup_selftest)
        self._selftest_thread.start()
        self._set_manual_binding_controls()

    @QtCore.Slot(str, bool)
    def _on_selftest_step(self, text: str, passed: bool) -> None:
        item = QtWidgets.QListWidgetItem(text)
        color = QtGui.QColor("#15803D") if passed else QtGui.QColor("#B91C1C")
        item.setForeground(color)
        self._selftest_list.addItem(item)
        self._selftest_list.scrollToBottom()

    def _on_selftest_failed(self, message: str) -> None:
        set_status_chip(self._lbl_selftest_summary, "Self-test stopped or failed; cleanup checked.", "warning")
        self._log(f"[SELFTEST] {message}")

    def _cleanup_selftest(self) -> None:
        if self._selftest_thread is not None and self._selftest_thread.isRunning():
            return
        if self._selftest_thread is not None:
            self._selftest_thread.deleteLater()
        self._selftest_thread = None
        self._selftest_worker = None
        self._btn_selftest.setEnabled(self._booted and self._ctrl is not None)
        self._set_manual_binding_controls()
        if self._close_after_cleanup:
            QtCore.QTimer.singleShot(0, self.close)

    @QtCore.Slot(int, int)
    def _on_selftest_done(self, passed: int, total: int) -> None:
        set_status_chip(
            self._lbl_selftest_summary,
            f"Self-test complete: {passed}/{total} passed.",
            "ready" if passed == total else "error",
        )
        self._log(f"[SELFTEST] Complete — {passed}/{total} passed.")

    # -----------------------------------------------------------------------
    def _flush_plot(self) -> None:
        import numpy as np

        t = np.fromiter(self._t_buf, dtype=float)
        dac = np.fromiter(self._dac_buf, dtype=float)
        adc = np.fromiter(self._adc_buf, dtype=float)
        self._curve_dac.setData(t, dac)
        self._curve_adc.setData(t, adc)

    def _clear_plot(self) -> None:
        self._t_buf.clear()
        self._dac_buf.clear()
        self._adc_buf.clear()
        self._curve_dac.setData([], [])
        self._curve_adc.setData([], [])
        self._reset_plot_view()

    def _capture_basename(self) -> str:
        from datetime import datetime

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"adwin-loopback-{stamp}"

    def _save_plot_image(self) -> None:
        if not hasattr(self, "_plot"):
            return
        if len(self._t_buf) == 0:
            self._log("[WARNING] No loopback capture is loaded; run a test before saving the plot.")
            return

        default_path = str(Path.home() / f"{self._capture_basename()}.png")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save loopback plot",
            default_path,
            "PNG image (*.png);;JPEG image (*.jpg *.jpeg);;All files (*)",
        )
        if not path:
            return

        pixmap = self._plot.grab()
        if not pixmap.save(path):
            self._log(f"[ERROR] Failed to save plot image: {path}")
            return
        self._log(f"Saved loopback plot image: {path}")

    def _save_plot_csv(self) -> None:
        if len(self._t_buf) == 0:
            self._log("[WARNING] No loopback capture is loaded; run a test before saving CSV data.")
            return

        default_path = str(Path.home() / f"{self._capture_basename()}.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save loopback CSV",
            default_path,
            "CSV files (*.csv);;All files (*)",
        )
        if not path:
            return

        rows = zip(self._t_buf, self._dac_buf, self._adc_buf)
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["time_s", "dac_v", "adc_v"])
            writer.writerows(rows)
        self._log(f"Saved loopback CSV: {path}")

    def _default_plot_ranges(self) -> tuple[tuple[float, float], tuple[float, float]]:
        duration = max(float(self._spin_dur.value()), 1.0) if hasattr(self, "_spin_dur") else 5.0
        amplitude = max(float(self._spin_amp.value()), 0.5) if hasattr(self, "_spin_amp") else 1.0
        x_range = (0.0, duration)
        y_pad = max(0.25, amplitude * 1.25)
        y_range = (-y_pad, y_pad)
        return x_range, y_range

    def _reset_plot_view(self) -> None:
        if not hasattr(self, "_plot"):
            return
        x_range, y_range = self._default_plot_ranges()
        self._plot.setXRange(*x_range, padding=0.0)
        self._plot.setYRange(*y_range, padding=0.0)

    def _on_plot_mouse_clicked(self, event) -> None:
        if not hasattr(self, "_plot") or not event.double():
            return
        if self._plot.getViewBox().sceneBoundingRect().contains(event.scenePos()):
            self._plot.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=True)
            self._plot.getViewBox().autoRange()
            self._plot.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=False)

    # -----------------------------------------------------------------------
    # Console
    # -----------------------------------------------------------------------
    def _log(self, msg: str) -> None:
        from datetime import datetime

        ts = datetime.now().strftime("%H:%M:%S")
        self._console.appendPlainText(f"[{ts}] {msg}")
        self._console.verticalScrollBar().setValue(self._console.verticalScrollBar().maximum())

    # -----------------------------------------------------------------------
    # Config save/restore
    # -----------------------------------------------------------------------
    def _sync_cfg(self) -> None:
        c = self._cfg
        c.board_num = self._spin_board.value()
        c.btl_file = self._edit_btl.text()
        c.dac_chan_direct = self._spin_dac_direct.value()
        c.adc_chan_direct = self._spin_adc_direct.value()
        c.dac_chan_sig = self._spin_dac_sig.value()
        c.adc_chan_sig = self._spin_adc_sig.value()
        c.sig_freq = self._spin_freq.value()
        c.sig_amp = self._spin_amp.value()
        c.sig_duration = self._spin_dur.value()
        c.sig_io_rate = self._spin_iorate.value()
        c.window_geometry = self.saveGeometry().toHex().data().decode()

    def _restore_geometry(self) -> None:
        if self._cfg.window_geometry:
            try:
                self.restoreGeometry(bytes.fromhex(self._cfg.window_geometry))
            except Exception:
                pass
        # Cap restored geometry so saved sessions don't reopen maximized on any monitor profile.
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_w, max_h = workspace_window_size(avail, (self.width(), self.height()))
            if self.width() > max_w or self.height() > max_h:
                self.resize(max_w, max_h)

    def closeEvent(self, event: QtCore.QEvent) -> None:
        self._close_after_cleanup = True
        if self._worker is not None:
            self._worker.stop()
        if self._selftest_worker is not None:
            self._selftest_worker.stop()
        if self._connect_worker is not None and self._connect_worker.isRunning():
            self._connect_worker.requestInterruption()
        if self._has_active_work():
            event.ignore()
            self._set_manual_binding_controls()
            return
        if self._outputs_owned():
            try:
                self._manual_diagnostic.close()
            except Exception as exc:
                self._log(f"[ERROR] Output recovery remains pending: {exc}")
        self._sync_cfg()
        _save_config(self._cfg)
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    from rapidpy_common.af_history import start_history_writer

    start_history_writer()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    set_app_icon(app, "adwin_icon.png", assets_dir)

    win = AdwinCommsApp()
    set_app_icon(win, "adwin_icon.png", assets_dir)
    win.show()
    return app.exec()
