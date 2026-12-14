"""
core/laser_store.py
Thread-safe storage and strict schema validation for MMLASER user-configured laser heads.
Zero-Data Reality: ships completely empty until the operator creates their own lasers.
"""
import json
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STORE_PATH = PROJECT_ROOT / "config" / "lasers.json"

FREQ_MIN_HZ = 5000
FREQ_MAX_HZ = 25000
VALID_CONTROLLERS = ("fluidnc", "grbl")
VALID_PWM_MODES = ("M4", "M3")


def compute_effective_watts(optical_watts: float, power_pct: float) -> float:
    """Return optical output watts at power_pct (e.g., 70W @ 50% -> 35.0W, 5W @ 50% -> 2.5W)."""
    return round(float(optical_watts) * (float(power_pct) / 100.0), 3)


def compute_s_value(power_pct: float, s_max: int) -> int:
    """Scale 0-100% power into S0..s_max."""
    return int(round((float(power_pct) / 100.0) * int(s_max)))


def _require_float(data: Dict[str, Any], key: str) -> float:
    """Parse required numeric value cleanly."""
    raw = data.get(key)
    if raw is None or str(raw).strip() == "":
        raise ValueError(f"Missing required numeric field '{key}'")
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        print(f"[MIL-SPEC HANDLED FAULT] laser_store._require_float({key}): {exc}", file=sys.stderr)
        raise ValueError(f"Field '{key}' must be numeric") from exc


