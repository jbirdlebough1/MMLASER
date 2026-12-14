"""
core/mm_project_bridge.py
MillMage XML (.mage) bridge, alternating companion reloader, and post-close UDP 19845 FORCELOAD dispatcher.
Zero Z-axis focus movement is ever injected into Operations or ToolDefs.
"""
import ctypes
import ctypes.wintypes
import json
import os
import re
import shutil
import socket
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.laser_store import FREQ_MAX_HZ, FREQ_MIN_HZ, compute_effective_watts, compute_s_value

EXCLUDED_MM_STEMS = {
    "", "untitled", "new", "millmage", "millmage pro", "laser", "mmlaser",
    "cle", "cle 3d cam hub", "vellum", "jstart", "jumpstart", "fluidnc",
}
WEBTOOL_WINDOW_TITLES = ("laser", "mmlaser", "cle", "cle 3d cam hub", "jstart", "vellum", "fluidnc")


class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.wintypes.DWORD),
        ("cntUsage", ctypes.wintypes.DWORD),
        ("th32ProcessID", ctypes.wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.wintypes.DWORD),
        ("cntThreads", ctypes.wintypes.DWORD),
        ("th32ParentProcessID", ctypes.wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("szExeFile", ctypes.c_char * 260),
    ]


def _get_millmage_pids() -> set:
    """Return PIDs for running MillMage processes via Win32 Toolhelp snapshot."""
    pids = set()
    try:
        kernel32 = ctypes.windll.kernel32
        snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == -1:
            return pids
        pe = _PROCESSENTRY32()
        pe.dwSize = ctypes.sizeof(_PROCESSENTRY32)
        ok = kernel32.Process32First(snap, ctypes.byref(pe))
        while ok:
            exe_name = pe.szExeFile.decode("latin1", errors="ignore").lower()
            if "millmage" in exe_name:
                pids.add(pe.th32ProcessID)
            ok = kernel32.Process32Next(snap, ctypes.byref(pe))
        kernel32.CloseHandle(snap)
    except Exception as exc:
        print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge._get_millmage_pids: {exc}", file=sys.stderr)
    return pids


def get_mm_process_window_titles(app_name: str = "millmage") -> List[str]:
    """Return all visible window titles belonging to MillMage processes."""
    target_pids = _get_millmage_pids()
    if not target_pids:
        return []
    titles: List[str] = []
    try:
        user32 = ctypes.windll.user32
        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                win_pid = ctypes.wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
                if win_pid.value not in target_pids:
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value:
                    titles.append(buf.value)
            except Exception as cb_err:
                print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.get_mm_process_window_titles.cb: {cb_err}", file=sys.stderr)
            return True

        user32.EnumWindows(enum_proc_t(_cb), 0)
    except Exception as exc:
        print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.get_mm_process_window_titles: {exc}", file=sys.stderr)
    return titles


def focus_mm_window() -> bool:
    """Bring main MillMage window to foreground, excluding WebTool popup windows."""
    target_pids = _get_millmage_pids()
    if not target_pids:
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        cur_tid = kernel32.GetCurrentThreadId()
        focused = []
        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                win_pid = ctypes.wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
                if win_pid.value not in target_pids:
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                low = buf.value.strip().lower()
                if low in WEBTOOL_WINDOW_TITLES:
                    return True
                if "millmage" in low or ".mage" in low:
                    focused.append(hwnd)
                    tid = user32.GetWindowThreadProcessId(hwnd, None)
                    if tid and tid != cur_tid:
                        try:
                            user32.AttachThreadInput(cur_tid, tid, True)
                        except Exception as ae:
                            print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.focus.attach: {ae}", file=sys.stderr)
                    user32.ShowWindow(hwnd, 9)
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                    if tid and tid != cur_tid:
                        try:
                            user32.AttachThreadInput(cur_tid, tid, False)
                        except Exception as de:
                            print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.focus.detach: {de}", file=sys.stderr)
                    return False
            except Exception as cb_err:
                print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.focus.cb: {cb_err}", file=sys.stderr)
            return True

        user32.EnumWindows(enum_proc_t(_cb), 0)
        return bool(focused)
    except Exception as exc:
        print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.focus_mm_window: {exc}", file=sys.stderr)
        return False


