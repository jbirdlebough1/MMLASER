"""
core/server.py
Standalone HTTP daemon (127.0.0.1:8085) for the MMLASER MillMage WebTool Extension.
Runs completely independent of CLE (:8080), BFM (:8999), and CLEBUGGER (:10000).
"""
import argparse
import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.gcode_post import build_laser_header, post_process_gcode
from core.laser_store import DEFAULT_STORE_PATH, LaserStore
from core.mm_project_bridge import (
    apply_laser_to_mage,
    detect_active_mm_project,
    dispatch_mm_post_close_forceload,
    enable_mm_variable_laser_power,
)
from core.mm_tools_sync import sync_lasers_to_millmage_libraries

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8085
UI_HTM_PATH = PROJECT_ROOT / "tools" / "mmlaser" / "index.htm"
BLANK_CLOSE_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="1mm" height="1mm"/>\n'


class MMLaserServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying an isolated LaserStore instance and sync settings."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address,
        RequestHandlerClass,
        store: Optional[LaserStore] = None,
        tool_dirs: Optional[list] = None,
        sync_on_write: bool = True,
    ):
        self.store = store or LaserStore(DEFAULT_STORE_PATH)
        self.tool_dirs = tool_dirs
        self.sync_on_write = sync_on_write
        super().__init__(server_address, RequestHandlerClass)


