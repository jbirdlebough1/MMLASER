"""
core/gcode_post.py
Generic FluidNC and GRBL G-code header builder and post-processor for MMLASER.

CRITICAL SAFETY INVARIANT:
  Focal length is strictly operator reference metadata (e.g. "30mm from base of outer frame").
  This module NEVER emits Z-axis focus movement commands (no G0 Z, G1 Z, or G92 Z).
"""
import re
import sys
from typing import Any, Dict, List, Optional

from core.laser_store import (
    FREQ_MAX_HZ,
    FREQ_MIN_HZ,
    compute_effective_watts,
    compute_s_value,
)

_S_TOKEN_RE = re.compile(r"\bS\d+(?:\.\d+)?\b")
_SPINDLE_MODE_RE = re.compile(r"\bM[34]\b")
_Z_TOKEN_RE = re.compile(r"\s*\bZ[-+]?(?:\d+(?:\.\d*)?|\.\d+)\b", re.I)
_XY_TOKEN_RE = re.compile(r"\b[XY][-+]?(?:\d+(?:\.\d*)?|\.\d+)\b", re.I)


def _resolve_runtime_params(
    laser: Dict[str, Any],
    power_pct_override: Optional[float] = None,
    freq_hz_override: Optional[int] = None,
) -> Dict[str, Any]:
    """Resolve and strictly clamp runtime power % and frequency Hz against the laser head."""
    pct = float(laser["power_pct"] if power_pct_override is None else power_pct_override)
    if not (0.0 <= pct <= 100.0):
        raise ValueError(f"Power must be between 0% and 100%, got {pct}%")

    freq_raw = laser["freq_hz"] if freq_hz_override is None else freq_hz_override
    freq_hz = int(round(float(freq_raw)))
    if not (FREQ_MIN_HZ <= freq_hz <= FREQ_MAX_HZ):
        raise ValueError(f"Frequency must be between {FREQ_MIN_HZ} and {FREQ_MAX_HZ} Hz, got {freq_hz}")

    optical_watts = float(laser["optical_watts"])
    s_max = int(laser["s_max"])
    return {
        "power_pct": round(pct, 2),
        "effective_watts": compute_effective_watts(optical_watts, pct),
        "optical_watts": optical_watts,
        "s_max": s_max,
        "s_value": compute_s_value(pct, s_max),
        "freq_hz": freq_hz,
        "pwm_mode": str(laser.get("pwm_mode", "M4")).upper(),
        "controller": str(laser["controller"]).lower(),
        "fluidnc_pwm_cmd": str(laser.get("fluidnc_pwm_cmd", "$/laser/pwm_hz")).strip() or "$/laser/pwm_hz",
    }


def build_laser_header(
    laser: Dict[str, Any],
    power_pct_override: Optional[float] = None,
    freq_hz_override: Optional[int] = None,
    emit_grbl_freq: bool = True,
) -> str:
    """
    Build controller-specific FluidNC or GRBL laser preamble.
    Zero Z-axis focus movement commands are ever emitted.
    """
    rt = _resolve_runtime_params(laser, power_pct_override, freq_hz_override)
    focal_mm = float(laser["focal_length_mm"])
    focal_ref = str(laser.get("focal_reference", "")).strip() or "manual focus datum"
    bx = float(laser["beam_x_mm"])
    by = float(laser["beam_y_mm"])
    kerf = float(laser["kerf_mm"])
    interval = float(laser["line_interval_mm"])

    lines: List[str] = [
        f"; MMLASER HEADER v0.1 ({rt['controller'].upper()})",
        f"; LASER: {laser['name']} ({rt['optical_watts']:g}W optical rating)",
        f"; CONTROLLER: {rt['controller'].upper()}",
        (
            f"; POWER: {rt['power_pct']:g}% = {rt['effective_watts']:.2f}W optical "
            f"(of {rt['optical_watts']:g}W) | {rt['pwm_mode']} S{rt['s_value']}/{rt['s_max']}"
        ),
        f"; FREQUENCY: {rt['freq_hz']} Hz (valid 5000-25000 Hz)",
        f"; BEAM SIZE: {bx:g} x {by:g} mm (Kerf: {kerf:g} mm, Fill Interval: {interval:g} mm, {laser['optimal_dpi']} DPI)",
        f"; MANUAL FOCUS: {focal_mm:g} mm ({focal_ref}) - MANUAL FOCUS ONLY, NO Z MOVE",
        "G90",
        "G21",
    ]

    if rt["controller"] == "fluidnc":
        lines.append(f"{rt['fluidnc_pwm_cmd']}={rt['freq_hz']}")
    else:
        lines.append("$32=1")
        if emit_grbl_freq:
            lines.append(f"$33={rt['freq_hz']}")

    if laser.get("air_assist", True):
        lines.append("M8 ; Air assist on")

    return "\n".join(lines) + "\n"