def is_excluded_mm_stem(stem: str) -> bool:
    """Return True if window title stem represents untitled/WebTool rather than a saved project."""
    if not stem:
        return True
    cleaned = stem.strip(" \t\r\n<>()[]*").lower()
    if not cleaned or cleaned in EXCLUDED_MM_STEMS or "untitled" in cleaned:
        return True
    if any(tok in cleaned for tok in ("millmage", "mmlaser", "cle 3d", "vellum", "jumpstart", "fluidnc")):
        return True
    return False


def extract_stem_from_mm_title(title: str) -> Optional[str]:
    """Extract saved .mage project stem from a MillMage main window title."""
    if not title:
        return None
    low = title.strip().lower()
    if low in WEBTOOL_WINDOW_TITLES or "millmage" not in low:
        return None
    left = title.split(" - MillMage")[0].strip()
    if " - " in left:
        left = left.split(" - ")[0].strip()
    left = left.lstrip("* ").rstrip(" *")
    if left.lower().endswith(".mage"):
        left = left[:-5]
    if is_excluded_mm_stem(left):
        return None
    return left


def _get_mm_prefs_paths(local_appdata: Optional[Path] = None) -> List[Path]:
    """Return existing MillMage prefs.ini paths in preference order."""
    base = Path(local_appdata) if local_appdata else Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    out = []
    for sub in ("MillMage_PreRelease", "MillMage"):
        p = base / sub / "prefs.ini"
        if p.exists():
            out.append(p)
    return out


def get_mm_recent_files(local_appdata: Optional[Path] = None) -> List[Path]:
    """Return RecentFiles paths from MillMage prefs.ini."""
    recent: List[Path] = []
    seen = set()
    for p in _get_mm_prefs_paths(local_appdata):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            for item in data.get("RecentFiles", []):
                fp = Path(item)
                key = str(fp).lower()
                if key not in seen and fp.exists():
                    seen.add(key)
                    recent.append(fp)
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.get_mm_recent_files({p}): {exc}", file=sys.stderr)
    return recent


def inspect_mage_operations(mage_path: str) -> Dict[str, Any]:
    """Parse Layer and Operation elements from a .mage XML file."""
    p = Path(mage_path)
    if not p.exists():
        return {"operations": [], "layers": []}
    try:
        root = ET.parse(str(p)).getroot()
    except Exception as exc:
        print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.inspect_mage_operations({mage_path}): {exc}", file=sys.stderr)
        return {"operations": [], "layers": []}

    ops = []
    for idx, op in enumerate(root.findall("Operation")):
        nm_el = op.find("name")
        sd_el = op.find("startDepth")
        fd_el = op.find("finalDepth")
        spd_el = op.find("spindleSpeed")
        feed_el = op.find("feedRate")
        td = op.find("ToolDef")
        tname = td.find("name").attrib.get("Value", "") if (td is not None and td.find("name") is not None) else ""
        ops.append({
            "index": idx,
            "type": op.attrib.get("type", "Profile"),
            "shapes_layer": op.attrib.get("Shapes", "1"),
            "name": nm_el.attrib.get("Value", f"Op {idx + 1}") if nm_el is not None else f"Op {idx + 1}",
            "tool_name": tname,
            "spindle_speed": spd_el.attrib.get("Value", "0") if spd_el is not None else "0",
            "feed_rate": feed_el.attrib.get("Value", "0") if feed_el is not None else "0",
            "start_depth": sd_el.attrib.get("Value", "0") if sd_el is not None else "0",
            "final_depth": fd_el.attrib.get("Value", "0") if fd_el is not None else "0",
        })

    layers = []
    for lyr in root.findall("Layer"):
        layers.append({
            "index": lyr.attrib.get("Index", lyr.attrib.get("index", "")),
            "name": lyr.attrib.get("Name", ""),
        })
    return {"operations": ops, "layers": layers}


