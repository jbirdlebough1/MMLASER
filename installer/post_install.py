"""
installer/post_install.py
Post-install configurator for MMLASER:
  - Non-destructively merges ONLY the 'Laser' WebTool key into MillMage webtools.json
    and debug_webtools.json (preserving CLE, Vellum, JStart, FluidNC, and third-party tools).
  - Initializes/syncs the 'Laser' folder inside MillMage ToolLibraries cleanly.
  - Scoped stop/start targeting ONLY port 8085 / MMLASER*core/server.py.
"""
import argparse
import json
import os
import stat
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.laser_store import DEFAULT_STORE_PATH, LaserStore
from core.mm_tools_sync import sync_lasers_to_millmage_libraries

WEBTOOL_TEMPLATE_PATH = Path(__file__).resolve().parent / "webtools_mm_laser.json"
MMLASER_PORT = 8085


def discover_millmage_config_dirs(local_appdata: Optional[Path] = None, roaming_appdata: Optional[Path] = None) -> List[Path]:
    """Locate existing MillMage config directories across user profiles (LocalAppData and Roaming AppData)."""
    appdata_roots: List[Path] = []
    if local_appdata is not None or roaming_appdata is not None:
        if local_appdata is not None:
            appdata_roots.append(Path(local_appdata))
        if roaming_appdata is not None:
            appdata_roots.append(Path(roaming_appdata))
    else:
        appdata_roots.extend([
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")),
            Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")),
        ])
        users_root = Path(r"C:\Users")
        if users_root.exists():
            try:
                for user_dir in users_root.iterdir():
                    if user_dir.is_dir() and user_dir.name.lower() not in ("default", "default user", "public", "all users"):
                        appdata_roots.append(user_dir / "AppData" / "Local")
                        appdata_roots.append(user_dir / "AppData" / "Roaming")
            except Exception as scan_err:
                print(f"[MIL-SPEC HANDLED FAULT] post_install.discover_millmage_config_dirs.scan: {scan_err}", file=sys.stderr)

    dirs: List[Path] = []
    seen = set()
    for base in appdata_roots:
        for folder in ("MillMage", "MillMage_PreRelease"):
            cand = base / folder
            if cand.exists() and cand.is_dir():
                key = str(cand.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    dirs.append(cand)
    return dirs


def merge_laser_webtool_file(target_json: Path, template_entries: Dict[str, Any]) -> bool:
    """
    Merge ONLY MMLASER-owned keys ('Laser') into an existing webtools.json file.
    Unlocks read-only attribute before writing and re-locks read-only afterward so MillMage preserves the menu entry.
    """
    existing: Dict[str, Any] = {}
    if target_json.exists():
        try:
            os.chmod(target_json, stat.S_IWRITE | stat.S_IREAD)
        except Exception as chmod_err:
            print(f"[MIL-SPEC HANDLED FAULT] post_install.merge_laser_webtool_file.unlock({target_json}): {chmod_err}", file=sys.stderr)
        try:
            loaded = json.loads(target_json.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] post_install.merge_laser_webtool_file.read({target_json}): {exc}", file=sys.stderr)
            existing = {}

    for key, val in template_entries.items():
        existing[key] = val

    target_json.parent.mkdir(parents=True, exist_ok=True)
    target_json.write_text(json.dumps(existing, indent=4) + "\n", encoding="utf-8")
    try:
        os.chmod(target_json, stat.S_IREAD)
    except Exception as lock_err:
        print(f"[MIL-SPEC HANDLED FAULT] post_install.merge_laser_webtool_file.relock({target_json}): {lock_err}", file=sys.stderr)
    return True


def install_millmage_webtool(
    local_appdata: Optional[Path] = None,
    roaming_appdata: Optional[Path] = None,
    template_path: Optional[Path] = None,
) -> List[str]:
    """Merge 'Laser' WebTool into all detected MillMage webtools.json / debug_webtools.json files."""
    tpl_file = Path(template_path) if template_path else WEBTOOL_TEMPLATE_PATH
    tpl = json.loads(tpl_file.read_text(encoding="utf-8"))
    updated: List[str] = []
    for cfg_dir in discover_millmage_config_dirs(local_appdata, roaming_appdata):
        for fname in ("webtools.json", "debug_webtools.json"):
            dst = cfg_dir / fname
            try:
                merge_laser_webtool_file(dst, tpl)
                updated.append(str(dst))
            except Exception as exc:
                print(f"[MIL-SPEC HANDLED FAULT] post_install.install_millmage_webtool({dst}): {exc}", file=sys.stderr)
    return updated


def stop_mmlaser_daemon_only(port: int = MMLASER_PORT) -> None:
    """Stop ONLY MMLASER server processes (TCP port 8085 or MMLASER core\\server.py)."""
    ps_cmd = (
        f"Get-NetTCPConnection -LocalPort {int(port)} -ErrorAction SilentlyContinue | "
        "Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { "
        "Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }; "
        "Get-CimInstance Win32_Process | Where-Object { "
        "($_.Name -like 'python*') -and ($_.CommandLine -like '*MMLASER*server.py*') } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=cflags,
        )
    except Exception as exc:
        print(f"[MIL-SPEC HANDLED FAULT] post_install.stop_mmlaser_daemon_only: {exc}", file=sys.stderr)


def start_mmlaser_daemon(port: int = MMLASER_PORT) -> bool:
    """Start MMLASER HTTP server daemon and wait briefly for /api/health == 200."""
    stop_mmlaser_daemon_only(port)
    py_exe = PROJECT_ROOT / "python_runtime" / "pythonw.exe"
    if not py_exe.exists():
        py_exe = Path(sys.executable)
    server_script = PROJECT_ROOT / "core" / "server.py"
    try:
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen([str(py_exe), str(server_script), "--port", str(port)], cwd=str(PROJECT_ROOT), creationflags=cflags)
    except Exception as exc:
        print(f"[MIL-SPEC HANDLED FAULT] post_install.start_mmlaser_daemon.launch: {exc}", file=sys.stderr)
        return False

    for _ in range(20):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.5) as resp:
                if resp.status == 200:
                    return True
        except Exception as poll_err:
            print(f"[MIL-SPEC HANDLED FAULT] post_install.start_mmlaser_daemon.poll: {poll_err}", file=sys.stderr)
            time.sleep(0.2)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="MMLASER post-install setup")
    parser.add_argument("--skip-server-start", action="store_true")
    args = parser.parse_args()

    wt_files = install_millmage_webtool()
    print(f"[MMLASER] Merged 'Laser' WebTool into {len(wt_files)} MillMage config file(s).")

    store = LaserStore(DEFAULT_STORE_PATH)
    sync_res = sync_lasers_to_millmage_libraries(store.list_lasers())
    print(f"[MMLASER] Synced 'Laser' Tool Library ({sync_res['lasers_count']} laser(s), {len(sync_res['written'])} file(s)).")

    if args.skip_server_start:
        stop_mmlaser_daemon_only(MMLASER_PORT)
    else:
        ok = start_mmlaser_daemon(MMLASER_PORT)
        print(f"[MMLASER] Daemon started on 127.0.0.1:{MMLASER_PORT}: {ok}")


if __name__ == "__main__":
    main()
