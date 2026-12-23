from __future__ import annotations

import csv
import ctypes
import json
import math
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets
from rapidpy_common.plots import pg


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
    AdwinDenseCaptureStopped,
    AdwinError,
    AdwinRampCancelled,
    AdwinRelayInterlockError,
    _find_adwin_btl_folder,
    _find_adwin_dll,
    find_btl_files,
)
from rapidpy_common.af_history import coil_calibration, run_observed  # noqa: E402
from rapidpy_common.af_drive_cap import recent_ratio  # noqa: E402
from rapidpy_common.af_readback_guard import AfCommissioningSession  # noqa: E402
from rapidpy_common.af_relay_settings import (  # noqa: E402
    relay_mask_bits, relay_migration_settings,
)
from rapidpy_common.dense_plot import DensePlot, WAVEFORM_HINT, nearest_sample, waveform_curve  # noqa: E402
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glassmorphism_theme,
    install_glass_shell,
    set_status_chip,
    style_glass_plot,
)
from rapidpy_common.layout_store import (  # noqa: E402
    LAYOUT_VERSION,
    clamp_window_to_screen,
    clear_layout,
    restore_window_geometry,
    save_layout,
    validate_layout_record,
)
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
)
from rapidpy_common.widgets import (  # noqa: E402
    ConsolePanel,
    ContentComboBox,
    GlassBanner,
    PlotReadoutRow,
    SideTabRail,
    TelemetryStrip,
)
from rapidpy_common.workspace import CardSpec, CardWorkspace  # noqa: E402
from rapidpy_common.af_diagnostic_safety import (  # noqa: E402
    af_diagnostic_operation, recover_af_diagnostic, ManualAdwinDiagnostic,
    recover_af_diagnostic_by_boot,
)
from rapidpy_common.hardware_safety import (  # noqa: E402
    HardwareSafetyError, HardwareSafetyStore, default_safety_path, live_owner_message,
)


from rapidpy_common.relay_wiring import ROLE_LABELS, load_relay_wiring, preserve_relay_migration, relay_wiring_path
from .af_ramp_test import (
    CALIBRATED, SINE, UNCALIBRATED, drive_ceiling, plan_cap, plan_ramp, ramp_capture, ramp_guard, ramp_request, ramp_seconds,
    ramp_verdict, station_af_settings,
)
from .relay_wizard import RelayWiringSetup
from .run_history import RunHistoryPanel
from rapidpy_common.safety_ui import exec_with_closeout, lock_app_instance


LOOPBACK_WIRING_TEXT = (
    "ADwin-light-16 loopback (37-pin D-sub): jumper pin 1 DAC1 to pin 5 ADC01(+) "
    "and pin 20 AGND DAC to pin 23 ADC01(-). Never connect pins 18, 19 or 36 (supply outputs)."
)
FULL_RANGE_WIRING = "For full range, unplug the station cable and fit the DAC-to-ADC loopback jumpers."
DEFAULT_DRIVE_LIMIT_V = 1.0
COIL_LOOPBACK_MAX_V = 0.8
MIN_DRIVE_LIMIT_V = 0.05
MAX_DRIVE_LIMIT_V = 9.999
LIMITED_MODE = "amplifier_connected"
FULL_RANGE_MODE = "loopback_only"
FULL_RANGE_LABEL = "Loopback only - full range (amplifier unplugged)"
_LAYOUT_CARD_KEYS = ("controls", "console", "plot")
_LEGACY_LAYOUT_KEYS = ("window_geometry", "dock_state", "controls_tab", "diagnostics_tab")


def _validated_drive_limit(value) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and MIN_DRIVE_LIMIT_V <= value <= MAX_DRIVE_LIMIT_V:
        # Match the voltage fields' 1 mV resolution without rounding the cap up.
        return float(Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_DOWN))
    return DEFAULT_DRIVE_LIMIT_V


def check_drive_limit(volts: float, limit_v: float) -> None:
    if not MIN_DRIVE_LIMIT_V <= limit_v <= 10.0:
        raise AdwinError("Drive limit must be between 0.05 V and 10 V.")
    if not math.isfinite(volts) or abs(volts) > limit_v:
        raise AdwinError(f"Drive limit: {volts:+g} V refused (maximum magnitude {limit_v:g} V).")


class DriveVoltageSpinBox(QtWidgets.QDoubleSpinBox):
    """Keep a rejected entry from becoming an output at the spin box's bound."""

    refused = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self._rejected_voltage = None
        self.setKeyboardTracking(False)
        self.lineEdit().textEdited.connect(self._clear_rejection)

    def _set_refused_style(self, refused: bool) -> None:
        if bool(self.property("refused")) != refused:
            self.setProperty("refused", refused)
            style = self.style()
            if style is not None:
                style.unpolish(self)
                style.polish(self)

    def _clear_rejection(self):
        self._rejected_voltage = None
        self._set_refused_style(False)

    def _over_limit_text(self, text):
        volts, valid = self.locale().toDouble(text.removesuffix(self.suffix()).strip())
        if valid and abs(volts) > self.maximum():
            return volts
        return None

    def _reject(self, volts):
        self._rejected_voltage = volts
        self._set_refused_style(True)
        try:
            check_drive_limit(volts, self.maximum())
        except AdwinError as exc:
            self.refused.emit(str(exc))

    def validate(self, text, pos):
        if self._over_limit_text(text) is not None:
            return QtGui.QValidator.State.Intermediate, text, pos
        return super().validate(text, pos)

    def fixup(self, text):
        volts = self._over_limit_text(text)
        if volts is not None:
            self._reject(volts)
        return super().fixup(text)

    def setValue(self, value):
        if not math.isfinite(value) or abs(value) > self.maximum():
            self._reject(value)
            return
        self._clear_rejection()
        super().setValue(value)

    def stepBy(self, steps):
        super().stepBy(steps)
        self._clear_rejection()

    def set_drive_range(self, minimum, maximum):
        previous = self.value()
        self.setRange(minimum, maximum)
        if abs(previous) > maximum:
            self._reject(previous)

    def requested_voltage(self, limit_v: float) -> float:
        volts = self._over_limit_text(self.lineEdit().text())
        if volts is None:
            volts = self._rejected_voltage
        if volts is not None:
            check_drive_limit(volts, limit_v)
            raise AdwinError("Drive limit: re-enter the voltage before running the output.")
        self.interpretText()
        volts = self.value()
        check_drive_limit(volts, limit_v)
        return volts


def loopback_wiring_image() -> Path:
    """Wiring diagram bundled with the app (generated by tools/generate_loopback_diagram.py)."""
    return Path(__file__).resolve().parent.parent / "assets" / "loopback_wiring.png"


def loopback_wiring_tooltip(intro: str) -> str:
    """Rich-text tooltip: *intro* followed by the DAC1 -> ADC01 jumper diagram."""
    from html import escape
    body = "<br>".join(escape(line) for line in (*intro.splitlines(), FULL_RANGE_WIRING))
    image = loopback_wiring_image()
    if image.is_file():
        src = QtCore.QUrl.fromLocalFile(str(image)).toString()
        picture = f'<br><img src="{src}" width="640" height="379">'
    else:
        picture = f"<br>{escape(LOOPBACK_WIRING_TEXT)}"
    return f"<qt>{body}{picture}</qt>"


# ---------------------------------------------------------------------------
# Config persistence
# ---------------------------------------------------------------------------
CONFIG_PATH = Path.home() / ".rapidpy_adwin_comms.json"


def tester_results_directory(kind: str = "") -> Path:
    """Fixed folder for the tester's logs and exports: %LOCALAPPDATA%\\RAPID\\adwin_tester."""
    from rapidpy_common.paths import station_data_directory
    return station_data_directory("adwin_tester", kind) if kind else station_data_directory("adwin_tester")


def append_tester_log(line: str, *, when=None) -> Optional[Path]:
    """Append one console line to today's log file; never raises (logging must not stop a test)."""
    from datetime import datetime
    when = when or datetime.now()
    try:
        path = tester_results_directory("logs") / f"adwin_tester_{when:%Y-%m-%d}.log"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{when:%Y-%m-%d} {line}\n")
        return path
    except OSError:
        return None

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
    loop_test: str = CALIBRATED
    ramp_field_mT: float = 5.0
    ramp_monitor_v: float = 0.1
    layout: dict = field(default_factory=dict)
    amp_connected_max_v: float = DEFAULT_DRIVE_LIMIT_V
    legacy_relay_settings: dict = field(default_factory=dict)


def _load_config() -> AdwinCommsConfig:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            raw = json.load(fh)
        cfg = AdwinCommsConfig()
        for k, v in raw.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        cfg.legacy_relay_settings = relay_migration_settings(raw)
        cfg.amp_connected_max_v = _validated_drive_limit(cfg.amp_connected_max_v)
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
        payload = asdict(cfg)
        preserve_relay_migration(payload.pop("legacy_relay_settings", None))
        CONFIG_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def _write_layout_settings(cfg: AdwinCommsConfig) -> None:
    # Preserve legacy relay settings verbatim while Close may still hold the hardware lease.
    if cfg.layout:
        save_layout(CONFIG_PATH, cfg.layout, legacy_keys=_LEGACY_LAYOUT_KEYS)
    else:
        clear_layout(CONFIG_PATH, legacy_keys=_LEGACY_LAYOUT_KEYS)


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
    default = Path(r"C:\ADwin")
    if not auto or (not (Path(auto) / fallback_boot).is_file() and (default / fallback_boot).is_file()):
        auto = str(default)
    return auto, fallback_boot


def _default_process_file() -> str:
    from rapidpy_common.adwin_af import default_sineout_process_file
    return default_sineout_process_file()


# ---------------------------------------------------------------------------
# Sine loopback worker (background thread)
# ---------------------------------------------------------------------------
def _coil_word(wiring, coil):
    return {"off": wiring.safe_off_word, "axial": wiring.axial_word, "transverse": wiring.transverse_word}[coil]


def _sine_limit(limit_v, coil):
    return min(limit_v, MAX_DRIVE_LIMIT_V if coil == "off" else COIL_LOOPBACK_MAX_V)


def station_coil_frequency(coil):
    """The coil's own frequency from RAPID's AF settings. A coil is never driven at any other."""
    path = Path(os.environ.get("RAPID_CONFIG") or Path.home() / ".rapid" / "config.json").expanduser()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["af_demag"][f"{coil}_frequency_hz"]
        if isinstance(value, bool) or not math.isfinite(float(value)) or not 1 <= float(value) <= 10000:
            raise ValueError
        return float(value)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise AdwinError(f"No {coil} coil frequency is saved. Set it in RAPID main under Settings, AF Demag, "
                         "then select the coil again.") from exc


class SineLoopbackWorker(QtCore.QObject):
    """Runs a board-timed dense sine capture using the legacy ADwin process."""

    title = "Sine loopback"
    summary = "Done."

    capture_ready = QtCore.Signal(object)
    run_log = QtCore.Signal(str)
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
        drive_limit_v: float = DEFAULT_DRIVE_LIMIT_V, drive_mode: str = LIMITED_MODE,
        active_coil: str = "off",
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
        self._active_coil = active_coil
        self._drive_limit_v = _sine_limit(drive_limit_v, active_coil)
        self._drive_mode = drive_mode
        self._verified_word = None
        self.held_outputs = None
        self.relay_readback = None
        self.cleanup_readback = None
        self.stopped_cleanly = False

    def stop(self) -> None:
        self._stop = True

    def _relay_verified(self, word):
        # set_af_relays returns only after the complete physical word matches.
        self._verified_word = word
        self.relay_readback = word

    def _capture(self, request):
        try:
            return run_observed(self._ctrl, self._ctrl.run_dense_loopback, request, source="adwin_comms",
                                operation="sine_loopback", should_stop=lambda: self._stop,
                                relay_verified=self._relay_verified, warning=self._history_warning,
                                firmware_version=self._firmware_version)
        except AdwinDenseCaptureStopped:
            if not self._stop:
                raise
            return None

    def _evidence(self, result):
        return asdict(result) if result is not None else None

    def _capture_with_coil(self, request, plan):
        # Keep the original lease and journal pending until Recover, the next
        # diagnostic or closeout. Any exception inside write runs full cutoff.
        manual = ManualAdwinDiagnostic(self._ctrl)
        result = None

        def capture_and_verify():
            nonlocal result
            self._ctrl.board.require_confirmed_wiring()
            wiring = self._ctrl.board.output_wiring
            expected = _coil_word(wiring, request.active_coil)
            result = self._capture(request)
            self._ctrl.recover_safe_field(clear_relays=False)
            recovery = self._ctrl.last_safe_field_recovery
            if recovery.get("outputs_zero_confirmed") is not True:
                raise AdwinError("Loopback DAC zero was not verified.")
            self._ctrl.board.require_confirmed_wiring()
            self.relay_readback = self._ctrl.get_digout()
            evidence = wiring.evidence(self.relay_readback)
            if self.relay_readback != expected:
                raise AdwinError(f"Loopback relay readback 0x{self.relay_readback:02X} differs from 0x{expected:02X}.")
            return {"capture": self._evidence(result), "stopped": self._stop, "zero_check": recovery, **evidence}

        manual.write(plan, capture_and_verify)
        self.held_outputs = manual
        return result

    def _execute(self):
        check_drive_limit(self._amp, self._drive_limit_v)
        if self._active_coil != "off":
            expected = station_coil_frequency(self._active_coil)
            if not math.isclose(self._freq, expected, rel_tol=1e-6):
                raise AdwinError(f"Refused: the {self._active_coil} coil runs only at {expected:g} Hz, "
                                 f"not {self._freq:g} Hz.")
        request = AdwinDenseCaptureRequest(
            sine_freq_hz=self._freq, amplitude_v=self._amp, io_rate_hz=self._io_rate,
            duration_s=self._duration, dac_chan=self._dac_chan, adc_chan=self._adc_chan,
            active_coil=self._active_coil,
        )
        plan = {"action": "sine_loopback", "request": asdict(request),
                "drive_limit_v": self._drive_limit_v, "drive_mode": self._drive_mode}
        if self._active_coil == "off":
            with af_diagnostic_operation(self._ctrl, plan) as observations:
                result = self._capture(request)
                observations.append({"capture": asdict(result) if result is not None else None,
                                     "stopped": self._stop})
        else:
            result = self._capture_with_coil(request, plan)
        return result

    def _description(self) -> str:
        return f"amplitude={self._amp:g} V"

    @QtCore.Slot()
    def run(self) -> None:
        previous_recovery = getattr(self._ctrl, "last_safe_field_recovery", None)
        try:
            if self._stop:
                raise InterruptedError("Loopback cancelled before output initialization.")
            if self._active_coil != "off" and self._drive_mode != LIMITED_MODE:
                raise AdwinError("Coil selection requires Amplifier connected mode.")
            result = self._execute()
            if self._stop:
                self.stopped_cleanly = True
                self.failed.emit("Loopback stopped; output cleanup verified.")
                return
            self.capture_ready.emit(result)
            self.finished.emit()
        except Exception as exc:  # noqa: BLE001
            recovery = getattr(self._ctrl, "last_safe_field_recovery", None)
            if isinstance(recovery, dict) and recovery is not previous_recovery:
                word = recovery.get("relay_readback")
                if type(word) is int and 0 <= word <= 63:
                    self.cleanup_readback = word
            self.failed.emit(str(exc))
        finally:
            def describe(word):
                return f"0x{word:02X}" if type(word) is int else "unverified"

            self.run_log.emit(f"{self.title} coil={self._active_coil} written={describe(self._verified_word)} "
                              f"readback={describe(self.relay_readback)} "
                              f"mode={self._drive_mode} {self._description()}")
            self.settled.emit()