def detect_active_mm_project(local_appdata: Optional[Path] = None) -> Dict[str, Any]:
    """Resolve currently open saved .mage project in MillMage without hijacking stale files."""
    titles = get_mm_process_window_titles("millmage")
    if not titles:
        return {"status": "none", "message": "MillMage not running", "project_path": "", "operations": [], "layers": []}

    active_stem = None
    for t in titles:
        st = extract_stem_from_mm_title(t)
        if st:
            active_stem = st
            break

    if not active_stem:
        return {
            "status": "untitled",
            "message": "MillMage workspace is untitled — save project as .mage or create shapes first",
            "project_path": "",
            "operations": [],
            "layers": [],
        }

    for cand in get_mm_recent_files(local_appdata):
        if cand.stem.lower() == active_stem.lower():
            parsed = inspect_mage_operations(str(cand))
            return {
                "status": "ok",
                "project_path": str(cand),
                "project_name": cand.name,
                "project_stem": cand.stem,
                "operations": parsed["operations"],
                "layers": parsed["layers"],
            }

    return {
        "status": "not_found",
        "message": f"Active title stem '{active_stem}' not yet saved to RecentFiles",
        "project_path": "",
        "project_stem": active_stem,
        "operations": [],
        "layers": [],
    }


def next_mmlaser_companion_path(src: Path) -> Path:
    """Return alternating companion .mage filename (_mmlaser.mage <-> _mmlaser2.mage)."""
    stem = src.stem
    low = stem.lower()
    if low.endswith("_mmlaser2"):
        return src.with_name(f"{stem[:-9]}_mmlaser.mage")
    if low.endswith("_mmlaser"):
        return src.with_name(f"{stem[:-8]}_mmlaser2.mage")
    return src.with_name(f"{stem}_mmlaser.mage")


def _set_child_val(parent: ET.Element, tag: str, value: str) -> ET.Element:
    el = parent.find(tag)
    if el is None:
        el = ET.SubElement(parent, tag)
    el.attrib["Value"] = str(value)
    return el


def _build_laser_tool_def(
    laser: Dict[str, Any],
    s_value: int,
    freq_hz: int,
    feed_mm_s: float,
    power_pct: float,
    eff_watts: float,
) -> ET.Element:
    """Build native MillMage <ToolDef> representing the laser spot/power/focus datum (feeds in mm/s)."""
    td = ET.Element("ToolDef")
    tool_label = (
        f"{laser['name']} | {power_pct:g}% ({eff_watts:g}W/{float(laser['optical_watts']):g}W) | "
        f"{freq_hz}Hz | F:{float(laser['focal_length_mm']):g}mm | "
        f"{float(laser['beam_x_mm']):g}x{float(laser['beam_y_mm']):g}mm"
    )
    ET.SubElement(td, "name", {"Value": tool_label})
    ET.SubElement(td, "type", {"Value": "End Mill"})
    ET.SubElement(td, "index", {"Value": "1"})
    ET.SubElement(td, "diameter", {"Value": f"{float(laser['kerf_mm']):.4f}"})
    ET.SubElement(td, "length", {"Value": f"{float(laser['focal_length_mm']):.3f}"})
    ET.SubElement(td, "fluteCount", {"Value": "1"})
    ET.SubElement(td, "feedRate", {"Value": f"{feed_mm_s:.4f}"})
    ET.SubElement(td, "plungeRate", {"Value": f"{feed_mm_s:.4f}"})
    ET.SubElement(td, "rampRate", {"Value": f"{feed_mm_s:.4f}"})
    ET.SubElement(td, "rampAngle", {"Value": "0"})
    ET.SubElement(td, "spindleSpeed", {"Value": str(int(s_value))})
    ET.SubElement(td, "passDepth", {"Value": "0.1"})
    ET.SubElement(td, "stepOver", {"Value": f"{float(laser['line_interval_mm']):.4f}"})
    ET.SubElement(td, "metricTool", {"Value": "1"})
    return td


def _reorder_mage_children(root: ET.Element) -> None:
    """Maintain canonical MillMage XML section ordering."""
    header_tags = {"Thumbnail", "CNCProjectSetup", "VariableText", "UIPrefs"}
    headers, cuts, layers, shapes, ops, other = [], [], [], [], [], []
    for child in list(root):
        if child.tag in header_tags:
            headers.append(child)
        elif child.tag == "CutSetting":
            cuts.append(child)
        elif child.tag == "Layer":
            layers.append(child)
        elif child.tag == "Shape":
            shapes.append(child)
        elif child.tag == "Operation":
            ops.append(child)
        else:
            other.append(child)
    for child in list(root):
        root.remove(child)
    for grp in (headers, cuts, layers, shapes, ops, other):
        for el in grp:
            root.append(el)


