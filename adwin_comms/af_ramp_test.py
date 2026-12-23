"""Calibrated and uncalibrated AF ramps for the tester, planned exactly as RAPID main plans them."""
from __future__ import annotations

from dataclasses import fields, replace
import json

from rapidpy_common.adwin_af import AdwinDenseCaptureResult, AdwinError, AdwinRampRequest
from rapidpy_common.af_drive_cap import reached_target, run_cap
from rapidpy_common.af_ramp_plan import field_for_monitor, plan_calibrated_af_ramp, plan_uncalibrated_af_ramp
from rapidpy_common.af_readback_guard import accepted_guard, load_guard_station, station_config_path
from rapidpy_common.config import AfDemagConfig

CALIBRATED = "calibrated"
UNCALIBRATED = "uncalibrated"
SINE = "sine"
VOLTS_PER_COUNT = 20.0 / 65536.0


def station_af_settings() -> AfDemagConfig:
    """RAPID main's AF settings. The tester never keeps its own copy."""
    try:
        saved = json.loads(station_config_path().read_text(encoding="utf-8"))["af_demag"]
        known = {item.name for item in fields(AfDemagConfig)}
        return AfDemagConfig(**{key: value for key, value in saved.items() if key in known})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AdwinError("RAPID's AF settings could not be read. Check Settings, AF Demag in RAPID main.") from exc


def plan_ramp(kind: str, value: float, coil: str, limit_v: float, cfg: AfDemagConfig):
    """Plan one ramp. *value* is mT for a calibrated ramp and monitor volts for an uncalibrated one."""
    if coil not in {"axial", "transverse"}:
        raise AdwinError("Choose Axial AF or Transverse AF. An AF ramp needs a coil.")
    planner = plan_calibrated_af_ramp if kind == CALIBRATED else plan_uncalibrated_af_ramp
    try:
        plan = planner("ADwin tester", value, coil, cfg)
    except ValueError as exc:
        raise AdwinError(str(exc)) from exc
    if plan.monitor_peak_v <= 0:
        raise AdwinError("Enter a peak above zero.")
    limit = drive_ceiling(coil, limit_v, cfg)
    if plan.ramp_peak_v > limit:
        raise AdwinError(f"This ramp needs at least {plan.ramp_peak_v:.3g} V of drive, above the {limit:g} V limit. "
                         "Lower the peak, or raise the amplifier limit.")
    return plan


def plan_cap(plan, limit_v: float, cfg: AfDemagConfig, ratio: float | None):
    """How much drive this ramp should need, and where it is stopped. The same rule as RAPID main."""
    ceiling = drive_ceiling(plan.coil, limit_v, cfg)
    cap = run_cap(plan.monitor_peak_v, plan.ramp_peak_v, ceiling, ratio)
    if cap.expected_v > ceiling:
        raise AdwinError(f"This ramp should need about {cap.expected_v:.3g} V of drive, above the {ceiling:g} V limit. "
                         "Lower the peak, or raise the amplifier limit.")
    return cap


def drive_ceiling(coil: str, limit_v: float, cfg: AfDemagConfig) -> float:
    return min(limit_v, getattr(cfg, f"{coil}_ramp_max_v"))


def ramp_seconds(plan) -> float:
    return plan.ramp_peak_v / plan.slope_up_vps + plan.hold_ms / 1000 + plan.ramp_peak_v / plan.slope_down_vps


def ramp_request(plan) -> AdwinRampRequest:
    return AdwinRampRequest(plan.slope_up_vps, plan.slope_down_vps, plan.monitor_peak_v, plan.frequency_hz,
                            plan.ramp_peak_v, plan.coil, ramp_mode=plan.ramp_mode, hold_ms=plan.hold_ms,
                            io_rate_hz=plan.io_rate_hz)


def ramp_guard(board, plan, limit_v: float, run_cap_v: float, session):
    """The board may raise the drive past the plan to reach the monitor voltage, never past *run_cap_v*."""
    try:
        guard = accepted_guard(load_guard_station(board), plan.coil, plan.frequency_hz, session=session)
    except ValueError as exc:
        raise AdwinError(str(exc)) from exc
    return replace(guard, cap_v=min(guard.cap_v, limit_v), run_cap_v=run_cap_v)


def ramp_capture(adc, dac, result) -> AdwinDenseCaptureResult:
    """The whole ramp, from zero to zero, in the form the plot and CSV export use."""
    count = min(len(adc), len(dac))
    start = max(0, min(result.up_count, count))
    stop = max(start, min(result.down_start, count))
    return AdwinDenseCaptureResult(
        [i * result.timestep_s for i in range(count)], [(v - 32768) * VOLTS_PER_COUNT for v in dac[:count]],
        [(v - 32768) * VOLTS_PER_COUNT for v in adc[:count]], count, count, start, stop,
        result.timestep_s, result.points_per_period, start, stop)


def ramp_verdict(plan, result, cap, cfg: AfDemagConfig) -> tuple[bool, str]:
    """Whether the monitor reached its target, and what field that means."""
    peak, drive = result.monitor_peak_v, result.ramp_peak_v
    field = field_for_monitor(plan.coil, peak, cfg)
    reached = reached_target(peak, plan.monitor_peak_v)
    at = f" = {field:.3g} mT" if field is not None else ""
    text = f"ADC {peak:.3f} V{at} at {drive:.3f} V drive. Target {plan.monitor_peak_v:.3f} V"
    text += f" = {plan.field_mT:.3g} mT." if plan.field_mT else "."
    if reached:
        return True, f"Reached the target. {text}"
    if drive >= cap.cap_v * 0.97:
        hint = ("Check the monitor signal and amplifier." if cap.measured
                else "Run Constant sine on this coil first, so the tester knows how much drive it needs.")
        return False, f"Stopped short at this run's {cap.cap_v:.3g} V drive cap. {hint} {text}"
    return False, f"Ended below the target before the drive cap. Check the monitor signal. {text}"