class MMLaserHandler(BaseHTTPRequestHandler):
    """REST + WebTool UI handler for MMLASER."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        return

    def _set_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, obj: Dict[str, Any], status: int = 200) -> None:
        body = json.dumps(obj, indent=2).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] server._send_json: {exc}", file=sys.stderr)

    def _send_bytes(self, body: bytes, content_type: str, extra_headers: Optional[Dict[str, str]] = None, status: int = 200) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] server._send_bytes: {exc}", file=sys.stderr)

    def _read_json_body(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            print(f"[MIL-SPEC HANDLED FAULT] server._read_json_body.length: {exc}", file=sys.stderr)
            raise ValueError("Invalid Content-Length header") from exc
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            print(f"[MIL-SPEC HANDLED FAULT] server._read_json_body.parse: {exc}", file=sys.stderr)
            raise ValueError("Request body must be valid JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._set_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.htm", "/mmlaser", "/laser"):
            if not UI_HTM_PATH.exists():
                self._send_json({"status": "error", "message": "MMLASER UI missing"}, 500)
                return
            self._send_bytes(UI_HTM_PATH.read_bytes(), "text/html; charset=utf-8")
            return

        if path == "/api/health":
            self._send_json({
                "status": "ok",
                "service": "MMLASER",
                "port": self.server.server_address[1],
                "version": "0.1.0",
            })
            return

        if path == "/api/lasers":
            lasers = self.server.store.list_lasers()
            self._send_json({"status": "ok", "lasers": lasers, "count": len(lasers)})
            return

        if path == "/api/mm/active-project":
            res = detect_active_mm_project()
            self._send_json(res)
            return

        if path == "/api/mm/close-dock":
            self._send_bytes(
                BLANK_CLOSE_SVG,
                "image/svg+xml",
                extra_headers={"Content-Disposition": 'attachment; filename="mmlaser_return.svg"'},
            )
            return

        if path == "/api/tools/sync":
            lasers = self.server.store.list_lasers()
            sync_res = sync_lasers_to_millmage_libraries(lasers, tool_dirs=self.server.tool_dirs)
            self._send_json({"status": "ok", "sync": sync_res})
            return

        self._send_json({"status": "error", "message": f"Unknown route: {path}"}, 404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except ValueError as err:
            print(f"[MIL-SPEC HANDLED FAULT] server.do_POST.body: {err}", file=sys.stderr)
            self._send_json({"status": "error", "message": str(err)}, 400)
            return

        if path == "/api/lasers":
            try:
                saved = self.server.store.upsert_laser(body)
                sync_res = (
                    sync_lasers_to_millmage_libraries(self.server.store.list_lasers(), tool_dirs=self.server.tool_dirs)
                    if self.server.sync_on_write else {"lasers_count": len(self.server.store.list_lasers()), "written": [], "errors": []}
                )
                self._send_json({"status": "ok", "laser": saved, "sync": sync_res})
            except ValueError as verr:
                print(f"[MIL-SPEC HANDLED FAULT] server.POST /api/lasers validation: {verr}", file=sys.stderr)
                self._send_json({"status": "error", "message": str(verr)}, 400)
            except Exception as exc:
                print(f"[MIL-SPEC HANDLED FAULT] server.POST /api/lasers: {exc}", file=sys.stderr)
                self._send_json({"status": "error", "message": str(exc)}, 500)
            return

        if path == "/api/mm/apply-laser":
            laser_id = str(body.get("laser_id", "")).strip()
            laser = self.server.store.get_laser(laser_id)
            if not laser:
                self._send_json({"status": "error", "message": f"Laser not found: {laser_id}"}, 404)
                return
            project_path = str(body.get("project_path", "")).strip()
            if not project_path:
                detected = detect_active_mm_project()
                project_path = detected.get("project_path", "")
            if not project_path:
                self._send_json({"status": "error", "message": "No active saved MillMage (.mage) project found. Save your project first or select a .mage file."}, 400)
                return
            try:
                res = apply_laser_to_mage(
                    mage_path=project_path,
                    laser=laser,
                    power_pct_override=body.get("power_pct"),
                    freq_hz_override=body.get("freq_hz"),
                    feed_rate_override=body.get("feed_rate_mm_min"),
                    target_op_indexes=body.get("op_indexes"),
                    target_layer=int(body.get("target_layer", 1)),
                )
                if body.get("enable_variable_power", laser.get("pwm_mode") == "M4"):
                    enable_mm_variable_laser_power()
                if body.get("trigger_reload", True):
                    threading.Thread(
                        target=dispatch_mm_post_close_forceload,
                        args=(res["project_path"],),
                        daemon=True,
                    ).start()
                res["close_dock_url"] = "/api/mm/close-dock?t=1"
                self._send_json(res)
            except ValueError as verr:
                print(f"[MIL-SPEC HANDLED FAULT] server.POST /api/mm/apply-laser validation: {verr}", file=sys.stderr)
                self._send_json({"status": "error", "message": str(verr)}, 400)
            except Exception as exc:
                print(f"[MIL-SPEC HANDLED FAULT] server.POST /api/mm/apply-laser: {exc}", file=sys.stderr)
                self._send_json({"status": "error", "message": str(exc)}, 500)
            return

        if path in ("/api/gcode/preview", "/api/gcode/post-process"):
            laser_id = str(body.get("laser_id", "")).strip()
            laser = self.server.store.get_laser(laser_id)
            if not laser:
                self._send_json({"status": "error", "message": f"Laser not found: {laser_id}"}, 404)
                return
            try:
                pct = body.get("power_pct")
                hz = body.get("freq_hz")
                emit_grbl_freq = bool(body.get("emit_grbl_freq", True))
                if path == "/api/gcode/preview":
                    gcode = build_laser_header(laser, power_pct_override=pct, freq_hz_override=hz, emit_grbl_freq=emit_grbl_freq)
                else:
                    gcode = post_process_gcode(
                        raw_gcode=str(body.get("gcode", "")),
                        laser=laser,
                        power_pct_override=pct,
                        freq_hz_override=hz,
                        emit_grbl_freq=emit_grbl_freq,
                        remap_spindle_power=bool(body.get("remap_spindle_power", True)),
                    )
                self._send_json({"status": "ok", "gcode": gcode, "controller": laser["controller"]})
            except ValueError as verr:
                print(f"[MIL-SPEC HANDLED FAULT] server.POST {path} validation: {verr}", file=sys.stderr)
                self._send_json({"status": "error", "message": str(verr)}, 400)
            except Exception as exc:
                print(f"[MIL-SPEC HANDLED FAULT] server.POST {path}: {exc}", file=sys.stderr)
                self._send_json({"status": "error", "message": str(exc)}, 500)
            return

        self._send_json({"status": "error", "message": f"Unknown route: {path}"}, 404)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/lasers":
            self._send_json({"status": "error", "message": f"Unknown route: {parsed.path}"}, 404)
            return
        query = urllib.parse.parse_qs(parsed.query)
        laser_id = (query.get("id") or [""])[0].strip()
        if not laser_id:
            self._send_json({"status": "error", "message": "Missing query parameter 'id'"}, 400)
            return
        deleted = self.server.store.delete_laser(laser_id)
        if not deleted:
            self._send_json({"status": "error", "message": f"Laser not found: {laser_id}"}, 404)
            return
        sync_res = (
            sync_lasers_to_millmage_libraries(self.server.store.list_lasers(), tool_dirs=self.server.tool_dirs)
            if self.server.sync_on_write else {"lasers_count": len(self.server.store.list_lasers()), "written": [], "errors": []}
        )
        self._send_json({"status": "ok", "deleted": laser_id, "sync": sync_res})


def main() -> None:
    parser = argparse.ArgumentParser(description="MMLASER MillMage Laser Extension Daemon")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    srv = MMLaserServer((args.host, args.port), MMLaserHandler)
    print(f"[MMLASER] Listening on http://{args.host}:{args.port}/?caller=mm")
    try:
        srv.serve_forever()
    except KeyboardInterrupt as ki:
        print(f"[MIL-SPEC HANDLED FAULT] server.main shutdown requested: {ki!r}", file=sys.stderr)
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