def apply_laser_to_mage(
    mage_path: str,
    laser: Dict[str, Any],
    power_pct_override: Optional[float] = None,
    freq_hz_override: Optional[int] = None,
    feed_rate_override: Optional[float] = None,
    target_op_indexes: Optional[List[int]] = None,
    target_layer: int = 1,
) -> Dict[str, Any]:
    """
    Apply laser parameters into a fresh alternating companion .mage file (_mmlaser <-> _mmlaser2).
    Zero Z-axis focus plunge is ever written: startDepth/finalDepth/passDepth remain 0.
    """
    src = Path(mage_path)
    if not src.exists():
        raise FileNotFoundError(f"MillMage project not found: {mage_path}")

    pct = float(laser["power_pct"] if power_pct_override is None else power_pct_override)
    if not (0.0 <= pct <= 100.0):
        raise ValueError(f"Power must be 0..100%, got {pct}%")

    freq_hz = int(round(float(laser["freq_hz"] if freq_hz_override is None else freq_hz_override)))
    if not (FREQ_MIN_HZ <= freq_hz <= FREQ_MAX_HZ):
        raise ValueError(f"Frequency must be {FREQ_MIN_HZ}..{FREQ_MAX_HZ} Hz, got {freq_hz}")

    feed_mm_min = float(laser["feed_rate_mm_min"] if feed_rate_override is None else feed_rate_override)
    if feed_mm_min <= 0.0:
        raise ValueError("Feed rate must be > 0")
    feed_mm_s = round(feed_mm_min / 60.0, 4)

    s_value = compute_s_value(pct, int(laser["s_max"]))
    eff_watts = compute_effective_watts(float(laser["optical_watts"]), pct)
    focal_mm = float(laser["focal_length_mm"])
    bx = float(laser["beam_x_mm"])
    by = float(laser["beam_y_mm"])
    interval = float(laser["line_interval_mm"])

    companion = next_mmlaser_companion_path(src)
    shutil.copy2(str(src), str(companion))

    tree = ET.parse(str(companion))
    root = tree.getroot()
    if root.tag != "MillMageProject":
        raise ValueError(f"Expected <MillMageProject> root, got <{root.tag}>")

    ops = root.findall("Operation")
    if not ops:
        ch = max(1, int(target_layer))
        new_op = ET.SubElement(root, "Operation", {"type": "Profile", "Shapes": str(ch)})
        ops = [new_op]
        selected_indices = {0}
    else:
        selected_indices = set(target_op_indexes) if target_op_indexes else set(range(len(ops)))

    updated_count = 0
    for idx, op in enumerate(ops):
        if idx not in selected_indices:
            continue
        existing_td = op.find("ToolDef")
        if existing_td is not None:
            op.remove(existing_td)
        new_td = _build_laser_tool_def(laser, s_value, freq_hz, feed_mm_s, pct, eff_watts)
        op.insert(0, new_td)

        shapes_ch = str(op.attrib.get("Shapes", target_layer) or target_layer)
        ch_num = int(shapes_ch) if shapes_ch.isdigit() else int(target_layer)
        label = (
            f"Laser Op {idx + 1} (C{ch_num:02d}) "
            f"[{laser['name']} | {pct:g}% ({eff_watts:g}W) | {freq_hz}Hz | "
            f"F:{focal_mm:g}mm | {bx:g}x{by:g}mm]"
        )
        _set_child_val(op, "doAutoUseLayer", "1")
        _set_child_val(op, "autoUseLayer", shapes_ch)
        _set_child_val(op, "doOutput", "1")
        _set_child_val(op, "feedRate", f"{feed_mm_s:.4f}")
        _set_child_val(op, "plungeRate", f"{feed_mm_s:.4f}")
        _set_child_val(op, "rampRate", f"{feed_mm_s:.4f}")
        _set_child_val(op, "rampAngle", "0")
        _set_child_val(op, "whichSide", "0")
        _set_child_val(op, "cutEntryType", "0")
        _set_child_val(op, "useTrochoidal", "0")
        _set_child_val(op, "halfCircle", "0")
        _set_child_val(op, "coolant", "0")
        _set_child_val(op, "vacuum", "0")
        _set_child_val(op, "doTabs", "0")
        _set_child_val(op, "passDepth", "0.1")
        _set_child_val(op, "startDepth", "0")
        _set_child_val(op, "finalDepth", "0.1")
        _set_child_val(op, "spindleSpeed", str(int(s_value)))
        _set_child_val(op, "stepOver", f"{interval:.4f}")
        _set_child_val(op, "name", label)
        updated_count += 1

    _reorder_mage_children(root)
    tree.write(str(companion), encoding="utf-8", xml_declaration=True)

    return {
        "status": "ok",
        "source_path": str(src),
        "project_path": str(companion),
        "project_name": companion.name,
        "operations_updated": updated_count,
        "s_value": s_value,
        "effective_watts": eff_watts,
        "freq_hz": freq_hz,
    }


