"""
core/mm_tools_sync.py
Non-destructive synchronization of user Laser profiles into MillMage's "Laser" Tool Library folder.
Preserves all existing MillMage categories (e.g., "Baltic Birch", "CLE Tool Library") 100% intact.
"""
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

LASER_CATEGORY = "Laser"
MMLASER_NAMESPACE = uuid.UUID("7e45f9c0-5e77-46a2-9a3a-1b7f2b4c8801")


def discover_millmage_tool_dirs(home_dir: Optional[Path] = None) -> List[Path]:
    """Return existing or standard MillMage ToolLibraries directories."""
    home = Path(home_dir) if home_dir else Path.home()
    candidates = [
        home / "Documents" / "MillMage" / "ToolLibraries",
        home / "OneDrive" / "Documents" / "MillMage" / "ToolLibraries",
    ]
    found: List[Path] = []
    seen = set()
    for d in candidates:
        resolved = str(d.resolve()) if d.exists() else str(d)
        if resolved.lower() in seen:
            continue
        if d.exists() or d.parent.exists():
            seen.add(resolved.lower())
            found.append(d)
    if not found:
        found.append(candidates[0])
    return found


def build_mm_laser_tool_entry(laser: Dict[str, Any], index: int) -> Dict[str, Any]:
    """Convert a validated MMLASER profile into a native MillMage .tools entry under category 'Laser'."""
    name = str(laser["name"])
    controller = str(laser["controller"]).upper()
    optical_watts = float(laser["optical_watts"])
    power_pct = float(laser["power_pct"])
    effective_watts = float(laser["effective_watts"])
    freq_hz = int(laser["freq_hz"])
    focal_mm = float(laser["focal_length_mm"])
    focal_ref = str(laser.get("focal_reference", "")).strip()
    bx = float(laser["beam_x_mm"])
    by = float(laser["beam_y_mm"])
    kerf = float(laser["kerf_mm"])
    interval = float(laser["line_interval_mm"])
    s_val = int(laser["s_value"])
    feed_mm_s = round(float(laser["feed_rate_mm_min"]) / 60.0, 4)

    focus_desc = f"{focal_mm:g}mm ({focal_ref})" if focal_ref else f"{focal_mm:g}mm (manual focus note)"
    notes = (
        f"[MMLASER] id={laser['id']} | ctrl={controller} | "
        f"power={power_pct:g}% ({effective_watts:g}W / {optical_watts:g}W, {laser['pwm_mode']} S{s_val}/{laser['s_max']}) | "
        f"freq={freq_hz}Hz | beam={bx:g}x{by:g}mm (kerf={kerf:g}mm, step={interval:g}mm, {laser['optimal_dpi']}DPI) | "
        f"focus={focus_desc}"
    )

    return {
        "Category": LASER_CATEGORY,
        "Diameter": kerf,
        "FeedRate": feed_mm_s,
        "FluteCount": 1,
        "IncludedAngle": 0,
        "Index": int(index),
        "Length": focal_mm,
        "MetricTool": True,
        "Name": f"{name} | {power_pct:g}% ({effective_watts:g}W/{optical_watts:g}W) | {freq_hz}Hz | F:{focal_mm:g}mm | {bx:g}x{by:g}mm",
        "Notes": notes,
        "PassDepth": 0.1,
        "PlungeRate": feed_mm_s,
        "Radius": round(kerf / 2.0, 4),
        "RampAngle": 0.0,
        "RampRate": feed_mm_s,
        "SpindleSpeed": s_val,
        "StepOver": interval,
        "TipDiameter": 0.0,
        "TipLength": 0.0,
        "ToolSpecURL": "http://127.0.0.1:8085/?caller=mm",
        "Type": "End Mill",
        "Vendor": f"MMLASER ({controller})",
    }


def build_laser_folder_map(lasers: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Build the {uuid_braced: tool_entry} dict for the MillMage 'Laser' folder."""
    folder: Dict[str, Dict[str, Any]] = {}
    for idx, laser in enumerate(lasers, start=1):
        tool_guid = "{" + str(uuid.uuid5(MMLASER_NAMESPACE, str(laser["id"]))) + "}"
        folder[tool_guid] = build_mm_laser_tool_entry(laser, idx)
    return folder


def _merge_laser_folder_into_file(tools_path: Path, laser_folder: Dict[str, Dict[str, Any]]) -> None:
    """Replace ONLY top-level 'Laser' category key in a MillMage .tools file while preserving all others."""
    data: Dict[str, Any] = {}
    if tools_path.exists():
        try:
            loaded = json.loads(tools_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] mm_tools_sync.read({tools_path}): {exc}", file=sys.stderr)
            data = {}
    data[LASER_CATEGORY] = laser_folder
    tools_path.parent.mkdir(parents=True, exist_ok=True)
    tools_path.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8")


def sync_lasers_to_millmage_libraries(
    lasers: List[Dict[str, Any]],
    tool_dirs: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    """
    Sync MMLASER profiles into:
      1. Standalone MMLASER.tools ({'Laser': {...}})
      2. MillMageDefault.tools (non-destructive merge of ONLY 'Laser' key)
    """
    target_dirs = [Path(p) for p in tool_dirs] if tool_dirs is not None else discover_millmage_tool_dirs()
    laser_folder = build_laser_folder_map(lasers)
    written: List[str] = []
    errors: List[str] = []

    for tdir in target_dirs:
        try:
            tdir.mkdir(parents=True, exist_ok=True)
            standalone_p = tdir / "MMLASER.tools"
            standalone_p.write_text(json.dumps({LASER_CATEGORY: laser_folder}, indent=4) + "\n", encoding="utf-8")
            written.append(str(standalone_p))

            default_p = tdir / "MillMageDefault.tools"
            _merge_laser_folder_into_file(default_p, laser_folder)
            written.append(str(default_p))
        except Exception as exc:
            msg = f"{tdir}: {exc}"
            errors.append(msg)
            print(f"[MIL-SPEC HANDLED FAULT] mm_tools_sync.sync({tdir}): {exc}", file=sys.stderr)

    return {
        "category": LASER_CATEGORY,
        "lasers_count": len(lasers),
        "written": written,
        "errors": errors,
    }