class AfRampWorker(SineLoopbackWorker):
    """Runs one VB6-style AF ramp: up until the monitor reaches its target, hold, then down to zero."""

    title = "AF ramp"

    def __init__(self, ctrl, kind, plan, cap, cfg, session, *, drive_limit_v, **options):
        super().__init__(ctrl, plan.frequency_hz, plan.ramp_peak_v, ramp_seconds(plan), plan.io_rate_hz,
                         ctrl.board.ramp_dac_chan, ctrl.board.monitor_adc_chan, active_coil=plan.coil,
                         drive_limit_v=drive_limit_v, **options)
        self._kind, self._ramp, self._cap, self._cfg, self._session = kind, plan, cap, cfg, session
        self._drive_limit_v = drive_ceiling(plan.coil, drive_limit_v, cfg)
        self._result = None

    def _capture(self, request):
        waveform = []
        cfg, coil = self._cfg, self._ramp.coil
        try:
            self._result = run_observed(
                self._ctrl, self._ctrl.run_ramp, request, source="adwin_comms", operation=f"af_ramp_{self._kind}",
                warning=self._history_warning, firmware_version=self._firmware_version,
                calibration=lambda: (coil_calibration(cfg.calibration_source, getattr(cfg, f"{coil}_calibration"))
                                     if getattr(cfg, f"{coil}_calibrated") else None),
                commanded_peak_mT=self._ramp.field_mT if self._kind == CALIBRATED else None,
                capture_waveform=True, on_waveform=lambda *samples: waveform.extend(samples),
                capture_monitor_peak=True, should_cancel=lambda: self._stop,
                guard=ramp_guard(self._ctrl.board, self._ramp, self._drive_limit_v, self._cap.cap_v, self._session))
        except AdwinRampCancelled:
            if self._ctrl.get_digout() != _coil_word(self._ctrl.board.output_wiring, coil):
                raise  # stopped before the coil was selected
            return None
        self._verified_word = _coil_word(self._ctrl.board.output_wiring, coil)
        self.reached, self.summary = ramp_verdict(self._ramp, self._result, self._cap, cfg)
        if not waveform:
            raise AdwinError("The ramp finished but its waveform could not be read.")
        return ramp_capture(waveform[0], waveform[1], self._result)

    def _evidence(self, result):
        # The waveform is saved in the AF history. Keep the safety record small.
        return asdict(self._result) if result is not None else None

    def _execute(self):
        expected = station_coil_frequency(self._ramp.coil)
        if not math.isclose(self._ramp.frequency_hz, expected, rel_tol=1e-6):
            raise AdwinError(f"Refused: the {self._ramp.coil} coil runs only at {expected:g} Hz.")
        request = ramp_request(self._ramp)
        return self._capture_with_coil(request, {
            "action": f"af_ramp_{self._kind}", "request": asdict(request), "field_mT": self._ramp.field_mT,
            "drive_limit_v": self._drive_limit_v, "run_cap": asdict(self._cap), "drive_mode": self._drive_mode})

    def _description(self):
        return (f"{self._kind} target={self._ramp.monitor_peak_v:.4g} V ({self._ramp.field_mT:.3g} mT) "
                f"drive cap={self._cap.cap_v:.4g} V")