def _is_laser_webtool_title(title: str) -> bool:
    """Return True when window title matches MMLASER's open WebTool dock."""
    t = (title or "").strip().lower()
    return t in ("laser", "mmlaser", "mmlaser - millmage laser extension") or "mmlaser" in t


def dispatch_mm_post_close_forceload(
    p_path: str,
    initial_delay: float = 0.6,
    poll_interval: float = 0.1,
    settle_delay: float = 0.25,
    verify_delay: float = 0.5,
    max_wait_polls: int = 30,
    max_attempts: int = 3,
) -> Dict[str, Any]:
    """
    Wait until MMLASER WebTool closes, then dispatch FORCELOAD:<p_path> to MillMage UDP 19845
    and retry until MillMage window title switches to the companion stem.
    """
    if initial_delay > 0:
        time.sleep(initial_delay)

    webtool_closed = False
    for _ in range(max_wait_polls):
        titles = get_mm_process_window_titles("millmage")
        if not any(_is_laser_webtool_title(t) for t in titles):
            webtool_closed = True
            break
        if poll_interval > 0:
            time.sleep(poll_interval)

    if settle_delay > 0:
        time.sleep(settle_delay)

    expected_stem = Path(p_path).stem.lower()
    verified = False
    attempts = 0
    latest_titles: List[str] = []

    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.5)
            cmd = f"FORCELOAD:{p_path}".encode("utf-8")
            sock.sendto(cmd, ("127.0.0.1", 19845))
            sock.close()
            print(f"[MMLASER] Dispatched post-close UDP FORCELOAD ({attempt}/{max_attempts}): {p_path}")
        except Exception as ue:
            print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.dispatch_forceload.udp_19845: {ue}", file=sys.stderr)

        if verify_delay > 0:
            time.sleep(verify_delay)

        latest_titles = get_mm_process_window_titles("millmage")
        for t in latest_titles:
            cand = (extract_stem_from_mm_title(t) or "").lower()
            if (expected_stem and cand == expected_stem) or (expected_stem and expected_stem in t.lower()):
                verified = True
                break
        if verified:
            break

    focus_mm_window()
    return {
        "verified": verified,
        "attempts": attempts,
        "webtool_closed": webtool_closed,
        "titles": latest_titles[:2],
    }


def enable_mm_variable_laser_power(prefs_paths: Optional[List[Path]] = None, enable: bool = True) -> int:
    """Safely toggle VariableLaserPower inside MillMage prefs.ini DeviceList settings."""
    targets = [Path(p) for p in prefs_paths] if prefs_paths is not None else _get_mm_prefs_paths()
    updated = 0
    for p in targets:
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            changed = False
            for dev in data.get("DeviceList", []):
                if isinstance(dev, dict) and isinstance(dev.get("Settings"), dict):
                    if dev["Settings"].get("VariableLaserPower") != bool(enable):
                        dev["Settings"]["VariableLaserPower"] = bool(enable)
                        changed = True
            if changed:
                p.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8")
                updated += 1
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] mm_project_bridge.enable_mm_variable_laser_power({p}): {exc}", file=sys.stderr)
    return updated