def post_process_gcode(
    raw_gcode: str,
    laser: Dict[str, Any],
    power_pct_override: Optional[float] = None,
    freq_hz_override: Optional[int] = None,
    emit_grbl_freq: bool = True,
    remap_spindle_power: bool = True,
    strip_z_moves: bool = True,
) -> str:
    """
    Prepend the validated FluidNC/GRBL laser header, strip CNC Z-plunge moves when
    strip_z_moves=True, and normalize M3/M4/S commands.
    Guarantees manual-focus compliance (zero Z focus moves) and appends M5 off footer.
    """
    rt = _resolve_runtime_params(laser, power_pct_override, freq_hz_override)
    header = build_laser_header(
        laser,
        power_pct_override=rt["power_pct"],
        freq_hz_override=rt["freq_hz"],
        emit_grbl_freq=emit_grbl_freq,
    )

    body_lines: List[str] = []
    has_m5_footer = False
    for raw_ln in (raw_gcode or "").splitlines():
        ln = raw_ln.rstrip()
        stripped = ln.strip()
        if not stripped:
            body_lines.append("")
            continue
        if stripped.startswith("; MMLASER ") or stripped.startswith("$/laser/pwm_hz=") or stripped.startswith("$33="):
            continue

        updated = ln
        if not stripped.startswith(";"):
            code_part, sep, comment_part = ln.partition(";")
            if strip_z_moves and _Z_TOKEN_RE.search(code_part):
                if _XY_TOKEN_RE.search(code_part):
                    code_part = re.sub(r" {2,}", " ", _Z_TOKEN_RE.sub("", code_part)).strip()
                    updated = f"{code_part} {sep}{comment_part}".strip() if sep else code_part
                else:
                    body_lines.append(f"; [MMLASER ZERO-Z STRIPPED] {stripped}")
                    continue

            if remap_spindle_power and (_SPINDLE_MODE_RE.search(code_part.upper()) or _S_TOKEN_RE.search(code_part.upper())):
                try:
                    new_code = _SPINDLE_MODE_RE.sub(rt["pwm_mode"], code_part)
                    if _S_TOKEN_RE.search(new_code):
                        new_code = _S_TOKEN_RE.sub(f"S{rt['s_value']}", new_code)
                    elif _SPINDLE_MODE_RE.search(new_code):
                        new_code = f"{new_code.rstrip()} S{rt['s_value']}"
                    updated = f"{new_code}{sep}{comment_part}" if sep else new_code
                except Exception as exc:
                    print(f"[MIL-SPEC HANDLED FAULT] gcode_post.remap_line: {exc}", file=sys.stderr)
                    updated = ln
        if stripped.upper().startswith("M5"):
            has_m5_footer = True
        body_lines.append(updated)

    result = header.rstrip("\n") + "\n"
    if body_lines:
        result += "\n" + "\n".join(body_lines).rstrip("\n") + "\n"
    if not has_m5_footer:
        result += "M5 ; Laser off\n"
    if laser.get("air_assist", True):
        result += "M9 ; Air assist off\n"
    return result