def validate_laser_profile(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and normalize a laser head configuration.

    Enforces:
      - name: non-empty
      - controller: 'fluidnc' or 'grbl'
      - optical_watts: > 0
      - power_pct: 0.0 .. 100.0
      - pwm_mode: 'M4' or 'M3'
      - s_max: int >= 1
      - freq_hz: int strictly within 5000 .. 25000 Hz
      - focal_length_mm: >= 0 (manual focus reference only — zero Z move)
      - focal_reference: descriptive datum note string
      - beam_x_mm > 0 and beam_y_mm > 0
      - feed_rate_mm_min > 0
    """
    if not isinstance(data, dict):
        raise ValueError("Laser profile payload must be a JSON object")

    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError("Laser name is required")

    controller = str(data.get("controller", "")).strip().lower()
    if controller not in VALID_CONTROLLERS:
        raise ValueError(f"Controller must be one of {VALID_CONTROLLERS}, got '{controller}'")

    optical_watts = _require_float(data, "optical_watts")
    if optical_watts <= 0.0:
        raise ValueError("Optical output watts must be greater than 0")

    power_pct_raw = data.get("power_pct", 50.0)
    try:
        power_pct = float(power_pct_raw)
    except (TypeError, ValueError) as exc:
        print(f"[MIL-SPEC HANDLED FAULT] laser_store.validate.power_pct: {exc}", file=sys.stderr)
        raise ValueError("power_pct must be numeric between 0 and 100") from exc
    if not (0.0 <= power_pct <= 100.0):
        raise ValueError(f"Power must be between 0% and 100%, got {power_pct}%")

    pwm_mode = str(data.get("pwm_mode", "M4")).strip().upper()
    if pwm_mode not in VALID_PWM_MODES:
        raise ValueError(f"PWM mode must be one of {VALID_PWM_MODES}, got '{pwm_mode}'")

    s_max_raw = data.get("s_max", 1000)
    try:
        s_max = int(float(s_max_raw))
    except (TypeError, ValueError) as exc:
        print(f"[MIL-SPEC HANDLED FAULT] laser_store.validate.s_max: {exc}", file=sys.stderr)
        raise ValueError("s_max must be an integer >= 1") from exc
    if s_max < 1:
        raise ValueError(f"s_max must be >= 1, got {s_max}")

    freq_raw = data.get("freq_hz")
    if freq_raw is None or str(freq_raw).strip() == "":
        raise ValueError(f"Laser frequency ({FREQ_MIN_HZ}-{FREQ_MAX_HZ} Hz) is required")
    try:
        freq_val = float(freq_raw)
    except (TypeError, ValueError) as exc:
        print(f"[MIL-SPEC HANDLED FAULT] laser_store.validate.freq_hz: {exc}", file=sys.stderr)
        raise ValueError(f"Laser frequency must be an integer in {FREQ_MIN_HZ}..{FREQ_MAX_HZ} Hz") from exc
    freq_hz = int(round(freq_val))
    if not (FREQ_MIN_HZ <= freq_hz <= FREQ_MAX_HZ):
        raise ValueError(f"Laser frequency must be between {FREQ_MIN_HZ} and {FREQ_MAX_HZ} Hz, got {freq_val}")

    focal_raw = data.get("focal_length_mm", 0.0)
    try:
        focal_length_mm = float(focal_raw)
    except (TypeError, ValueError) as exc:
        print(f"[MIL-SPEC HANDLED FAULT] laser_store.validate.focal_length_mm: {exc}", file=sys.stderr)
        raise ValueError("focal_length_mm must be numeric >= 0") from exc
    if focal_length_mm < 0.0:
        raise ValueError("focal_length_mm must be >= 0")

    focal_reference = str(data.get("focal_reference", "")).strip()

    beam_x_mm = _require_float(data, "beam_x_mm")
    beam_y_mm = _require_float(data, "beam_y_mm")
    if beam_x_mm <= 0.0 or beam_y_mm <= 0.0:
        raise ValueError("Beam X and Beam Y size (mm) must both be > 0")

    feed_raw = data.get("feed_rate_mm_min", 1500.0)
    try:
        feed_rate_mm_min = float(feed_raw)
    except (TypeError, ValueError) as exc:
        print(f"[MIL-SPEC HANDLED FAULT] laser_store.validate.feed_rate_mm_min: {exc}", file=sys.stderr)
        raise ValueError("feed_rate_mm_min must be numeric > 0") from exc
    if feed_rate_mm_min <= 0.0:
        raise ValueError("feed_rate_mm_min must be > 0")

    fluidnc_pwm_cmd = str(data.get("fluidnc_pwm_cmd", "$/laser/pwm_hz")).strip() or "$/laser/pwm_hz"
    air_assist = bool(data.get("air_assist", True))

    kerf_mm = round(max(beam_x_mm, beam_y_mm), 4)
    line_interval_mm = round(min(beam_x_mm, beam_y_mm), 4)
    optimal_dpi = round(25.4 / min(beam_x_mm, beam_y_mm), 1)
    effective_watts = compute_effective_watts(optical_watts, power_pct)
    s_value = compute_s_value(power_pct, s_max)

    profile_id = str(data.get("id", "")).strip()
    if not profile_id:
        profile_id = str(uuid.uuid4())

    return {
        "id": profile_id,
        "name": name,
        "controller": controller,
        "optical_watts": round(optical_watts, 3),
        "power_pct": round(power_pct, 2),
        "effective_watts": effective_watts,
        "pwm_mode": pwm_mode,
        "s_max": s_max,
        "s_value": s_value,
        "freq_hz": freq_hz,
        "focal_length_mm": round(focal_length_mm, 3),
        "focal_reference": focal_reference,
        "beam_x_mm": round(beam_x_mm, 4),
        "beam_y_mm": round(beam_y_mm, 4),
        "kerf_mm": kerf_mm,
        "line_interval_mm": line_interval_mm,
        "optimal_dpi": optimal_dpi,
        "feed_rate_mm_min": round(feed_rate_mm_min, 2),
        "fluidnc_pwm_cmd": fluidnc_pwm_cmd,
        "air_assist": air_assist,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


class LaserStore:
    """Thread-safe JSON persistence for MMLASER laser head definitions."""

    def __init__(self, store_path: Optional[Path] = None):
        self.store_path = Path(store_path) if store_path else DEFAULT_STORE_PATH
        self._lock = threading.Lock()
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        if not self.store_path.exists():
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            self.store_path.write_text(json.dumps({"lasers": []}, indent=2) + "\n", encoding="utf-8")

    def _read_all_unlocked(self) -> List[Dict[str, Any]]:
        self._ensure_initialized()
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] LaserStore._read_all_unlocked: {exc}", file=sys.stderr)
            return []
        lasers = raw.get("lasers", [])
        return lasers if isinstance(lasers, list) else []

    def _write_all_unlocked(self, lasers: List[Dict[str, Any]]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"lasers": lasers}
        self.store_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def list_lasers(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._read_all_unlocked())

    def get_laser(self, laser_id: str) -> Optional[Dict[str, Any]]:
        target = str(laser_id or "").strip()
        if not target:
            return None
        with self._lock:
            for item in self._read_all_unlocked():
                if str(item.get("id", "")).strip() == target:
                    return dict(item)
        return None

    def upsert_laser(self, data: Dict[str, Any]) -> Dict[str, Any]:
        validated = validate_laser_profile(data)
        with self._lock:
            lasers = self._read_all_unlocked()
            updated = False
            for idx, existing in enumerate(lasers):
                if str(existing.get("id", "")).strip() == validated["id"]:
                    lasers[idx] = validated
                    updated = True
                    break
            if not updated:
                lasers.append(validated)
            self._write_all_unlocked(lasers)
        return validated

    def delete_laser(self, laser_id: str) -> bool:
        target = str(laser_id or "").strip()
        if not target:
            return False
        with self._lock:
            lasers = self._read_all_unlocked()
            kept = [item for item in lasers if str(item.get("id", "")).strip() != target]
            if len(kept) == len(lasers):
                return False
            self._write_all_unlocked(kept)
            return True