# ---------------------------------------------------------------------------
# Self-test worker
# ---------------------------------------------------------------------------
class SelfTestWorker(QtCore.QObject):
    """Runs a sequenced hardware self-test without blocking the UI.

    Tests performed (all require a booted board; analog loopback tests require
    a short DAC→ADC patch cable):

    1. DLL / driver presence
    2. Board communication / digital-I/O readiness
    3. DAC write + ADC read-back at up to ±5 V and at 0 V (requires loopback cable)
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
        *, drive_limit_v: float = DEFAULT_DRIVE_LIMIT_V, drive_mode: str = LIMITED_MODE,
    ) -> None:
        super().__init__(parent)
        self._ctrl = ctrl
        self._dac_ch = dac_ch
        self._adc_ch = adc_ch
        self._stop = False
        self._drive_limit_v = drive_limit_v
        self._drive_mode = drive_mode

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

    def _dac_loopback_step(self, target: float, scaled: bool) -> tuple[bool, str]:
        check_drive_limit(target, self._drive_limit_v)
        self._ctrl.set_dac(self._dac_ch, target)
        try:
            time.sleep(0.05)
            volts = self._ctrl.get_adc(self._adc_ch)
        finally:
            if target:
                check_drive_limit(0.0, self._drive_limit_v)
                self._ctrl.set_dac(self._dac_ch, 0.0)
        tolerance = abs(target) * 0.1 if target else 0.3
        ok = abs(volts - target) < tolerance
        detail = f"wrote {target:+.3f} V  read {volts:+.3f} V  (Δ={volts-target:.3f} V)"
        if scaled:
            detail += " (scaled from ±5 V by drive limit)"
        if target and not ok and abs(volts) < tolerance:
            detail += "  Check the loopback jumpers (pin 1→5, 20→23) and ADC channel."
        return ok, detail

    @QtCore.Slot()
    def run(self) -> None:
        try:
            if self._stop:
                raise InterruptedError("Self-test cancelled before output initialization.")
            peak = min(5.0, self._drive_limit_v)
            targets = (peak, -peak, 0.0)
            for target in targets:
                check_drive_limit(target, self._drive_limit_v)
            plan = {"action": "io_self_test", "dac_channel": self._dac_ch, "adc_channel": self._adc_ch,
                    "dac_test_voltages_v": targets, "drive_limit_v": self._drive_limit_v,
                    "drive_mode": self._drive_mode}
            with af_diagnostic_operation(self._ctrl, plan) as observations:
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
                    dig = self._ctrl.get_digout()
                    self._observations.append(self._ctrl.board.output_wiring.evidence(dig))
                    if ver != 0:
                        return True, f"Test_Version={ver}; Get_Digout=0x{dig:02X}"
                    return True, f"Test_Version=0; digital I/O still responds (Get_Digout=0x{dig:02X})"
                total += 1
                if self._step("Board communication / I/O", t_ver):
                    passed += 1

                for target in targets:
                    total += 1
                    if self._step(f"DAC→ADC loopback {target:+g} V",
                                  lambda: self._dac_loopback_step(target, target != 0 and peak < 5.0)):
                        passed += 1

                # ── Test 4: Digital output set/get round-trip ───────────────────────
                def t_digout():
                    self._ctrl.board.require_confirmed_wiring()
                    words = [self._ctrl.set_af_relays(coil) for coil in ("axial", "transverse", "off")]
                    self._observations.extend(self._ctrl.board.output_wiring.evidence(word) for word in words)
                    return True, "Verified words " + ", ".join(str(word) for word in words)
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

        if not errors and 0 <= digout_raw <= 63:
            status = "Booted"
            detail = "No ADwin error reported."
        elif not errors:
            status = "Mixed / partial"
            detail = "Get_Digout returned an unsupported digital output word."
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
    """Probe the configured device and, when requested, make its outputs safe."""

    log_msg   = QtCore.Signal(str)
    connected = QtCore.Signal(int, str)   # (version, btl_path)
    failed    = QtCore.Signal(str, str)  # (action needed, button label)

    def __init__(
        self,
        cfg: "AdwinCommsConfig",
        btl_override: str = "",
        force_reboot: bool = False,
        parent: QtCore.QObject | None = None,
        *,
        recover_outputs: bool = False,
        manual: ManualAdwinDiagnostic | None = None,
        startup: bool = False,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._btl_override = btl_override.strip()
        self._force_reboot = force_reboot
        self._recover_outputs = recover_outputs
        self._manual = manual
        self._startup = startup
        self.owner_blocked = False
        self.ctrl: AdwinAFController | None = None
        self.needs_close_verification = False
        self.verified_off = False
        self.probed_word = None
        self.recovered_at = ""

    @staticmethod
    def _error_code(error):
        match = re.search(r"\bADwin error (\d+)\b", str(error), re.IGNORECASE)
        return int(match[1]) if match else None

    def _probe(self, ctrl):
        try:
            version = ctrl.test_version()
        except AdwinError as exc:
            code = self._error_code(exc)
            if code == 2 or re.search(r"\bnot (?:been )?booted\b", str(exc), re.I):
                return None
            raise
        self.needs_close_verification = True
        word = ctrl.get_digout()
        if not 0 <= word <= 63:
            raise AdwinError("The board returned an unsupported digital output word.")
        self.probed_word = word
        self.log_msg.emit(f"The board is responding (version {version}, relay word 0x{word:02X}).")
        return version

    def _boot_and_verify(self, ctrl, store, pending):
        board = ctrl.board
        path = str(Path(board.bin_folder) / board.boot_file)
        if pending:
            self.log_msg.emit(f"Recovering the unfinished operation. Booting with {path} and then verifying outputs off.")
            self.needs_close_verification = True
            record = recover_af_diagnostic_by_boot(ctrl, store=store)
            version = record.observations[0]["version"]
        else:
            plan = {"action": "explicit_board_boot", "boot_file": board.boot_file, "bin_folder": board.bin_folder}
            with af_diagnostic_operation(ctrl, plan, store=store) as observations:
                if self.isInterruptionRequested():
                    raise InterruptedError("Connection cancelled before boot.")
                self.needs_close_verification = True
                self.log_msg.emit(f"Booting the configured board with {path}.")
                ctrl.boot_board()
                version, word = ctrl.test_version(), ctrl.get_digout()
                wiring = board.output_wiring
                observations.append({"version": version, "digital_word": word, **wiring.evidence(word)})
                if word != wiring.safe_off_word:
                    raise AdwinError("Boot relay-off readback did not match.")
                self.log_msg.emit("Boot completed. Verifying both DACs are at 0 V and all relays are off.")
        return version, path

    def _blocked_by_owner(self, pending, *, include_current=False):
        message = live_owner_message(pending, include_current=include_current)
        if not message:
            return False
        self.owner_blocked = True
        self.log_msg.emit(message)
        self.failed.emit(message, "Retry")
        return True

    def run(self) -> None:
        retry_label = "Recover now"
        driver_loaded = False
        try:
            store = HardwareSafetyStore(default_safety_path())
            if self._manual is not None:
                self.ctrl = self._manual.controller
                self.needs_close_verification = True
                try:
                    self._manual.close()
                    self.log_msg.emit("Released held outputs (verified off)")
                except Exception as exc:
                    self.log_msg.emit(f"Held outputs could not be verified. Checking board recovery: {exc}")

            pending = store.pending()
            if self._blocked_by_owner(pending, include_current=self._startup):
                return
            if pending is not None and pending["family"] != "af_diagnostic":
                message = "Recover the unfinished operation in RAPID main, then retry here."
                self.log_msg.emit(message)
                self.failed.emit(message, "Retry")
                return

            cfg = self._cfg
            self.log_msg.emit(f"Loading the ADwin driver and checking board #{cfg.board_num}.")
            if self.ctrl is None:
                bin_folder, boot_file = _split_btl_path(self._btl_override or cfg.btl_file, cfg.bin_folder, cfg.boot_file)
                self.ctrl = AdwinAFController(board=AdwinBoardConfig.for_station(
                    board_num=cfg.board_num, bin_folder=bin_folder, boot_file=boot_file,
                    legacy=cfg.legacy_relay_settings,
                ))
                self.ctrl.board.process_file = _default_process_file() or self.ctrl.board.process_file
            driver_loaded = True
            ctrl = self.ctrl
            version = self._probe(ctrl)
            if self.isInterruptionRequested():
                raise InterruptedError("Connection cancelled before board recovery.")
            used_file = ""
            if version is None:
                self.log_msg.emit("The board did not answer the version check. It may need firmware.")
                if not (self._recover_outputs or self._force_reboot):
                    raise AdwinError("The board needs firmware. Use Recover Outputs Off to boot and verify it.")
            if self._force_reboot or version is None:
                version, used_file = self._boot_and_verify(ctrl, store, pending)
                self.verified_off = True
            elif self._recover_outputs or pending:
                if pending:
                    self.log_msg.emit("Found an unfinished ADwin diagnostic. Recovering its outputs.")
                self.log_msg.emit("Stopping board processes, zeroing both DACs and checking that all relays are off.")
                recover_af_diagnostic(ctrl, store=store)
                self.verified_off = True
            if self.verified_off:
                self.log_msg.emit("Outputs verified off. Board ready.")
                if pending:
                    self.recovered_at = datetime.now().strftime("%H:%M")
                    self.log_msg.emit(f"Recovered unfinished operation at {self.recovered_at}.")
            self.connected.emit(version, used_file)
        except Exception as exc:
            if isinstance(exc, HardwareSafetyError) and driver_loaded:
                # A different app may have taken the lease during the probe.
                try:
                    if self._blocked_by_owner(store.pending()):
                        return
                except HardwareSafetyError:
                    pass  # Preserve the original failure if the journal is unreadable.
            detail = str(exc)
            code = self._error_code(exc)
            if code in (11, 3000):
                detail = (f"ADwin cannot find board #{self._cfg.board_num} (error {code}). "
                          "Check USB cable and power, and confirm the board number in ADconfig.")
                retry_label = "Retry"
            elif not driver_loaded and isinstance(exc, AdwinError):
                detail = "Install or repair the ADwin driver, then check USB power and the board number in ADconfig."
                retry_label = "Retry"
            self.log_msg.emit(f"[ERROR] {exc}")
            self.failed.emit(detail, retry_label)


class AdwinOutputWorker(QtCore.QThread):
    """Run a manual write or output verification without blocking the window."""

    def __init__(self, action, parent, *, on_success=None):
        super().__init__(parent)
        self._action = action
        self.on_success = on_success
        self.error = None

    def run(self):
        try:
            self._action()
        except Exception as exc:
            self.error = exc


class AdwinCommsApp(QtWidgets.QMainWindow):
    history_warning = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._cfg = _load_config()
        self._wiring = self._read_relay_wiring()
        self._drive_mode = LIMITED_MODE
        self._ctrl: Optional[AdwinAFController] = None
        self._connect_worker: AdwinConnectWorker | None = None
        self._owner_blocked = False
        self._close_controller: AdwinAFController | None = None
        self._session_controllers = {}
        self._relay_setup = None
        self._verify_after_timeout = False
        self._close_worker: AdwinOutputWorker | None = None
        self._close_timer = QtCore.QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.setInterval(5000)
        self._close_timer.timeout.connect(self._on_close_timeout)
        self._booted = False
        self._history_firmware_version = None
        self._worker: Optional[SineLoopbackWorker] = None
        self._worker_thread: Optional[QtCore.QThread] = None
        self._selftest_thread: Optional[QtCore.QThread] = None
        self._selftest_worker: Optional[SelfTestWorker] = None
        self._output_worker: AdwinOutputWorker | None = None
        self._manual_diagnostic: ManualAdwinDiagnostic | None = None
        self._manual_dac_voltages: dict[int, float] = {}
        self._close_after_cleanup = False
        self._close_verified = False
        self._close_anyway = False
        self._close_prompt_open = False
        self._digout_state: int | None = None  # Last physical word, unknown until readback

        self._capture: AdwinDenseCaptureResult | None = None
        self._cursor_time: float | None = None
        self._coil_ratios: dict[tuple[str, float], float | None] = {}
        self._ramp_session = AfCommissioningSession(self.history_warning.emit)

        self._build_ui()
        self._wiring_watcher = QtCore.QFileSystemWatcher(self)
        try:
            self._wiring_watcher.addPath(str(relay_wiring_path().parent))
        except OSError:
            pass
        self._wiring_watcher.directoryChanged.connect(self._refresh_wiring_controls)
        self.history_warning.connect(self._log)
        self._restore_layout()

        self._try_init_dll()

    # -----------------------------------------------------------------------
    # Connection helpers
    # -----------------------------------------------------------------------
    def _try_init_dll(self) -> None:
        """Probe and verify the station automatically in a background thread."""
        self._start_connect_worker(recover_outputs=True, startup=True)

    def _start_connect_worker(
        self,
        force_reboot: bool = False,
        *,
        recover_outputs: bool = False,
        startup: bool = False,
    ) -> None:
        if self._connect_worker is not None or self._has_active_work() or self._close_after_cleanup:
            self._log("Wait for the active diagnostic to finish before checking the board.")
            return
        manual = self._manual_diagnostic if self._outputs_owned() else None
        cfg = replace(self._cfg) if startup else replace(
            self._cfg, board_num=self._spin_board.value(), btl_file=self._edit_btl.text().strip(),
        )
        self._set_boot_status("Checking ADwin board…", "active")
        self._btn_board_retry.hide()
        worker = AdwinConnectWorker(
            cfg=cfg,
            force_reboot=force_reboot,
            parent=self,
            recover_outputs=recover_outputs,
            manual=manual,
            startup=startup or self._owner_blocked,
        )
        worker.log_msg.connect(self._log)
        worker.connected.connect(self._on_connected)
        worker.failed.connect(self._on_connect_failed)
        worker.finished.connect(self._on_connect_settled)
        self._connect_worker = worker
        worker.start()
        self._update_hw_enabled()

    @QtCore.Slot(int, str)
    def _on_connected(self, ver: int, btl_path: str) -> None:
        worker = self._connect_worker
        self._owner_blocked = False
        self._ctrl = self._close_controller = worker.ctrl
        self._session_controllers[worker.ctrl.board.board_num] = worker.ctrl
        self._booted = True
        self._refresh_wiring_controls()
        self._history_firmware_version = ver
        if worker.verified_off:
            self._show_outputs_off(worker.recovered_at)
        else:
            self._set_relay_state(worker.probed_word)
            self._set_boot_status("Board ready", "ready")
        if btl_path:
            self._edit_btl.setText(btl_path)
            self._sync_cfg()
            _save_config(self._cfg)
        self._update_hw_enabled()

    @QtCore.Slot(str, str)
    def _on_connect_failed(self, reason: str, action: str) -> None:
        worker = self._connect_worker
        self._owner_blocked = worker.owner_blocked
        self._ctrl = worker.ctrl
        if worker.needs_close_verification:
            self._close_controller = worker.ctrl
            self._session_controllers[worker.ctrl.board.board_num] = worker.ctrl
        recovery = getattr(self._ctrl, "last_safe_field_recovery", None)
        word = recovery.get("relay_readback") if isinstance(recovery, dict) else None
        self._set_relay_state(word if type(word) is int and 0 <= word <= 63 else None)
        self._show_recovery_needed(reason.splitlines()[0], action)

    def _show_recovery_needed(self, reason: str, action: str = "Recover now") -> None:
        self._booted = False
        self._set_boot_status(f"Action needed: {reason}", "error")
        self._btn_board_retry.setText(action)
        self._btn_board_retry.show()
        self._update_hw_enabled()

    def _set_boot_status(self, text: str, level: str) -> None:
        set_status_chip(self._lbl_boot_status, text, level)
        header = "Action needed" if level == "error" else text.split(" · ", 1)[0]
        self.header.set_status(f"ADwin {header}", level)

    @QtCore.Slot()
    def _on_connect_settled(self):
        self._connect_worker.deleteLater()
        self._connect_worker = None
        if not self._outputs_owned():
            self._manual_diagnostic = None
        self._update_hw_enabled()
        self._continue_close()

    def _outputs_owned(self) -> bool:
        return self._manual_diagnostic is not None and self._manual_diagnostic.active

    def _work_threads(self):
        return (self._worker_thread, self._selftest_thread, self._connect_worker,
                self._close_worker, self._output_worker)

    def _has_active_work(self) -> bool:
        return any(thread is not None for thread in self._work_threads())

    def _set_manual_binding_controls(self) -> None:
        available = not self._has_active_work() and not self._close_after_cleanup
        self._btn_board_retry.setEnabled(available)
        available = available and not self._owner_blocked
        for widget in (self._spin_board, self._edit_btl, self._btn_browse_btl, self._chk_force_reboot, self._btn_boot):
            widget.setEnabled(available and not self._outputs_owned())
        self._btn_recover_outputs.setEnabled(available)
        self._btn_diag_scan.setEnabled(available)
        self._update_device_diag_buttons()

    def _prepare_output_operation(self, start_diagnostic) -> None:
        if self._has_active_work() or self._close_after_cleanup:
            self._log("Wait for the active diagnostic to finish before starting another output operation.")
            return
        if not self._outputs_owned():
            start_diagnostic()
            return

        def released():
            self._show_outputs_off()
            if not self._booted:
                return
            self._log("Released held outputs (verified off)")
            if not self._close_after_cleanup:
                start_diagnostic()

        self._start_output_worker(self._manual_diagnostic.close, released, "Releasing held outputs…")

    def _start_output_worker(self, action, on_success, status):
        self._set_boot_status(status, "active")
        worker = AdwinOutputWorker(action, self, on_success=on_success)
        worker.finished.connect(self._on_output_settled)
        self._output_worker = worker
        self._update_hw_enabled()
        worker.start()

    @QtCore.Slot()
    def _on_output_settled(self):
        worker = self._output_worker
        self._output_worker = None
        worker.deleteLater()
        if not self._outputs_owned():
            self._manual_diagnostic = None
        if worker.error is None:
            worker.on_success()
        else:
            self._set_relay_state(self._digout_state)
            self._log(f"[ERROR] {worker.error}")
            if isinstance(worker.error, AdwinRelayInterlockError):
                self._set_boot_status("Board ready ? Relay request refused", "warning")
            else:
                self._show_recovery_needed("The output operation failed. Recover the board before using outputs.")
        self._update_hw_enabled()
        self._continue_close()

    def _manual_write(self, request, action, message):
        limit_v = self._drive_limit_v()
        request = dict(request, drive_mode=self._drive_mode, drive_limit_v=limit_v)
        manual = self._manual_diagnostic if self._outputs_owned() else None
        try:
            wiring = self._ctrl.board.output_wiring
        except AdwinError as exc:
            self._show_recovery_needed(str(exc))
            return
        word = request.get("word", self._digout_state if manual else wiring.safe_off_word)
        request.update(wiring.evidence(word))
        voltages = self._manual_dac_voltages.copy() if manual else {}
        if "channel" in request:
            voltages[request["channel"]] = request["voltage"]
        all_off = word == wiring.safe_off_word and not any(voltages.values())

        if all_off:
            write = manual.close if manual else lambda: recover_af_diagnostic(self._ctrl)
        else:
            if manual is None:
                manual = self._manual_diagnostic = ManualAdwinDiagnostic(self._ctrl)
            write = lambda: manual.write(request, action)

        def task():
            if "voltage" in request:
                check_drive_limit(request["voltage"], limit_v)
            write()

        def written():
            if all_off:
                self._show_outputs_off()
            else:
                self._manual_dac_voltages = voltages
                self._set_relay_state(word)
                self._set_boot_status("Board ready · Manual outputs held", "warning")
            self._log(message)

        self._start_output_worker(task, written, "Verifying outputs off…" if all_off else "Writing manual output…")

    def _update_hw_enabled(self) -> None:
        available = not self._has_active_work() and not self._close_after_cleanup
        enabled = self._ctrl is not None and available and not self._owner_blocked
        booted = enabled and self._booted
        for w in self._hw_widgets:
            w.setEnabled(enabled)
        for w in self._booted_widgets:
            w.setEnabled(booted)
        self._btn_wiring_setup_warning.setEnabled(booted)
        self._combo_drive_mode.setEnabled(available)
        self._spin_drive_limit.setEnabled(available)
        self._combo_sig_coil.setEnabled(booted and self._drive_mode == LIMITED_MODE)
        self._set_manual_binding_controls()

    def _drive_limit_v(self) -> float:
        return 10.0 if self._drive_mode == FULL_RANGE_MODE else self._cfg.amp_connected_max_v

    def _limited_mode_label(self) -> str:
        return f"Amplifier connected - limited to {self._cfg.amp_connected_max_v:g} V"

    def _refresh_drive_controls(self) -> None:
        full_range = self._drive_mode == FULL_RANGE_MODE
        limit_v = self._drive_limit_v()
        self._combo_drive_mode.setItemText(0, self._limited_mode_label())
        with QtCore.QSignalBlocker(self._combo_drive_mode), QtCore.QSignalBlocker(self._spin_drive_limit):
            self._combo_drive_mode.setCurrentIndex(int(full_range))
            self._spin_drive_limit.setValue(self._cfg.amp_connected_max_v)
        self._spin_dac_v.set_drive_range(-limit_v, limit_v)
        if full_range:
            self._combo_sig_coil.setCurrentIndex(0)
        self._update_sig_coil()
        self._update_test_type()
        self._lbl_dac_range.setText(f"±{limit_v:g} V")
        set_status_chip(self._lbl_drive_mode, FULL_RANGE_LABEL if full_range else self._limited_mode_label(),
                        "warning" if full_range else "ready")

    def _confirm_full_range(self) -> bool:
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle("Drive limit")
        dialog.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        dialog.setText("Only use full range with the station cable unplugged and the DAC jumpered to the ADC. "
                       "Confirm the amplifier is disconnected or switched off.")
        use_full = dialog.addButton("Use full range", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        keep = dialog.addButton("Keep limit", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(keep)
        dialog.setEscapeButton(keep)
        dialog.exec()
        return dialog.clickedButton() is use_full

    def _drive_mode_changed(self, index: int) -> None:
        with QtCore.QSignalBlocker(self._combo_drive_mode):
            self._combo_drive_mode.setCurrentIndex(int(self._drive_mode == FULL_RANGE_MODE))
        mode = FULL_RANGE_MODE if index == 1 else LIMITED_MODE
        if mode == FULL_RANGE_MODE and not self._confirm_full_range():
            return
        self._change_drive_settings(mode, self._cfg.amp_connected_max_v)

    def _drive_cap_changed(self, value: float) -> None:
        with QtCore.QSignalBlocker(self._spin_drive_limit):
            self._spin_drive_limit.setValue(self._cfg.amp_connected_max_v)
        self._change_drive_settings(self._drive_mode, _validated_drive_limit(value))

    def _change_drive_settings(self, mode: str, cap_v: float) -> None:
        if self._has_active_work() or self._close_after_cleanup:
            return

        def apply():
            old_mode, old_cap = self._drive_mode, self._cfg.amp_connected_max_v
            self._drive_mode, self._cfg.amp_connected_max_v = mode, cap_v
            self.statusBar().clearMessage()
            self._refresh_drive_controls()
            if mode != old_mode:
                if mode == LIMITED_MODE:
                    self._set_relay_state(self._digout_state)
                self._log(f"Drive limit mode: {self._lbl_drive_mode.text()}")
            if cap_v != old_cap:
                self._log(f"Amplifier-connected drive cap changed from {old_cap:g} V to {cap_v:g} V.")
                _save_config(self._cfg)
            self._update_hw_enabled()

        held_above_cap = mode == LIMITED_MODE and any(abs(v) > cap_v for v in self._manual_dac_voltages.values())
        entering_full_with_relays = (
            mode == FULL_RANGE_MODE and self._drive_mode != mode and self._outputs_owned()
            and (self._wiring is None or self._digout_state != self._wiring.safe_off_word)
        )
        if not held_above_cap and not entering_full_with_relays:
            apply()
        elif self._outputs_owned():
            self._prepare_output_operation(apply)
        else:
            self._drive_refused("Verify outputs off before applying the lower drive limit.")

    def _drive_refused(self, message: str) -> None:
        self.statusBar().showMessage(message)
        self._log(f"[WARNING] {message}")

    # -----------------------------------------------------------------------
    # UI construction
    # -----------------------------------------------------------------------
    def _fit_to_screen(self, screen=None) -> None:
        clamp_window_to_screen(self, self.screen(), screen=screen)

    def showEvent(self, event):
        super().showEvent(event)
        QtCore.QTimer.singleShot(0, self, self._fit_to_screen)

    def _build_ui(self) -> None:
        self.setWindowTitle("ADwin Communication Tester")
        self.setMinimumSize(960, 640)
        self.resize(1280, 800)

        # ── Root ────────────────────────────────────────────────────────────
        root = QtWidgets.QWidget()
        root_layout = QtWidgets.QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(6)

        assets_dir = Path(__file__).resolve().parent.parent / "assets"
        icon = load_app_icon("adwin_icon.png", assets_dir)

        # Lists populated by card builders, used in _update_hw_enabled
        self._hw_widgets: list[QtWidgets.QWidget] = []
        self._booted_widgets: list[QtWidgets.QWidget] = []

        # ── Readouts and safety controls (pinned outside CardWorkspace) ─────
        telemetry_strip = self._build_readout_strip()
        self.header = install_glass_shell(
            self,
            root,
            title="ADwin Communication Tester",
            subtitle="Board boot, relay outputs, direct DAC/ADC and board-timed sine loopback for the AF waveform controller.",
            margins=10,
            icon=icon if not icon.isNull() else None,
            telemetry_strip=telemetry_strip,
        )
        root_layout.addWidget(self._build_wiring_warning())

        # Only the region below the readouts and wiring warning can be rearranged.
        plot = self._build_plot_panel()
        self._workspace = CardWorkspace(
            [
                CardSpec(
                    key="controls",
                    title="Controls",
                    body=self._build_control_tabs(),
                    default_slot=("left", 0),
                    min_width=344,
                    min_height=160,
                    scrollable=False,
                ),
                CardSpec(
                    key="console",
                    title="Console & Self-Test",
                    body=self._build_diagnostics_tabs_panel(),
                    default_slot=("left", 1),
                    min_width=344,
                    min_height=196,
                    scrollable=True,
                ),
                CardSpec(
                    key="plot",
                    title="Loopback Signal Plot",
                    body=plot,
                    default_slot=("right", 0),
                    min_width=440,
                    min_height=320,
                    scrollable=True,
                    collapse_target=self._overview,
                    collapse_target_name="plot overview",
                ),
            ],
        )
        self._layout_save_timer = QtCore.QTimer(self)
        self._layout_save_timer.setSingleShot(True)
        self._layout_save_timer.setInterval(250)
        self._layout_save_timer.timeout.connect(self._save_layout)
        self._workspace.layoutChanged.connect(self._layout_save_timer.start)
        root_layout.addWidget(self._workspace, 1)

        view_menu = self.menuBar().addMenu("&View")
        self._reset_layout_action = view_menu.addAction("Reset Layout", self._reset_layout)
        self._reset_layout_action.setShortcut(QtGui.QKeySequence("Ctrl+Shift+R"))

        self._spin_amp.refused.connect(self._drive_refused)
        self._spin_dac_v.refused.connect(self._drive_refused)
        self._refresh_wiring_controls()
        self._refresh_drive_controls()
        self._update_hw_enabled()

    def _reset_layout(self) -> None:
        self._workspace.reset()
        self._layout_save_timer.stop()
        self.show_control_tab(self.CONTROL_TABS[0][0])
        self._diag_tabs.setCurrentIndex(0)
        self._cfg.layout = {}
        _write_layout_settings(self._cfg)

    CONTROL_TABS = (
        ("board", "Board", "Connect, boot and self-test the ADwin board"),
        ("relays", "Relays", "Relay outputs and AF coil selection"),
        ("dac_adc", "DAC / ADC", "Drive limit, direct DAC write and ADC read"),
        ("sine", "Loopback", "Board-timed sine loopback capture"),
        ("device_scan", "Device #", "Scan for the ADwin device number"),
    )

    def _build_control_tabs(self) -> QtWidgets.QWidget:
        """Vertical tab strip on the left; each tab holds one existing control card."""
        cards = {
            "board": self._build_board_card(),
            "relays": self._build_relay_card(),
            "dac_adc": self._build_dac_adc_card(),
            "sine": self._build_siggen_card(),
            "device_scan": self._build_device_diag_card(),
        }
        pages = []
        for key, title, tip in self.CONTROL_TABS:
            body = QtWidgets.QWidget()
            body_lay = QtWidgets.QVBoxLayout(body)
            body_lay.setContentsMargins(0, 0, 2, 2)
            body_lay.setSpacing(0)
            body_lay.addWidget(cards[key], 1 if key == "device_scan" else 0)
            if key != "device_scan":
                body_lay.addStretch(1)
            pages.append((key, title, tip, body))

        self._control_rail = SideTabRail(pages, rail_width=104)
        self._control_rail.setObjectName("controlTabsPanel")
        self._control_rail.nav.setAccessibleName("Tester control sections")
        self._control_nav = self._control_rail.nav
        self._control_stack = self._control_rail.stack
        self._control_pages = self._control_rail.pages
        return self._control_rail

    def show_control_tab(self, key: str) -> None:
        """Select a left-hand control tab by key (see CONTROL_TABS)."""
        self._control_rail.set_current_key(key)

    # ── Readouts & always-visible safety controls ─────────────────────────
    def _build_readout_strip(self) -> QtWidgets.QFrame:
        strip = TelemetryStrip()

        self._lbl_digout = QtWidgets.QLabel("Digout: unknown")
        self._lbl_digout.setObjectName("digoutBadge")
        self._lbl_digout.setAccessibleName("Digital output hex word")
        strip.add_widget("DIGITAL OUTPUTS", self._lbl_digout)

        self._lbl_adc_result = QtWidgets.QLabel("—  V")
        self._lbl_adc_result.setObjectName("adcReadout")
        self._lbl_adc_result.setAccessibleName("Latest direct ADC voltage reading")
        strip.add_widget("LAST ADC READ", self._lbl_adc_result)

        self._lbl_drive_mode = QtWidgets.QLabel()
        self._lbl_drive_mode.setWordWrap(True)
        strip.add_widget("DRIVE LIMIT", self._lbl_drive_mode)

        # Always-visible abort / output-recovery controls
        self._btn_stop_sig = QtWidgets.QPushButton("■  Stop Capture")
        self._btn_stop_sig.setObjectName("safetyStop")
        self._btn_stop_sig.setEnabled(False)
        self._btn_stop_sig.setToolTip("Request cancellation of the active ADwin sine loopback capture.")
        self._btn_stop_sig.setAccessibleName("Stop active sine loopback capture")
        self._btn_stop_sig.clicked.connect(self._stop_sig)
        strip.add_safety_action(self._btn_stop_sig)

        self._btn_recover_outputs = QtWidgets.QPushButton("Recover Outputs Off")
        self._btn_recover_outputs.setObjectName("safetyRecover")
        self._btn_recover_outputs.setToolTip(
            "Verify both DACs and all relays are off. Boot the configured firmware if the board needs it."
        )
        self._btn_recover_outputs.setAccessibleName(
            "Recover ADwin outputs off, zero DACs and clear relays"
        )
        self._btn_recover_outputs.clicked.connect(self._all_relays_off)
        strip.add_safety_action(self._btn_recover_outputs)

        return strip

    def _build_wiring_warning(self) -> QtWidgets.QFrame:
        self._wiring_banner = GlassBanner(
            level="warning",
            text="Relay wiring needs confirmation - AF firing is blocked",
        )
        self._btn_wiring_setup_warning = QtWidgets.QPushButton("Relay Wiring Setup...")
        self._btn_wiring_setup_warning.setObjectName("compactBtn")
        self._btn_wiring_setup_warning.clicked.connect(self._open_relay_wiring_setup)
        self._btn_wiring_setup_warning.setEnabled(False)
        self._wiring_banner.add_action(self._btn_wiring_setup_warning)
        return self._wiring_banner

    # ── Card helpers ─────────────────────────────────────────────────────────
    @staticmethod
    def _card(title: str) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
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
        folder, filename = _split_btl_path("", self._cfg.bin_folder, self._cfg.boot_file)
        default_btl = str(Path(folder) / filename)
        stored = self._cfg.btl_file or default_btl
        lbl_btl = QtWidgets.QLabel("BTL firmware file:")
        lbl_btl.setObjectName("fieldLabel")
        layout.addWidget(lbl_btl)
        row_btl = QtWidgets.QHBoxLayout()
        row_btl.setSpacing(6)
        self._edit_btl = QtWidgets.QLineEdit(stored)
        self._edit_btl.setMinimumWidth(110)
        self._edit_btl.setPlaceholderText(default_btl)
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
            "Use this to reload firmware on a board that already responds."
        )
        self._chk_force_reboot.setAccessibleName("Force reboot and reflash ADwin firmware")
        layout.addWidget(self._chk_force_reboot)

        # Boot + Self-test action row
        row_actions = QtWidgets.QHBoxLayout()
        row_actions.setSpacing(6)
        self._btn_boot = QtWidgets.QPushButton("Connect / Boot")
        self._btn_boot.setObjectName("accent")
        self._btn_boot.setToolTip(
            "Check the configured board and recover any unfinished tester operation if the board responds.\n"
            "Select Force reboot to reload the configured firmware and verify outputs off."
        )
        self._btn_boot.setAccessibleName("Connect or boot ADwin board")
        self._btn_boot.clicked.connect(self._boot_board)
        row_actions.addWidget(self._btn_boot, 1)

        self._btn_selftest = QtWidgets.QPushButton("Run Self-Test")
        self._btn_selftest.setObjectName("compactBtn")
        self._btn_selftest.setToolTip(loopback_wiring_tooltip(
            "Runs automated hardware verification tests.\n"
            "Requires: board booted + DAC1 → ADC01 loopback jumpers (unplug the station cable first)."
        ))
        self._btn_selftest.setAccessibleName("Run ADwin hardware self-test")
        self._btn_selftest.clicked.connect(self._run_selftest)
        self._booted_widgets.append(self._btn_selftest)
        row_actions.addWidget(self._btn_selftest, 1)
        layout.addLayout(row_actions)

        # Connection status chip
        self._lbl_boot_status = QtWidgets.QLabel()
        self._lbl_boot_status.setWordWrap(True)
        self._lbl_boot_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
        )
        set_status_chip(self._lbl_boot_status, "Not connected")
        layout.addWidget(self._lbl_boot_status)
        self._btn_board_retry = QtWidgets.QPushButton("Retry")
        self._btn_board_retry.clicked.connect(self._all_relays_off)
        self._btn_board_retry.hide()
        layout.addWidget(self._btn_board_retry)
        layout.addStretch(1)

        return frame

    # ── Relay card ───────────────────────────────────────────────────────────
    def _build_relay_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Relay Test (Digital Outputs)")

        info = QtWidgets.QLabel(
            "These switches use the saved relay roles and polarity. "
            "For one-bit HIGH/LOW tests, open Relay Wiring Setup and watch the relay box."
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

            btn.setMinimumHeight(33)
            btn.setObjectName("relayToggle")
            btn.toggled.connect(lambda checked, b=bit: self._relay_toggled(b, checked))
            self._relay_btns.append(btn)
            self._booted_widgets.append(btn)
            grid.addWidget(btn, bit // 2, bit % 2)
            self._update_relay_button(bit)
        layout.addLayout(grid)

        self._wiring_presets = {}
        for coil, title in (("axial", "Select Axial AF"), ("transverse", "Select Transverse AF"),
                            ("off", "All Relays Off")):
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(lambda checked=False, selected=coil: self._select_af_relay(selected))
            self._booted_widgets.append(button)
            self._wiring_presets[coil] = button
            layout.addWidget(button)

        setup = QtWidgets.QPushButton("Relay Wiring Setup...")
        setup.setToolTip("Test raw outputs separately, record engagement levels and save shared station wiring.")
        setup.clicked.connect(self._open_relay_wiring_setup)
        self._booted_widgets.append(setup)
        layout.addWidget(setup)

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

        self._combo_drive_mode = ContentComboBox()
        self._combo_drive_mode.setAccessibleName("Drive limit")
        self._combo_drive_mode.addItems([self._limited_mode_label(), FULL_RANGE_LABEL])
        self._combo_drive_mode.currentIndexChanged.connect(self._drive_mode_changed)

        self._spin_drive_limit = QtWidgets.QDoubleSpinBox()
        self._spin_drive_limit.setAccessibleName("Amplifier-connected maximum voltage")
        self._spin_drive_limit.setDecimals(3)
        self._spin_drive_limit.setRange(MIN_DRIVE_LIMIT_V, MAX_DRIVE_LIMIT_V)
        self._spin_drive_limit.setSingleStep(0.05)
        self._spin_drive_limit.setSuffix(" V")
        self._spin_drive_limit.setKeyboardTracking(False)
        self._spin_drive_limit.valueChanged.connect(self._drive_cap_changed)
        label = QtWidgets.QLabel("Drive limit")
        label.setBuddy(self._combo_drive_mode)
        cap_label = QtWidgets.QLabel("Amplifier cap")
        cap_label.setBuddy(self._spin_drive_limit)
        layout.addWidget(self._row(label, self._combo_drive_mode))
        layout.addWidget(self._row(cap_label, self._spin_drive_limit))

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
        self._spin_dac_v = DriveVoltageSpinBox()
        self._spin_dac_v.setRange(-10.0, 10.0)
        self._spin_dac_v.setDecimals(3)
        self._spin_dac_v.setSingleStep(0.1)
        self._spin_dac_v.setFixedWidth(120)
        self._spin_dac_v.setAccessibleName("Direct DAC output voltage")
        self._spin_dac_v.setToolTip("DAC output setpoint in volts, subject to the active drive limit.")
        lbl_dac_v.setBuddy(self._spin_dac_v)

        self._lbl_dac_range = QtWidgets.QLabel()
        self._lbl_dac_range.setObjectName("rangeHint")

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
        grid.addWidget(self._lbl_dac_range, 0, 4)
        grid.addWidget(self._btn_write_dac, 1, 0, 1, 6, QtCore.Qt.AlignRight)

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

        grid.addWidget(lbl_adc_ch, 2, 0)
        grid.addWidget(self._spin_adc_direct, 2, 1)
        grid.addWidget(lbl_adc_range, 2, 2, 1, 3)
        grid.addWidget(self._btn_read_adc, 3, 0, 1, 6, QtCore.Qt.AlignRight)
        grid.setColumnStretch(5, 1)
        layout.addLayout(grid)

        return frame

    # ── Signal generation card ───────────────────────────────────────────────
    def _build_siggen_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card("Loopback Test")

        warn = QtWidgets.QLabel(
            "⚠  " + FULL_RANGE_WIRING + " Hover for the wiring diagram."
        )
        warn.setWordWrap(True)
        warn.setToolTip(loopback_wiring_tooltip("DAC → ADC self-loopback wiring for the ADwin-light-16."))
        warn.setAccessibleName("Sine loopback safety warning")
        set_status_chip(warn, warn.text(), "warning")
        layout.addWidget(warn)
        self._lbl_sine_warning = warn

        # Waveform parameters above channels + run control
        content_row = QtWidgets.QVBoxLayout()
        content_row.setSpacing(8)
        content_row.setContentsMargins(0, 2, 0, 0)

        # ── Waveform parameters (form layout with readable units) ────
        left_form = QtWidgets.QFormLayout()
        left_form.setSpacing(4)
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        left_form.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)

        self._sig_form = left_form
        self._combo_test = ContentComboBox()
        self._combo_test.setAccessibleName("Loopback test type")
        self._combo_test.addItem("AF ramp, calibrated (peak field)", CALIBRATED)
        self._combo_test.addItem("AF ramp, uncalibrated (peak ADC voltage)", UNCALIBRATED)
        self._combo_test.addItem("Constant sine", SINE)
        self._combo_test.setCurrentIndex(max(0, self._combo_test.findData(self._cfg.loop_test)))
        left_form.addRow("Test:", self._combo_test)

        self._spin_ramp_field = QtWidgets.QDoubleSpinBox()
        self._spin_ramp_field.setRange(0.1, 1000.0)
        self._spin_ramp_field.setDecimals(2)
        self._spin_ramp_field.setValue(self._cfg.ramp_field_mT)
        self._spin_ramp_field.setSuffix(" mT")
        self._spin_ramp_field.setAccessibleName("Peak AF field in millitesla")
        left_form.addRow("Peak field:", self._spin_ramp_field)

        self._spin_ramp_monitor = QtWidgets.QDoubleSpinBox()
        self._spin_ramp_monitor.setRange(0.005, 10.0)
        self._spin_ramp_monitor.setDecimals(3)
        self._spin_ramp_monitor.setSingleStep(0.05)
        self._spin_ramp_monitor.setValue(self._cfg.ramp_monitor_v)
        self._spin_ramp_monitor.setSuffix(" V")
        self._spin_ramp_monitor.setAccessibleName("Peak ADC voltage in volts")
        left_form.addRow("Peak ADC voltage:", self._spin_ramp_monitor)

        self._spin_freq = QtWidgets.QDoubleSpinBox()
        self._spin_freq.setRange(0.1, 10000.0)
        self._spin_freq.setDecimals(4)
        self._spin_freq.setSingleStep(0.5)
        self._spin_freq.setValue(self._cfg.sig_freq)
        self._free_freq = None  # the operator's own frequency, kept while a coil sets it
        self._spin_freq.setSuffix(" Hz")
        self._spin_freq.setMinimumWidth(108)
        self._spin_freq.setAccessibleName("Sine loopback frequency in hertz, 0.1 to 10000")
        self._lbl_sig_freq = QtWidgets.QLabel()
        self._lbl_sig_freq.setObjectName("hint")
        self._lbl_sig_freq.setAccessibleName("Where the loopback frequency comes from")
        left_form.addRow("Frequency:", self._row(self._spin_freq, self._lbl_sig_freq))

        self._spin_amp = DriveVoltageSpinBox()
        self._spin_amp.setRange(0.001, 9.999)
        self._spin_amp.setDecimals(3)
        self._spin_amp.setValue(self._cfg.sig_amp)
        self._spin_amp.setSuffix(" V")
        self._spin_amp.setMinimumWidth(108)
        self._spin_amp.setAccessibleName("Sine loopback amplitude in volts")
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

        self._combo_sig_coil = QtWidgets.QComboBox()
        self._combo_sig_coil.setAccessibleName("Sine loopback coil")
        self._combo_sig_coil.addItem("None (relays released)", "off")
        self._combo_sig_coil.addItem("Axial AF", "axial")
        self._combo_sig_coil.addItem("Transverse AF", "transverse")
        self._combo_sig_coil.setToolTip(
            "A selected coil stays engaged after a clean run or stop. Use Recover Outputs Off to release it. "
            "Full range requires None."
        )
        # Fit the longest choice in full, in the closed box and its popup list.
        self._combo_sig_coil.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        longest = max(self._combo_sig_coil.fontMetrics().horizontalAdvance(
            self._combo_sig_coil.itemText(i)) for i in range(self._combo_sig_coil.count()))
        self._combo_sig_coil.setMinimumWidth(longest + 64)
        self._combo_sig_coil.setMinimumHeight(34)
        coil_list = QtWidgets.QListView()
        coil_list.setStyleSheet("QListView::item { min-height: 30px; padding: 2px 8px; }")
        coil_list.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._combo_sig_coil.setView(coil_list)
        self._combo_sig_coil.setMaxVisibleItems(self._combo_sig_coil.count())
        coil_list.setMinimumWidth(longest + 48)
        # Every choice visible at once: rows plus the popup's padding and border.
        coil_list.setMinimumHeight(self._combo_sig_coil.count() * 34 + 14)
        self._lbl_sig_word = QtWidgets.QLabel()
        self._lbl_sig_word.setAccessibleName("Expected relay word")
        self._combo_sig_coil.currentIndexChanged.connect(self._update_sig_coil)
        left_form.addRow("Coil:", self._row(self._combo_sig_coil, self._lbl_sig_word))

        content_row.addLayout(left_form)
        self._lbl_ramp_plan = QtWidgets.QLabel()
        self._lbl_ramp_plan.setWordWrap(True)
        self._lbl_ramp_plan.setAccessibleName("What this AF ramp will do")
        content_row.addWidget(self._lbl_ramp_plan)
        for spin in (self._spin_ramp_field, self._spin_ramp_monitor):
            spin.valueChanged.connect(self._update_ramp_plan)
        self._combo_test.currentIndexChanged.connect(self._update_test_type)

        # ── Channels, sampling readout, run control & status ────────
        right_vlay = QtWidgets.QVBoxLayout()
        right_vlay.setSpacing(5)
        right_vlay.setContentsMargins(0, 0, 0, 0)

        self._sine_channels = QtWidgets.QWidget()
        ch_row = QtWidgets.QHBoxLayout(self._sine_channels)
        ch_row.setContentsMargins(0, 0, 0, 0)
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
        right_vlay.addWidget(self._sine_channels)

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
        self._btn_run_sig.setToolTip(loopback_wiring_tooltip(
            "Board-timed sine on the DAC, captured on the ADC.\n"
            "With the loopback jumpers fitted the ADC should follow the drive (gain ≈ 1)."
        ))
        self._btn_run_sig.clicked.connect(self._run_sig)
        self._booted_widgets.append(self._btn_run_sig)
        right_vlay.addWidget(self._btn_run_sig)

        self._lbl_sig_status = QtWidgets.QLabel("Idle")
        self._lbl_sig_status.setObjectName("hint")
        self._lbl_sig_status.setWordWrap(True)
        self._lbl_sig_status.setAccessibleName("Sine loopback status")
        right_vlay.addWidget(self._lbl_sig_status)

        content_row.addLayout(right_vlay)
        layout.addLayout(content_row)
        self._update_test_type()

        return frame

    # ── Bottom-right Diagnostics & Activity tabs card ────────────────────────
    def _build_diagnostics_tabs_panel(self) -> QtWidgets.QFrame:
        frame = QtWidgets.QFrame()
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
        self._console_panel = ConsolePanel(max_blocks=2000)
        self._console = self._console_panel.edit
        self._console.setMinimumHeight(48)
        self._console.setPlaceholderText(
            "Timestamped ADwin driver, relay, direct DAC/ADC, self-test, and loopback events will appear here."
        )
        self._console.setAccessibleName("ADwin activity console log")
        console_lay.addWidget(self._console_panel, 1)
        console_footer = QtWidgets.QHBoxLayout()
        console_footer.addStretch(1)
        self._btn_clear_console = QtWidgets.QPushButton("Clear Console")
        self._btn_clear_console.setObjectName("compactBtn")
        self._btn_clear_console.setAccessibleName("Clear console log")
        self._btn_clear_console.clicked.connect(self._console.clear)
        console_footer.addWidget(self._btn_clear_console)
        self._btn_open_results = QtWidgets.QPushButton("Open Results Folder")
        self._btn_open_results.setObjectName("compactBtn")
        self._btn_open_results.setAccessibleName("Open the tester's log and export folder")
        self._btn_open_results.setToolTip(f"Logs and exports are kept in {tester_results_directory()}")
        self._btn_open_results.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(tester_results_directory()))))
        console_footer.addWidget(self._btn_open_results)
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
        self._selftest_list.setMinimumHeight(44)
        self._selftest_list.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding
        )
        self._selftest_list.setFont(QtGui.QFont("Consolas", 9))
        self._selftest_list.setAccessibleName("Hardware self-test step results")
        selftest_lay.addWidget(self._selftest_list, 1)
        self._diag_tabs.addTab(selftest_tab, "Hardware Self-Test Results")

        # Tab 2: past loopback runs
        self._run_history = RunHistoryPanel()
        self._run_history.opened.connect(self._show_saved_run)
        self._diag_tabs.addTab(self._run_history, "Run History")

        layout.addWidget(self._diag_tabs, 1)
        return frame

    # ── Plot panel ───────────────────────────────────────────────────────────
    def _build_plot_panel(self) -> QtWidgets.QWidget:
        frame = QtWidgets.QFrame()
        vlay = QtWidgets.QVBoxLayout(frame)
        vlay.setContentsMargins(12, 10, 12, 10)
        vlay.setSpacing(6)

        title_row = QtWidgets.QHBoxLayout()
        title_row.setSpacing(6)
        title_row.addStretch(1)
        self._btn_fit_plot = QtWidgets.QPushButton("Fit")
        self._btn_fit_plot.setObjectName("compactBtn")
        self._btn_fit_plot.setToolTip("Fit the full loopback capture")
        self._btn_fit_plot.clicked.connect(self._fit_loopback_plot)
        title_row.addWidget(self._btn_fit_plot)
        self._btn_periods = QtWidgets.QPushButton("5 Periods")
        self._btn_periods.setObjectName("compactBtn")
        self._btn_periods.setToolTip("Show five periods around the last hovered sample or the drive peak")
        self._btn_periods.setEnabled(False)
        self._btn_periods.clicked.connect(self._zoom_periods)
        title_row.addWidget(self._btn_periods)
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

        plot_frame = QtWidgets.QFrame()
        plot_frame.setObjectName("plotContainer")
        plot_frame_lay = QtWidgets.QVBoxLayout(plot_frame)
        plot_frame_lay.setContentsMargins(4, 4, 4, 4)

        self._plot = pg.PlotWidget()
        self._plot.useOpenGL(False)
        # Let the viewport shrink below pyqtgraph's preferred 480 px before
        # scrolling, while retaining enough room to interact with the axes.
        self._plot.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        self._plot.setMinimumHeight(110)
        self._plot.setAccessibleName("Loopback signal waveform plot")
        self._plot.setAccessibleDescription(
            "Time in seconds on horizontal axis versus DAC output and ADC input voltage in volts on vertical axis."
        )
        style_glass_plot(self._plot)
        self._plot.setLabel("bottom", "Time", units="s", color=GLASS.ink)
        self._plot.setLabel("left", "Voltage", units="V", color=GLASS.ink)
        # On screen the switches above the plot are the legend, so nothing covers
        # the curves. Saved images still need this one.
        self._legend = self._plot.addLegend(offset=(10, 10), labelTextColor=GLASS.ink,
                             brush=pg.mkBrush(255, 252, 248, 235), pen=pg.mkPen(122, 2, 25, 45))
        self._curve_dac = waveform_curve(self._plot, pen=pg.mkPen(GLASS.maroon), name="DAC out (V)")
        self._curve_adc = waveform_curve(self._plot, pen=pg.mkPen(GLASS.teal), name="ADC in (V)")
        self._legend.hide()
        self._dense_plot = DensePlot(self._plot, reset=self._fit_loopback_plot)
        self._dense_plot.loaded.connect(self._on_plot_loaded)
        self._dense_plot.failed.connect(self._on_plot_failed)

        cross_pen = pg.mkPen(GLASS.muted, style=QtCore.Qt.PenStyle.DashLine)
        self._cursor_line = pg.InfiniteLine(angle=90, pen=cross_pen)
        self._cursor_voltage = pg.InfiniteLine(angle=0, pen=cross_pen)
        for line in (self._cursor_line, self._cursor_voltage):
            self._plot.addItem(line, ignoreBounds=True)
            line.hide()
        self._mouse_proxy = pg.SignalProxy(self._plot.scene().sigMouseMoved, rateLimit=60,
                                           delay=1 / 60, slot=self._on_plot_hover, threadSafe=False)
        self._plot.viewport().installEventFilter(self)

        self._overview = pg.PlotWidget(enableMenu=False)
        self._overview.useOpenGL(False)
        self._overview.setAccessibleName("Full capture overview. Drag or resize the selected time range.")
        self._overview.setFixedHeight(62)
        style_glass_plot(self._overview)
        self._overview.showGrid(x=False, y=False)
        self._overview.hideAxis("left")
        self._overview.setMouseEnabled(x=False, y=False)
        self._overview.getPlotItem().hideButtons()
        self._overview_curves = (
            waveform_curve(self._overview, pen=pg.mkPen(GLASS.maroon)),
            waveform_curve(self._overview, pen=pg.mkPen(GLASS.teal)),
        )
        self._overview_region = pg.LinearRegionItem(
            brush=pg.mkBrush(253, 181, 21, 70), pen=pg.mkPen(GLASS.maroon),
            hoverBrush=pg.mkBrush(253, 181, 21, 105), swapMode="sort",
        )
        self._overview_region.setZValue(5)
        self._overview.addItem(self._overview_region, ignoreBounds=True)
        self._overview_region.hide()
        self._overview_region.sigRegionChanged.connect(self._on_overview_changed)
        self._overview.scene().sigMouseClicked.connect(self._on_overview_clicked)
        self._dense_plot.view.sigXRangeChanged.connect(self._sync_overview)

        readout = PlotReadoutRow("Hover over the waveform to read time, drive and ADC voltage.")
        self._plot_readout = readout.label

        curves = QtWidgets.QHBoxLayout()
        curves.setSpacing(14)
        self._curve_switches = []
        for index, (text, color) in enumerate((("DAC out (V)", GLASS.maroon), ("ADC in (V)", GLASS.teal))):
            swatch = QtGui.QPixmap(18, 10)
            swatch.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(swatch)
            painter.fillRect(0, 3, 18, 4, QtGui.QColor(color))
            painter.end()
            switch = QtWidgets.QCheckBox(text)
            switch.setIcon(QtGui.QIcon(swatch))
            switch.setIconSize(swatch.size())
            switch.setChecked(True)
            switch.setToolTip("Show or hide this curve. The voltage range fits the curves shown.")
            switch.setAccessibleName(f"Show {text} curve")
            switch.toggled.connect(lambda shown, i=index: self._show_curve(i, shown))
            curves.addWidget(switch)
            self._curve_switches.append(switch)
        self._lbl_shown_run = QtWidgets.QLabel()
        self._lbl_shown_run.setObjectName("hint")
        self._lbl_shown_run.setAccessibleName("Which run the plot shows")
        curves.addWidget(self._lbl_shown_run)
        curves.addStretch(1)
        plot_frame_lay.addLayout(curves)
        plot_frame_lay.addWidget(self._plot, 1)
        help_lbl = QtWidgets.QLabel(WAVEFORM_HINT)
        help_lbl.setObjectName("hint")
        help_lbl.setWordWrap(True)
        plot_frame_lay.addWidget(help_lbl)
        plot_frame_lay.addWidget(self._overview)
        plot_frame_lay.addWidget(readout)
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
        self._btn_diag_apply.setEnabled(
            self._tbl_diag.currentRow() >= 0 and not self._outputs_owned() and not self._owner_blocked
            and not self._has_active_work() and not self._close_after_cleanup
        )

    def _scan_device_numbers(self) -> None:
        if self._has_active_work() or self._close_after_cleanup:
            self._log("Wait for the active diagnostic to finish before scanning device numbers.")
            return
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

    def _read_relay_wiring(self):
        try:
            return load_relay_wiring(self._cfg.legacy_relay_settings)
        except ValueError:
            return None

    def _relay_label(self, bit):
        return ROLE_LABELS[self._wiring.roles[bit]] if self._wiring is not None else "Unknown role"

    def _refresh_wiring_controls(self):
        previous = self._wiring
        self._wiring = self._ctrl.board.wiring if self._outputs_owned() else self._read_relay_wiring()
        self._wiring_banner.setVisible(self._wiring is None or not self._wiring.confirmed)
        for coil in ("axial", "transverse"):
            suffix = f" (bits {relay_mask_bits(getattr(self._wiring, coil + '_mask'))})" if self._wiring else ""
            self._wiring_presets[coil].setText(f"Select {coil.title()} AF{suffix}")
        if previous != self._wiring:
            self._set_relay_state(self._digout_state)

    def _reload_relay_board(self):
        self._refresh_wiring_controls()
        if not self._outputs_owned():
            old = self._ctrl.board
            self._ctrl.board = AdwinBoardConfig.for_station(
                legacy=self._cfg.legacy_relay_settings, board_num=old.board_num, bin_folder=old.bin_folder,
                boot_file=old.boot_file, process_file=old.process_file, ramp_dac_chan=old.ramp_dac_chan,
                monitor_adc_chan=old.monitor_adc_chan, process_num=old.process_num,
            )

    def _open_relay_wiring_setup(self):
        if self._ctrl is None or not self._booted or self._has_active_work() or self._close_after_cleanup:
            self._log("Relay Wiring Setup requires a ready board and no running diagnostic.")
            return
        if self._drive_mode != LIMITED_MODE or any(self._manual_dac_voltages.values()):
            self._log("Relay Wiring Setup requires limited drive mode and both DACs at 0 V.")
            return

        def open_setup():
            self._reload_relay_board()
            try:
                setup = RelayWiringSetup(self._ctrl, self._wiring, self._drive_limit_v(), self, log=self._log)
            except OSError as exc:
                self._log(f"Cannot open Relay Wiring Setup: {exc}")
                return
            self._relay_setup = setup
            try:
                accepted = exec_with_closeout(setup, modal=True)
            finally:
                self._relay_setup = None
                self._continue_close()
            if accepted:
                self._reload_relay_board()
                self._log("Station relay wiring confirmed and saved. Verify all relays are released at the box.")
            if setup.outputs_verified_off:
                self._show_outputs_off()
            else:
                self._close_controller = self._ctrl
                self._show_recovery_needed("Relay Wiring Setup closed with outputs NOT verified.")

        self._prepare_output_operation(open_setup)

    def _update_relay_button(self, bit: int) -> None:
        btn = self._relay_btns[bit]
        label = self._relay_label(bit)
        is_on = btn.isChecked()
        state = "Engaged" if is_on else "Released"
        if self._digout_state is None or self._wiring is None:
            state = "Unknown"
        else:
            level = "HIGH" if self._digout_state & (1 << bit) else "LOW"
            state = f"{state} · {level}"
        btn.setText(f"Bit {bit} - {label}\n{state}")
        btn.setAccessibleName(f"Relay bit {bit}: {label}, {state}")

    def _refresh_relay_buttons(self) -> None:
        for bit in range(len(self._relay_btns)):
            self._update_relay_button(bit)

    def _test_type(self) -> str:
        # Full range is for the jumpered board, so it has no coil to ramp.
        return SINE if self._drive_mode == FULL_RANGE_MODE else self._combo_test.currentData()

    def _update_test_type(self, *_) -> None:
        kind = self._test_type()
        sine = kind == SINE
        self._combo_test.setEnabled(self._drive_mode != FULL_RANGE_MODE)
        self._combo_test.setToolTip(
            "The AF ramps rise until the ADC reaches its target, hold briefly and fall to zero, as in VB6. "
            "They use the coil's calibration, frequency and ramp speeds from RAPID main."
            if self._combo_test.isEnabled() else "Full range runs the constant sine only.")
        for widget, shown in ((self._spin_ramp_field, kind == CALIBRATED), (self._spin_ramp_monitor, kind == UNCALIBRATED),
                              (self._spin_amp, sine), (self._spin_dur, sine), (self._spin_iorate, sine)):
            self._sig_form.setRowVisible(widget, shown)
        for widget in (self._lbl_sine_warning, self._sine_channels, self._lbl_sig_hint):
            widget.setVisible(sine)
        self._lbl_ramp_plan.setVisible(not sine)
        self._btn_run_sig.setText("▶  Run Sine Loopback" if sine else "▶  Run AF Ramp")
        self._btn_run_sig.setAccessibleName("Run ADwin sine loopback capture" if sine else "Run AF ramp")
        self._btn_run_sig.setToolTip(loopback_wiring_tooltip(
            "Board-timed sine on the DAC, captured on the ADC.\n"
            "With the loopback jumpers fitted the ADC should follow the drive (gain ≈ 1)."
        ) if sine else "Ramps the selected coil up, holds, and ramps down. The DAC and ADC are both captured.")
        self._update_ramp_plan()

    def _plan_ramp(self, coil: str):
        """(settings, plan, cap) for the ramp on screen. Raises AdwinError with the reason it cannot run."""
        kind = self._test_type()
        spin = self._spin_ramp_field if kind == CALIBRATED else self._spin_ramp_monitor
        cfg = station_af_settings()
        limit_v = self._drive_limit_v()
        plan = plan_ramp(kind, spin.value(), coil, limit_v, cfg)
        key = coil, plan.frequency_hz
        if key not in self._coil_ratios:
            self._coil_ratios[key] = recent_ratio(*key)
        return cfg, plan, plan_cap(plan, limit_v, cfg, self._coil_ratios[key])

    def _update_ramp_plan(self, *_) -> None:
        if self._test_type() == SINE:
            return
        coil = self._combo_sig_coil.currentData()
        try:
            cfg, plan, cap = self._plan_ramp(coil)
        except AdwinError as exc:
            self._lbl_ramp_plan.setText(str(exc))
            return
        field = f" ({plan.field_mT:.3g} mT)" if plan.field_mT else ""
        self._lbl_ramp_plan.setText(
            f"Ramps up until the ADC reads {plan.monitor_peak_v:.3f} V{field}, holds {plan.hold_ms} ms, then ramps down. "
            + (f"It should need about {cap.expected_v:.2f} V of drive and stops at {cap.cap_v:.2f} V. " if cap.measured else
               f"No good run is saved for this coil yet, so the drive stops at {cap.cap_v:.2f} V. Run Constant sine first. ")
            + f"About {ramp_seconds(plan):.1f} s.")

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
    def _boot_board(self) -> None:
        if self._outputs_owned():
            self._log("Use Recover Outputs Off before changing board settings.")
            return
        self._start_connect_worker(force_reboot=self._chk_force_reboot.isChecked())

    # -----------------------------------------------------------------------
    # Relay operations
    # -----------------------------------------------------------------------
    def _relay_toggled(self, bit: int, checked: bool) -> None:
        self._set_relay_state(self._digout_state)
        if not self._booted or self._ctrl is None or self._has_active_work() or self._close_after_cleanup:
            return
        self._reload_relay_board()
        if self._wiring is None:
            self._log("Cannot switch relays without valid station wiring.")
            return
        wiring = self._ctrl.board.output_wiring
        logical = wiring.logical_mask(self._digout_state) if self._outputs_owned() else 0
        mask = 1 << bit
        logical = logical | mask if checked else logical & ~mask
        if wiring.roles[bit] == "af_common":
            logical &= ~(wiring.coil_specific("axial") | wiring.coil_specific("transverse"))
        target = wiring.physical_word(logical)

        label = self._relay_label(bit)
        self._write_relay_word(target, f"Bit {bit} ({label}) → {'ON' if checked else 'OFF'}  (word=0x{target:02X})")

    def _select_af_relay(self, coil: str) -> None:
        if not self._booted or self._ctrl is None or self._has_active_work() or self._close_after_cleanup:
            return
        self._reload_relay_board()
        board = self._ctrl.board
        if coil != "off":
            try:
                board.require_confirmed_wiring()
            except AdwinError as exc:
                self._log(str(exc))
                return
        try:
            wiring = board.output_wiring
        except AdwinError as exc:
            self._show_recovery_needed(str(exc))
            return
        target = _coil_word(wiring, coil)
        message = "All relays verified off" if coil == "off" else f"{coil.title()} AF selected (word {target})"
        self._write_relay_word(target, message, coil=None if coil == "off" else coil)

    def _write_relay_word(self, target: int, message: str, *, coil=None) -> None:
        ctrl = self._ctrl

        def write():
            if coil is not None:
                return ctrl.set_af_relays(coil)
            ctrl.set_digout(target)
            actual = ctrl.get_digout()
            if actual != target:
                raise AdwinError("Manual relay readback did not match the requested word.")
            return actual

        self._manual_write({"action": "digital_output", "word": target}, write, message)

    def _set_relay_state(self, word: int | None) -> None:
        self._digout_state = word
        logical = self._wiring.logical_mask(word) if word is not None and self._wiring is not None else 0
        self._lbl_digout.setText(f"Digout: 0x{word:02X}" if word is not None else "Digout: unknown")
        for bit, btn in enumerate(self._relay_btns):
            with QtCore.QSignalBlocker(btn):
                btn.setChecked(bool(logical & (1 << bit)))
        self._refresh_relay_buttons()
        coil = "off"
        if self._drive_mode == LIMITED_MODE and self._wiring is not None:
            if logical == self._wiring.axial_mask:
                coil = "axial"
            elif logical == self._wiring.transverse_mask:
                coil = "transverse"
        with QtCore.QSignalBlocker(self._combo_sig_coil):
            self._combo_sig_coil.setCurrentIndex(self._combo_sig_coil.findData(coil))
        self._update_sig_coil()

    def _update_sig_coil(self):
        coil = self._combo_sig_coil.currentData()
        word = f"0x{_coil_word(self._wiring, coil):02X}" if self._wiring else "unknown"
        self._lbl_sig_word.setText(f"Word {word}")
        limit = _sine_limit(self._drive_limit_v(), coil)
        self._spin_amp.set_drive_range(0.001, limit)
        self._spin_amp.setToolTip(f"Maximum sine amplitude {limit:g} V. Coil ramp limits also apply.")
        self._couple_frequency(coil)
        self._update_ramp_plan()

    def _couple_frequency(self, coil):
        """A selected coil sets the frequency. Returns why it cannot run, or an empty string."""
        self._spin_freq.setEnabled(coil == "off")
        if coil == "off":
            if self._free_freq is not None:
                self._spin_freq.setValue(self._free_freq)
                self._free_freq = None
            self._lbl_sig_freq.clear()
            return ""
        if self._free_freq is None:
            self._free_freq = self._spin_freq.value()
        try:
            frequency = station_coil_frequency(coil)
        except AdwinError as exc:
            self._lbl_sig_freq.setText("Not set in RAPID")
            self._spin_freq.setToolTip(str(exc))
            return str(exc)
        self._spin_freq.setValue(frequency)
        self._spin_freq.setToolTip(f"Set by the {coil} coil, from RAPID's AF settings.")
        self._lbl_sig_freq.setText("Set by the coil")
        if self._spin_iorate.value() < 20 * frequency:
            # Too few points per cycle would not draw the sine properly.
            self._spin_iorate.setValue(min(self._spin_iorate.maximum(), math.ceil(40 * frequency / 100) * 100))
        return ""

    def _show_outputs_off(self, recovered_at: str = "") -> None:
        self._manual_dac_voltages.clear()
        controller = self._ctrl or self._close_controller
        if controller is not None:
            recovery = getattr(controller, "last_safe_field_recovery", None)
            expected = controller.board.output_wiring.safe_off_word
            word = recovery.get("relay_readback") if isinstance(recovery, dict) else expected
            self._set_relay_state(word)
            if word != expected or self._wiring is None or word != self._wiring.safe_off_word:
                self._show_recovery_needed("Relay readback differs from saved wiring. Check Relay Wiring Setup.")
                return
        status = "Board ready · Outputs verified off"
        if recovered_at:
            status += f" · Recovered unfinished operation at {recovered_at}"
        self._set_boot_status(status, "ready")
        self._btn_board_retry.hide()

    def _read_digout(self) -> None:
        if self._ctrl is None or self._has_active_work():
            return
        try:
            raw_val = self._ctrl.get_digout()
            wiring = self._ctrl.board.output_wiring
            logical = wiring.logical_mask(raw_val)
            self._set_relay_state(raw_val)
            self._log(f"Read digout 0x{raw_val:02X} (engaged mask 0x{logical:02X})")
            if self._outputs_owned():
                self._manual_diagnostic.observe(wiring.evidence(raw_val))
        except (AdwinError, ValueError) as exc:
            self._log(f"[ERROR] {exc}")

    def _all_relays_off(self) -> None:
        self._start_connect_worker(recover_outputs=True)

    # -----------------------------------------------------------------------
    # Direct DAC / ADC
    # -----------------------------------------------------------------------
    def _write_dac(self) -> None:
        if self._ctrl is None or not self._booted or self._has_active_work() or self._close_after_cleanup:
            return
        ch = self._spin_dac_direct.value()
        try:
            v = self._spin_dac_v.requested_voltage(self._drive_limit_v())
        except AdwinError as exc:
            self._drive_refused(str(exc))
            return
        self.statusBar().clearMessage()
        self._reload_relay_board()

        self._manual_write(
            {"action": "dac_output", "channel": ch, "voltage": v},
            lambda: self._ctrl.set_dac(ch, v), f"DAC ch{ch} → {v:+.3f} V",
        )

    def _read_adc(self) -> None:
        if self._ctrl is None or self._has_active_work():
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

        # Releasing held manual outputs refreshes the readback to off.
        # Snapshot the operator's choice and wiring before that async step.
        coil = self._combo_sig_coil.currentData()
        wiring = self._wiring
        problem = self._couple_frequency(coil)
        if problem:
            self._lbl_sig_status.setText(problem)
            self._log(f"[ERROR] {problem}")
            return
        kind = self._test_type()
        if kind != SINE:
            self._run_ramp(kind, coil, wiring)
            return
        freq = self._spin_freq.value()
        try:
            amp = self._spin_amp.requested_voltage(_sine_limit(self._drive_limit_v(), coil))
        except AdwinError as exc:
            self._drive_refused(str(exc))
            return
        self.statusBar().clearMessage()
        dur = self._spin_dur.value()
        io_rate = self._spin_iorate.value()
        dac_ch = self._spin_dac_sig.value()
        adc_ch = self._spin_adc_sig.value()
        process_file = _default_process_file()
        if not process_file:
            self._lbl_sig_status.setText("Process file missing.")
            self._log("[ERROR] Dense ADwin process file not found: VB6/ADwin/sineout.T91")
            return
        self._prepare_output_operation(
            lambda: self._start_sine_loopback(freq, amp, dur, io_rate, dac_ch, adc_ch, process_file, coil, wiring)
        )

    def _run_ramp(self, kind, coil, wiring) -> None:
        try:
            self._coil_ratios.clear()  # use the latest saved runs
            cfg, plan, cap = self._plan_ramp(coil)
        except AdwinError as exc:
            self._lbl_sig_status.setText(str(exc))
            self._log(f"[WARNING] {exc}")
            return
        process_file = _default_process_file()
        if not process_file:
            self._lbl_sig_status.setText("Process file missing.")
            self._log("[ERROR] ADwin process file not found: VB6/ADwin/sineout.T91")
            return
        self.statusBar().clearMessage()
        limit_v = self._drive_limit_v()
        self._ramp_session.acknowledge()  # the tester's own drive limit bounds every ramp

        def start():
            if self._begin_loopback(process_file, coil, wiring):
                self._start_loopback_worker(
                    AfRampWorker(self._ctrl, kind, plan, cap, cfg, self._ramp_session, drive_limit_v=limit_v,
                                 drive_mode=self._drive_mode, history_warning=self.history_warning.emit,
                                 firmware_version=self._history_firmware_version),
                    f"Ramping the {coil} coil to {plan.monitor_peak_v:.3f} V on the ADC…",
                    f"AF ramp started: {kind} {coil} {plan.frequency_hz:g} Hz, ADC target {plan.monitor_peak_v:.4g} V "
                    f"({plan.field_mT:.3g} mT), drive cap {cap.cap_v:.4g} V", "AF ramp running…")

        self._prepare_output_operation(start)

    def _begin_loopback(self, process_file, coil, wiring) -> bool:
        self._reload_relay_board()
        if wiring is None or wiring != self._ctrl.board.wiring or wiring != self._wiring:
            self._log("[ERROR] Relay wiring missing or changed. Check Relay Wiring Setup before running.")
            return False
        self._combo_sig_coil.setCurrentIndex(self._combo_sig_coil.findData(coil))
        self._couple_frequency(coil)
        self._ctrl.board.process_file = process_file

        # Clear old data
        self._run_history.cancel_open()
        self._clear_plot()
        return True

    def _start_sine_loopback(self, freq, amp, dur, io_rate, dac_ch, adc_ch, process_file, coil, wiring) -> None:
        points_per_cycle = io_rate / max(freq, 0.1)
        if not self._begin_loopback(process_file, coil, wiring):
            return
        worker = SineLoopbackWorker(
            self._ctrl, freq, amp, dur, io_rate, dac_ch, adc_ch,
            history_warning=self.history_warning.emit, firmware_version=self._history_firmware_version,
            drive_limit_v=self._drive_limit_v(), drive_mode=self._drive_mode, active_coil=coil,
        )
        if points_per_cycle < 20:
            self._log(
                f"[WARNING] Dense capture sampling is sparse: {points_per_cycle:.1f} samples/cycle. "
                "The plot will look jagged. Increase IO Rate or lower Frequency."
            )
        self._start_loopback_worker(
            worker, f"Running on ADwin…  {freq:.1f} Hz, {amp:.3f} V, {dur:.1f} s, {points_per_cycle:.1f} samples/cycle",
            f"Dense ADwin capture started: freq={freq}Hz amp={amp}V dur={dur}s "
            f"DAC→ch{dac_ch} ADC←ch{adc_ch} ({points_per_cycle:.1f} samples/cycle)", "Sine loopback running…")

    def _start_loopback_worker(self, worker, status, log, board_status) -> None:
        self._worker = worker
        self._worker_thread = QtCore.QThread(self)
        self._worker.moveToThread(self._worker_thread)
        self._worker_thread.started.connect(self._worker.run)
        self._worker.run_log.connect(self._log)
        self._worker.capture_ready.connect(self._on_capture_ready)
        self._worker.finished.connect(self._on_sig_finished)
        self._worker.failed.connect(self._on_sig_failed)
        self._worker.settled.connect(self._worker_thread.quit)
        self._worker_thread.finished.connect(self._cleanup_worker)

        self._btn_run_sig.setEnabled(False)
        self._btn_stop_sig.setEnabled(True)
        self._lbl_sig_status.setText(status)
        self._log(log)
        self._worker_thread.start()
        self._set_boot_status(board_status, "active")
        self._update_hw_enabled()

    def _stop_sig(self) -> None:
        if self._worker is not None:
            self._worker.stop()
        self._lbl_sig_status.setText("Stopping ADwin capture…")

    @QtCore.Slot(object)
    def _on_capture_ready(self, result: object) -> None:
        capture = result if isinstance(result, AdwinDenseCaptureResult) else None
        if capture is None:
            return
        self._show_capture(capture, "Latest run")
        self._log(
            "Dense ADwin capture received: "
            f"{len(capture.time_s)} points, dt={capture.timestep_s * 1000.0:.3f} ms, "
            f"{capture.points_per_period:.1f} samples/cycle"
        )

    def _show_saved_run(self, capture, label: str) -> None:
        if self._worker is None:  # a run in progress keeps the plot
            self._show_capture(capture, f"Saved run · {label}")

    def _show_capture(self, capture, label: str) -> None:
        self._clear_plot()
        self._capture = capture
        self._lbl_shown_run.setText(label)
        self._dense_plot.load_capture(capture.time_s, (
            (self._curve_dac, capture.dac_v), (self._curve_adc, capture.adc_v),
        ))
        if len(capture.time_s):
            self._plot_readout.setText("Preparing waveform…")

    @QtCore.Slot()
    def _on_sig_finished(self) -> None:
        self._lbl_sig_status.setText(self._worker.summary)
        self._log("Dense ADwin capture finished." if self._worker.summary == "Done." else self._worker.summary)
        self._show_sig_outputs()

    def _show_sig_outputs(self):
        if self._worker.held_outputs is None:
            self._show_outputs_off()
            return
        self._manual_diagnostic = self._worker.held_outputs
        self._manual_dac_voltages.clear()
        self._set_relay_state(self._worker.relay_readback)
        self._set_boot_status(f"Board ready · DACs at 0 V · {self._combo_sig_coil.currentText()} held", "warning")

    @QtCore.Slot(str)
    def _on_sig_failed(self, msg: str) -> None:
        if self._worker.stopped_cleanly:
            self._lbl_sig_status.setText("Stopped.")
            self._log(msg)
            self._show_sig_outputs()
            return
        self._lbl_sig_status.setText(f"Error. {msg}")
        self._log(f"[ERROR] {self._worker.title}: {msg}")
        self._set_relay_state(self._worker.cleanup_readback)
        self._show_diagnostic_failure()

    def _show_diagnostic_failure(self) -> None:
        try:
            pending = HardwareSafetyStore(default_safety_path()).pending()
        except HardwareSafetyError as exc:
            self._show_recovery_needed(str(exc))
            return
        if pending is None:
            self._set_boot_status("Board ready", "ready")
        else:
            self._show_recovery_needed("Output verification is pending. Recover the board before using outputs.")

    def _cleanup_worker(self) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        if self._worker_thread is not None:
            self._worker_thread.deleteLater()
        self._worker_thread = None
        self._worker = None
        self._btn_stop_sig.setEnabled(False)
        self._update_hw_enabled()
        if self._run_history.isVisible():
            # The run is saved in the background just after it ends.
            QtCore.QTimer.singleShot(2000, self._run_history.refresh)
        self._continue_close()

    # -----------------------------------------------------------------------
    # Self-test
    # -----------------------------------------------------------------------
    def _run_selftest(self) -> None:
        if self._ctrl is None or not self._booted:
            self._log("[SELFTEST] Board must be booted before running self-test.")
            return

        dac_ch = self._spin_dac_direct.value()
        adc_ch = self._spin_adc_direct.value()
        self._prepare_output_operation(lambda: self._start_selftest(dac_ch, adc_ch))

    def _start_selftest(self, dac_ch: int, adc_ch: int) -> None:
        self._reload_relay_board()
        self._selftest_list.clear()
        set_status_chip(self._lbl_selftest_summary, "Self-test running…", "active")
        self._btn_selftest.setEnabled(False)
        self._log(f"[SELFTEST] Starting — DAC ch{dac_ch} → ADC ch{adc_ch} (loopback cable needed)")

        self._selftest_worker = SelfTestWorker(self._ctrl, dac_ch, adc_ch,
                                              drive_limit_v=self._drive_limit_v(), drive_mode=self._drive_mode)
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
        self._set_boot_status("Self-test running…", "active")
        self._update_hw_enabled()

    @QtCore.Slot(str, bool)
    def _on_selftest_step(self, text: str, passed: bool) -> None:
        item = QtWidgets.QListWidgetItem(text)
        append_tester_log(f"[SELFTEST] {'PASS' if passed else 'FAIL'}  {text}")
        color = QtGui.QColor("#15803D") if passed else QtGui.QColor("#B91C1C")
        item.setForeground(color)
        self._selftest_list.addItem(item)
        self._selftest_list.scrollToBottom()

    def _on_selftest_failed(self, message: str) -> None:
        set_status_chip(self._lbl_selftest_summary, "Self-test stopped or failed; cleanup checked.", "warning")
        self._log(f"[SELFTEST] {message}")
        self._show_diagnostic_failure()

    def _cleanup_selftest(self) -> None:
        if self._selftest_thread is not None and self._selftest_thread.isRunning():
            return
        if self._selftest_thread is not None:
            self._selftest_thread.deleteLater()
        self._selftest_thread = None
        self._selftest_worker = None
        self._update_hw_enabled()
        self._continue_close()

    @QtCore.Slot(int, int)
    def _on_selftest_done(self, passed: int, total: int) -> None:
        self._show_outputs_off()
        set_status_chip(
            self._lbl_selftest_summary,
            f"Self-test complete: {passed}/{total} passed.",
            "ready" if passed == total else "error",
        )
        self._log(f"[SELFTEST] Complete — {passed}/{total} passed.")

    # -----------------------------------------------------------------------
    def _on_plot_loaded(self) -> None:
        bounds = self._dense_plot.x_bounds()
        if bounds is None:
            return
        overview_bounds = self._dense_plot.x_limits()
        self._overview_region.setBounds(overview_bounds)
        self._overview.setXRange(*overview_bounds, padding=0)
        for curve, data in zip(self._overview_curves, self._dense_plot.series.values()):
            curve.setData(*data.visible(*bounds, 800), connect="all" if data.finite else "finite",
                          skipFiniteCheck=data.finite)
        self._overview.enableAutoRange(x=False, y=True)
        self._fit_loopback_plot()
        self._sync_overview()
        self._overview_region.show()
        self._btn_periods.setEnabled(self._capture.points_per_period > 0)
        self._plot_readout.setText("Hover over the waveform to read time, drive and ADC voltage.")

    def _on_plot_failed(self, message: str) -> None:
        self._plot_readout.setText("Waveform display unavailable.")
        self._log(f"[ERROR] Loopback plot: {message}")

    def _clear_plot(self) -> None:
        self._capture = None
        self._lbl_shown_run.clear()
        self._cursor_time = None
        self._dense_plot.clear()
        self._overview_region.hide()
        for curve in self._overview_curves:
            curve.setData([], [])
        self._cursor_line.hide()
        self._cursor_voltage.hide()
        self._btn_periods.setEnabled(False)
        self._plot_readout.setText("Hover over the waveform to read time, drive and ADC voltage.")
        self._reset_plot_view()

    def _show_curve(self, index: int, shown: bool) -> None:
        self._dense_plot.set_visible((self._curve_dac, self._curve_adc)[index], shown)
        self._overview_curves[index].setVisible(shown)

    def _fit_loopback_plot(self) -> None:
        if self._dense_plot.series:
            self._dense_plot.fit()
        else:
            self._reset_plot_view()

    def _zoom_periods(self) -> None:
        if not self._dense_plot.series or self._capture is None:
            return
        span = 5 * self._capture.points_per_period * self._capture.timestep_s
        if not math.isfinite(span) or span <= 0:
            return
        drive = self._dense_plot.series[self._curve_dac]
        center = self._cursor_time
        if center is None:
            extremes = drive.extrema(0, len(drive.times))
            peak = max(extremes, key=lambda index: abs(drive.values[index]))
            center = float(drive.times[peak])
        self._center_loopback_view(center, span)

    def _center_loopback_view(self, center: float, span: float) -> None:
        low, high = self._dense_plot.x_bounds()
        span = min(span, high - low)
        left = max(low, min(center - span / 2, high - span))
        self._dense_plot.view.setXRange(left, left + span, padding=0)

    def _sync_overview(self, *_) -> None:
        if self._dense_plot.series:
            with QtCore.QSignalBlocker(self._overview_region):
                self._overview_region.setRegion(self._dense_plot.view.viewRange()[0])

    def _on_overview_changed(self) -> None:
        if self._overview_region.isVisible() and self._dense_plot.series:
            left, right = self._overview_region.getRegion()
            if right > left:
                self._dense_plot.view.setXRange(left, right, padding=0)
                self._sync_overview()

    def _on_overview_clicked(self, event) -> None:
        view = self._overview.getViewBox()
        if (self._dense_plot.series and event.button() == QtCore.Qt.MouseButton.LeftButton
                and view.sceneBoundingRect().contains(event.scenePos())):
            center = view.mapSceneToView(event.scenePos()).x()
            left, right = self._dense_plot.view.viewRange()[0]
            self._center_loopback_view(center, right - left)

    def _on_plot_hover(self, event) -> None:
        pos = event[0]
        if self._dense_plot.series and self._dense_plot.view.sceneBoundingRect().contains(pos):
            point = self._dense_plot.view.mapSceneToView(pos)
            drive = self._dense_plot.series[self._curve_dac]
            adc = self._dense_plot.series[self._curve_adc]
            index = nearest_sample(drive.times, point.x())
            self._cursor_time = float(drive.times[index])
            self._cursor_line.setPos(self._cursor_time)
            self._cursor_voltage.setPos(point.y())
            self._cursor_line.show()
            self._cursor_voltage.show()
            self._plot_readout.setText(
                f"{self._cursor_time * 1000:,.3f} ms   ·   Drive {drive.values[index]:+.4f} V"
                f"   ·   ADC {adc.values[index]:+.4f} V"
            )
        else:
            self._cursor_line.hide()
            self._cursor_voltage.hide()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QtCore.QEvent.Type.Leave and watched is self._plot.viewport():
            self._mouse_proxy.flush()
            self._cursor_line.hide()
            self._cursor_voltage.hide()
        return super().eventFilter(watched, event)

    def _capture_basename(self) -> str:
        from datetime import datetime

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"adwin-loopback-{stamp}"

    def _save_plot_image(self) -> None:
        if not hasattr(self, "_plot"):
            return
        if self._capture is None or len(self._capture.time_s) == 0:
            self._log("[WARNING] No loopback capture is loaded; run a test before saving the plot.")
            return
        if not self._dense_plot.series:
            self._log("[WARNING] The waveform is not ready to save.")
            return

        default_path = str(tester_results_directory("exports") / f"{self._capture_basename()}.png")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save loopback plot",
            default_path,
            "PNG image (*.png);;JPEG image (*.jpg *.jpeg);;All files (*)",
        )
        if not path:
            return

        self._dense_plot.redraw()
        self._legend.show()
        try:
            pixmap = self._plot.grab()
        finally:
            self._legend.hide()
        if not pixmap.save(path):
            self._log(f"[ERROR] Failed to save plot image: {path}")
            return
        self._log(f"Saved loopback plot image: {path}")

    def _save_plot_csv(self) -> None:
        capture = self._capture
        if capture is None or len(capture.time_s) == 0:
            self._log("[WARNING] No loopback capture is loaded; run a test before saving CSV data.")
            return

        default_path = str(tester_results_directory("exports") / f"{self._capture_basename()}.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save loopback CSV",
            default_path,
            "CSV files (*.csv);;All files (*)",
        )
        if not path:
            return

        rows = zip(capture.time_s, capture.dac_v, capture.adc_v)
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
        self._overview.setXRange(*x_range, padding=0.0)
        self._overview.setYRange(*y_range, padding=0.0)

    # -----------------------------------------------------------------------
    # Console
    # -----------------------------------------------------------------------
    def _log(self, msg: str) -> None:
        from datetime import datetime

        ts = datetime.now().strftime("%H:%M:%S")
        self._console.appendPlainText(f"[{ts}] {msg}")
        append_tester_log(f"[{ts}] {msg}")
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
        c.sig_freq = self._spin_freq.value() if self._free_freq is None else self._free_freq
        c.sig_amp = self._spin_amp.value()
        c.loop_test = self._combo_test.currentData()
        c.ramp_field_mT = self._spin_ramp_field.value()
        c.ramp_monitor_v = self._spin_ramp_monitor.value()
        c.sig_duration = self._spin_dur.value()
        c.sig_io_rate = self._spin_iorate.value()

    def _layout_tab_specs(self) -> dict[str, list[str] | range]:
        return {
            "controls": [key for key, *_ in self.CONTROL_TABS],
            "diagnostics": range(self._diag_tabs.count()),
        }

    def _save_layout(self) -> None:
        self._layout_save_timer.stop()
        self._cfg.layout = {
            "version": LAYOUT_VERSION,
            "geometry": list(self.normalGeometry().getRect()),
            "maximized": self.isMaximized(),
            "tabs": {
                "controls": self._control_rail.current_key(),
                "diagnostics": self._diag_tabs.currentIndex(),
            },
            **self._workspace.snapshot(),
        }
        _write_layout_settings(self._cfg)

    def _restore_layout(self) -> None:
        state = self._cfg.layout
        tab_specs = self._layout_tab_specs()
        valid = validate_layout_record(state, card_keys=_LAYOUT_CARD_KEYS, tab_specs=tab_specs)
        restore_window_geometry(
            self,
            state if valid else None,
            preferred=(1680, 940),
            min_size=(680, 560),
        )
        if valid:
            self._workspace.restore(state)
            self.show_control_tab(state["tabs"]["controls"])
            self._diag_tabs.setCurrentIndex(state["tabs"]["diagnostics"])
        else:
            self._cfg.layout = {}

    def _continue_close(self) -> None:
        if self._close_prompt_open or not self._close_after_cleanup:
            return
        if self._has_active_work():
            if self._close_worker is None:
                self._set_boot_status("Waiting for the board call to finish…", "active")
        else:
            QtCore.QTimer.singleShot(0, self.close)

    @QtCore.Slot()
    def _on_close_verification_finished(self) -> None:
        worker = self._close_worker
        self._close_worker = None
        self._manual_diagnostic = None
        worker.deleteLater()
        if worker.error is None:
            self._close_verified = self._close_after_cleanup
            self._show_outputs_off()
            self._log("Closeout verified that both DACs and all relays are off.")
        else:
            self._log(f"[ERROR] Closeout could not verify outputs off: {worker.error}")
            self._show_recovery_needed("Closeout could not verify outputs off.")
            if self._close_after_cleanup and not self._close_anyway and not self._close_prompt_open:
                self._close_retry_or_exit(str(worker.error) or type(worker.error).__name__)
                return
        self._update_hw_enabled()
        self._continue_close()

    @QtCore.Slot()
    def _on_close_timeout(self) -> None:
        if self._close_anyway:
            if any(thread is not None and thread.isRunning() for thread in self._work_threads()):
                self._sync_cfg()
                _save_config(self._cfg)
                # The daily warning is flushed when its file is closed by _log.
                for stream in (sys.stdout, sys.stderr):
                    if stream is not None:
                        try:
                            stream.flush()
                        except (OSError, ValueError):
                            pass
                os._exit(1)
            self._continue_close()
            return
        if self._has_active_work():
            self._close_retry_or_exit("The board check or diagnostic is still running. Outputs have not been verified off.",
                                      command_pending=self._close_worker is None)
        else:
            self._continue_close()

    def _ask_close_action(self, detail: str) -> str | None:
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle("ADwin outputs not verified")
        dialog.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        dialog.setText("The tester could not verify that the ADwin outputs are off.")
        dialog.setInformativeText(detail)
        retry = dialog.addButton("Retry", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        close = dialog.addButton("Close anyway (outputs NOT verified)", QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
        dialog.setDefaultButton(retry)
        dialog.exec()
        if dialog.clickedButton() is close:
            return "close"
        if dialog.clickedButton() is retry:
            return "retry"
        return None

    def _close_retry_or_exit(self, detail: str, *, command_pending=False) -> None:
        self._close_timer.stop()
        self._close_prompt_open = True
        try:
            action = self._ask_close_action(detail)
        finally:
            self._close_prompt_open = False
        if action == "close":
            self._close_anyway = True
            # A timed-out command can still finish during the grace period.
            # In that case perform the normal cutoff before allowing exit.
            self._verify_after_timeout = command_pending
            self._log("[WARNING] Closing at the operator's request. Outputs were not verified off.")
            if self._has_active_work():
                self._set_boot_status("Waiting for the board call to finish…", "active")
                self._close_timer.start(500)
            else:
                self.close()
        elif action == "retry":
            if self._has_active_work():
                self._close_timer.start()
            else:
                self._continue_close()
        else:
            self._close_after_cleanup = self._close_verified = False
            self._update_hw_enabled()

    def _verify_session(self, ctrl, manual):
        if manual is not None:
            manual.close()
        else:
            recover_af_diagnostic(ctrl)
        for number, other in self._session_controllers.items():
            if other.board.board_num != number:
                raise AdwinError("ADwin board number changed during the session.")
            if number != ctrl.board.board_num:
                recover_af_diagnostic(other)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        event.ignore()
        if self._relay_setup is not None:
            self._close_after_cleanup = True
            self._relay_setup.reject()
            return
        if self._close_prompt_open or (self._close_anyway and self._has_active_work()):
            return
        # Persist the workspace even if board verification must wait.
        try:
            self._save_layout()
        except Exception as exc:
            self._log(f"Could not save layout: {exc}")
        if self._verify_after_timeout:
            self._verify_after_timeout = self._close_anyway = False
        if not (self._close_verified or self._close_anyway):
            self._close_after_cleanup = True
            if self._worker is not None:
                self._worker.stop()
            if self._selftest_worker is not None:
                self._selftest_worker.stop()
            if self._connect_worker is not None:
                self._connect_worker.requestInterruption()
            if self._has_active_work():
                self._set_boot_status("Waiting for the board call to finish…", "active")
                self._update_hw_enabled()
                if not self._close_timer.isActive():
                    self._close_timer.start()
                return
            manual = self._manual_diagnostic if self._outputs_owned() else None
            ctrl = self._close_controller or (self._ctrl if self._booted or manual is not None else None)
            if ctrl is not None:
                self._close_controller = ctrl
                self._set_boot_status("Verifying outputs off before closing…", "active")
                verify = lambda: self._verify_session(ctrl, manual)
                self._close_worker = AdwinOutputWorker(verify, self)
                self._close_worker.finished.connect(self._on_close_verification_finished)
                self._close_worker.start()
                self._close_timer.start()
                self._update_hw_enabled()
                return
        self._close_timer.stop()
        self._sync_cfg()
        _save_config(self._cfg)
        super().closeEvent(event)
        if self._close_anyway:
            QtWidgets.QApplication.quit()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    from rapidpy_common.af_history import start_history_writer

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    from rapidpy_common import gui_gc
    gui_gc.install(app)  # worker threads must never free cyclic Qt garbage
    lock = lock_app_instance("adwin_comms")
    if lock is None:
        return 1
    start_history_writer()
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    set_app_icon(app, "adwin_icon.png", assets_dir)

    win = AdwinCommsApp()
    set_app_icon(win, "adwin_icon.png", assets_dir)
    win.show()
    from rapidpy_common.updates import start_module_updates
    from . import __version__

    start_module_updates(win, "adwin_comms", "RapidPy ADwin Communications Tester", __version__)
    return exec_with_closeout(win)
