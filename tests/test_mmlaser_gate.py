"""
tests/test_mmlaser_gate.py
7-Gate MIL-SPEC Release Verification Suite for D:\MMLASER:
  Gate 1: Full-tree Python AST compile + MIL-SPEC zero-silent-except audit
  Gate 2: LaserStore empty default, optical watts math (70W/5W @ 50%), 5000-25000Hz & field bounds
  Gate 3: Non-destructive MillMage "Laser" Tool Library merge (Baltic Birch / CLE preserved)
  Gate 4: Companion .mage alternation (_mmlaser <-> _mmlaser2), zero Z-plunge, post-close FORCELOAD + retry
  Gate 5: FluidNC vs GRBL G-Code header/post-processor & ZERO Z-focus movement invariant
  Gate 6: Portable HTM JS syntax (node --check) + live HTTP REST route verification
  Gate 7: Non-destructive webtools.json merge + standalone MMLASER_Setup.exe verification
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def gate_1_mil_spec_ast_audit():
    """Gate 1: Every .py under core/ and installer/ compiles with 0 silent except handlers."""
    py_files = sorted(list((PROJECT_ROOT / "core").glob("*.py")) + list((PROJECT_ROOT / "installer").glob("*.py")))
    assert py_files, "No Python files found under core/ or installer/"
    violations = []
    for fp in py_files:
        src = fp.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(fp))
        compile(tree, str(fp), "exec")
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                body = node.body
                is_trivial = (
                    all(isinstance(st, (ast.Pass, ast.Continue, ast.Break)) for st in body)
                    or (len(body) == 1 and isinstance(body[0], ast.Return))
                    or all(isinstance(st, ast.Assign) for st in body)
                )
                seg = ast.get_source_segment(src, node) or ""
                has_raise = any(isinstance(st, ast.Raise) for st in ast.walk(node))
                if is_trivial or ("[MIL-SPEC HANDLED FAULT]" not in seg and not has_raise):
                    violations.append(f"{fp.relative_to(PROJECT_ROOT)}:{node.lineno}")
    assert not violations, f"Silent/non-MIL-SPEC except handlers found: {violations}"
    print(f"[PASS] Gate 1: {len(py_files)} core/*.py & installer/*.py compile cleanly; 0 silent except handlers.")


def gate_2_schema_bounds_and_optical_watts():
    """Gate 2: Zero-data empty default, optical watts calculation, 5000-25000 Hz bounds, FluidNC/GRBL validation."""
    from core.laser_store import LaserStore, validate_laser_profile

    with tempfile.TemporaryDirectory(prefix="mmlaser_g2_") as tmp:
        store = LaserStore(Path(tmp) / "lasers.json")
        assert store.list_lasers() == [], "Initial laser store must be strictly empty (Zero-Data Reality)"

        # Live optical watts parity: 70W @ 50% = 35.0W, 5W @ 50% = 2.5W
        a70 = store.upsert_laser({
            "name": "A70",
            "controller": "fluidnc",
            "optical_watts": 70.0,
            "power_pct": 50.0,
            "pwm_mode": "M4",
            "s_max": 1000,
            "freq_hz": 20000,
            "focal_length_mm": 18.86,
            "focal_reference": "from face of output port (14mm from outer frame)",
            "beam_x_mm": 0.12,
            "beam_y_mm": 0.18,
            "feed_rate_mm_min": 3500,
        })
        assert a70["effective_watts"] == 35.0, f"Expected 35.0W, got {a70}"
        assert a70["s_value"] == 500
        assert a70["kerf_mm"] == 0.18 and a70["line_interval_mm"] == 0.12

        lynyen = store.upsert_laser({
            "name": "Lynyen 5W",
            "controller": "grbl",
            "optical_watts": 5.0,
            "power_pct": 50.0,
            "pwm_mode": "M4",
            "s_max": 1000,
            "freq_hz": 10000,
            "focal_length_mm": 30.0,
            "focal_reference": "from base of outer frame",
            "beam_x_mm": 0.08,
            "beam_y_mm": 0.08,
            "feed_rate_mm_min": 4000,
        })
        assert lynyen["effective_watts"] == 2.5, f"Expected 2.5W, got {lynyen}"
        assert len(store.list_lasers()) == 2

        # Exact boundary frequencies 5000 & 25000 must pass
        assert validate_laser_profile({**lynyen, "freq_hz": 5000})["freq_hz"] == 5000
        assert validate_laser_profile({**lynyen, "freq_hz": 25000})["freq_hz"] == 25000

        # Out-of-range frequencies & invalid fields must raise ValueError
        bad_cases = [
            {**a70, "freq_hz": 4999},
            {**a70, "freq_hz": 25001},
            {**a70, "power_pct": -1},
            {**a70, "power_pct": 100.1},
            {**a70, "optical_watts": 0},
            {**a70, "beam_x_mm": 0},
            {**a70, "beam_y_mm": -0.1},
            {**a70, "controller": "marlin"},
            {**a70, "name": "   "},
        ]
        for idx, bad in enumerate(bad_cases):
            raised = False
            try:
                validate_laser_profile(bad)
            except ValueError:
                raised = True
            assert raised, f"Bad validation case #{idx} was NOT rejected: {bad}"
    print("[PASS] Gate 2: Empty initial store, 70W/5W optical watts math, 5000-25000Hz clamping, and controller bounds verified.")


def gate_3_non_destructive_tool_library_merge():
    """Gate 3: Syncing 'Laser' folder preserves Baltic Birch and CLE Tool Library byte-for-byte."""
    from core.laser_store import validate_laser_profile
    from core.mm_tools_sync import sync_lasers_to_millmage_libraries

    with tempfile.TemporaryDirectory(prefix="mmlaser_g3_") as tmp:
        tdir = Path(tmp) / "ToolLibraries"
        tdir.mkdir(parents=True)
        existing_default = {
            "Baltic Birch": {"{11111111-1111-1111-1111-111111111111}": {"Name": "Existing Endmill", "Diameter": 6.35}},
            "CLE Tool Library": {"{22222222-2222-2222-2222-222222222222}": {"Name": "CLE T1", "Diameter": 6.0}},
        }
        (tdir / "MillMageDefault.tools").write_text(json.dumps(existing_default, indent=4), encoding="utf-8")

        a70 = validate_laser_profile({
            "name": "A70",
            "controller": "fluidnc",
            "optical_watts": 70.0,
            "power_pct": 50.0,
            "freq_hz": 20000,
            "focal_length_mm": 18.86,
            "focal_reference": "from face of output port",
            "beam_x_mm": 0.12,
            "beam_y_mm": 0.18,
            "feed_rate_mm_min": 3600,
        })
        res = sync_lasers_to_millmage_libraries([a70], tool_dirs=[tdir])
        assert not res["errors"], f"Unexpected sync errors: {res}"

        merged = json.loads((tdir / "MillMageDefault.tools").read_text(encoding="utf-8"))
        assert merged["Baltic Birch"] == existing_default["Baltic Birch"], "Baltic Birch was modified!"
        assert merged["CLE Tool Library"] == existing_default["CLE Tool Library"], "CLE Tool Library was modified!"
        assert "Laser" in merged and len(merged["Laser"]) == 1

        entry = next(iter(merged["Laser"].values()))
        assert entry["Category"] == "Laser"
        assert entry["Name"] == "A70 | 50% (35W/70W) | 20000Hz | F:18.86mm | 0.12x0.18mm"
        assert entry["Diameter"] == 0.18
        assert entry["StepOver"] == 0.12
        assert entry["SpindleSpeed"] == 500
        assert abs(entry["FeedRate"] - 60.0) < 0.01  # 3600 mm/min = 60.0 mm/s
        assert abs(entry["PlungeRate"] - 60.0) < 0.01
        assert entry["PassDepth"] == 0.1
        assert "[MMLASER]" in entry["Notes"] and "35W" in entry["Notes"] and "20000Hz" in entry["Notes"]
        assert (tdir / "MMLASER.tools").exists()
    print("[PASS] Gate 3: Non-destructive 'Laser' folder merge into MillMageDefault.tools + MMLASER.tools verified.")


def gate_4_mage_operations_and_post_close_forceload():
    """Gate 4: Applies laser to .mage with zero Z-plunge, _mmlaser/_mmlaser2 alternation, & post-close FORCELOAD retry."""
    from core.laser_store import validate_laser_profile
    from core.mm_project_bridge import apply_laser_to_mage, dispatch_mm_post_close_forceload

    with tempfile.TemporaryDirectory(prefix="mmlaser_g4_") as tmp:
        tdir = Path(tmp)
        proj = tdir / "test_laser_job.mage"
        proj.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<MillMageProject AppVersion="0.9.00" FormatVersion="1">\n'
            '  <Shape Type="Rect" CutIndex="1" LayerIndex="1" W="40" H="30"><XForm>1 0 0 1 200 200</XForm></Shape>\n'
            '  <Operation type="Profile" Shapes="1">\n'
            '    <startDepth Value="5.00" />\n'
            '    <finalDepth Value="10.00" />\n'
            '    <name Value="Old CNC Op" />\n'
            '  </Operation>\n'
            '</MillMageProject>\n',
            encoding="utf-8",
        )
        a70 = validate_laser_profile({
            "name": "A70",
            "controller": "fluidnc",
            "optical_watts": 70.0,
            "power_pct": 50.0,
            "freq_hz": 20000,
            "focal_length_mm": 18.86,
            "focal_reference": "from face of output port",
            "beam_x_mm": 0.12,
            "beam_y_mm": 0.18,
            "feed_rate_mm_min": 3000,
        })

        res1 = apply_laser_to_mage(str(proj), a70)
        comp1 = Path(res1["project_path"])
        assert comp1.name == "test_laser_job_mmlaser.mage" and comp1.exists()
        root1 = ET.parse(str(comp1)).getroot()
        ops1 = root1.findall("Operation")
        assert len(ops1) == 1
        op1 = ops1[0]
        assert op1.find("startDepth").attrib["Value"] == "0", "Zero Z-plunge violated on startDepth!"
        assert op1.find("finalDepth").attrib["Value"] == "0.1", "Single-pass 0.1mm prevents MillMage 0.00mm PassDepth warning!"
        assert op1.find("passDepth").attrib["Value"] == "0.1"
        assert op1.find("feedRate").attrib["Value"] == "50.0000", "feedRate must be mm/s (3000 mm/min = 50.0000 mm/s)!"
        assert op1.find("plungeRate").attrib["Value"] == "50.0000"
        assert op1.find("rampRate").attrib["Value"] == "50.0000"
        assert op1.find("rampAngle").attrib["Value"] == "0"
        assert op1.find("whichSide").attrib["Value"] == "0"
        assert op1.find("cutEntryType").attrib["Value"] == "0"
        assert op1.find("useTrochoidal").attrib["Value"] == "0"
        assert op1.find("coolant").attrib["Value"] == "0"
        assert op1.find("vacuum").attrib["Value"] == "0"
        assert op1.find("doTabs").attrib["Value"] == "0"
        assert op1.find("spindleSpeed").attrib["Value"] == "500"
        assert op1.find("ToolDef").find("name").attrib["Value"] == "A70 | 50% (35W/70W) | 20000Hz | F:18.86mm | 0.12x0.18mm"
        op_name = op1.find("name").attrib["Value"]
        assert "50% (35W)" in op_name and "20000Hz" in op_name and "0.12x0.18mm" in op_name and "F:18.86mm" in op_name

        # Consecutive apply on _mmlaser.mage alternates cleanly to _mmlaser2.mage
        res2 = apply_laser_to_mage(str(comp1), a70, power_pct_override=75.0, freq_hz_override=12000)
        comp2 = Path(res2["project_path"])
        assert comp2.name == "test_laser_job_mmlaser2.mage" and comp2.exists()
        assert res2["effective_watts"] == 52.5 and res2["freq_hz"] == 12000

        # Verify post-close wait for 'Laser' WebTool window + UDP 19845 FORCELOAD retry
        sent_udp = []

        class _MockSock:
            def settimeout(self, t):
                pass

            def sendto(self, data, addr):
                sent_udp.append((data, addr))

            def close(self):
                pass

        title_seq = iter([
            ["test_laser_job - ttc6050 - MillMage Pro 0.9.00", "Laser"],
            ["test_laser_job - ttc6050 - MillMage Pro 0.9.00"],
            ["test_laser_job - ttc6050 - MillMage Pro 0.9.00"],
            ["test_laser_job_mmlaser - ttc6050 - MillMage Pro 0.9.00"],
        ])
        with patch("core.mm_project_bridge.socket.socket", return_value=_MockSock()), \
             patch("core.mm_project_bridge.get_mm_process_window_titles", side_effect=lambda app: next(title_seq, ["test_laser_job_mmlaser - MillMage Pro"])), \
             patch("core.mm_project_bridge.focus_mm_window", return_value=True), \
             patch("core.mm_project_bridge.time.sleep", return_value=None):
            post_res = dispatch_mm_post_close_forceload(str(comp1))
        assert post_res["webtool_closed"] is True
        assert post_res["verified"] is True
        assert post_res["attempts"] == 2
        assert len(sent_udp) == 2 and all(pkt == (f"FORCELOAD:{comp1}".encode("utf-8"), ("127.0.0.1", 19845)) for pkt in sent_udp)
    print("[PASS] Gate 4: .mage zero-Z Operation injection, _mmlaser/_mmlaser2 alternation, and post-close FORCELOAD verified.")


def gate_5_gcode_and_zero_z_focus_invariant():
    """Gate 5: FluidNC ($/laser/pwm_hz) & GRBL ($32=1/$33) G-code generation emits ZERO Z-focus moves."""
    from core.gcode_post import build_laser_header, post_process_gcode
    from core.laser_store import validate_laser_profile

    z_move_re = re.compile(r"\b(?:G0|G00|G1|G01|G92)\b[^\n;]*\bZ[-+]?\d", re.I)

    a70 = validate_laser_profile({
        "name": "A70",
        "controller": "fluidnc",
        "optical_watts": 70.0,
        "power_pct": 50.0,
        "freq_hz": 20000,
        "focal_length_mm": 18.86,
        "focal_reference": "from face of output port",
        "beam_x_mm": 0.12,
        "beam_y_mm": 0.18,
    })
    hdr_fluidnc = build_laser_header(a70)
    assert "$/laser/pwm_hz=20000" in hdr_fluidnc
    assert "POWER: 50% = 35.00W optical" in hdr_fluidnc
    assert "MANUAL FOCUS: 18.86 mm" in hdr_fluidnc
    assert not z_move_re.search(hdr_fluidnc), f"Forbidden Z move found in FluidNC header:\n{hdr_fluidnc}"

    lynyen = validate_laser_profile({
        "name": "Lynyen 5W",
        "controller": "grbl",
        "optical_watts": 5.0,
        "power_pct": 50.0,
        "freq_hz": 15000,
        "focal_length_mm": 30.0,
        "focal_reference": "from base of outer frame",
        "beam_x_mm": 0.08,
        "beam_y_mm": 0.08,
    })
    sample_nc = "G0 Z20.0\nG0 X10 Y10\nG1 Z-0.1 F6\nM3 S1000\nG1 X50 Y50 Z-0.1 F1500\nM5\n"
    out_grbl = post_process_gcode(sample_nc, lynyen)
    assert "$32=1" in out_grbl and "$33=15000" in out_grbl
    assert "POWER: 50% = 2.50W optical" in out_grbl
    assert "MANUAL FOCUS: 30 mm (from base of outer frame)" in out_grbl
    assert "M4 S500" in out_grbl
    assert "[MMLASER ZERO-Z STRIPPED] G0 Z20.0" in out_grbl
    assert "[MMLASER ZERO-Z STRIPPED] G1 Z-0.1 F6" in out_grbl
    assert "G1 X50 Y50 F1500" in out_grbl
    active_grbl_code = "\n".join(ln.split(";", 1)[0] for ln in out_grbl.splitlines())
    assert not z_move_re.search(active_grbl_code), f"Forbidden Z move found in active GRBL code:\n{active_grbl_code}"
    print("[PASS] Gate 5: FluidNC/GRBL G-code headers + power/Hz remapping + ZERO Z-focus move invariant verified.")


def gate_6_ui_js_syntax_and_http_routes():
    """Gate 6: All <script> blocks in tools/mmlaser/index.htm pass node --check + live HTTP API verification."""
    from core.laser_store import LaserStore
    from core.server import MMLaserHandler, MMLaserServer

    htm = PROJECT_ROOT / "tools" / "mmlaser" / "index.htm"
    assert htm.exists(), "Missing tools/mmlaser/index.htm"
    txt = htm.read_text(encoding="utf-8")
    assert 'id="fFeedRate" step="any"' in txt, "fFeedRate must use step='any' so 1800/2500 never fail HTML step validation"
    assert "window.location.protocol === 'file:' ? 'http://127.0.0.1:8085'" in txt
    assert "[NO LASERS CONFIGURED" in txt
    scripts = re.findall(r"<script(?:\s+[^>]*)?>(.*?)</script>", txt, re.S)
    assert scripts
    for idx, sc in enumerate(scripts):
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(sc)
            tp = tf.name
        try:
            res = subprocess.run(["node", "--check", tp], capture_output=True, text=True)
            assert res.returncode == 0, f"JS syntax error in script #{idx}:\n{res.stderr}"
        finally:
            os.unlink(tp)

    with tempfile.TemporaryDirectory(prefix="mmlaser_g6_") as tmp:
        tmp_p = Path(tmp)
        srv = MMLaserServer(
            ("127.0.0.1", 0),
            MMLaserHandler,
            store=LaserStore(tmp_p / "lasers.json"),
            tool_dirs=[tmp_p / "ToolLibraries"],
        )
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                assert r.status == 200 and json.loads(r.read())["service"] == "MMLASER"
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/?caller=mm", timeout=5) as r:
                assert r.status == 200 and b"MillMage Laser Extension" in r.read()
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/lasers", timeout=5) as r:
                assert json.loads(r.read())["lasers"] == []

            # Reject out-of-range frequency 3000 Hz -> HTTP 400
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/lasers",
                data=json.dumps({
                    "name": "BadFreq",
                    "controller": "fluidnc",
                    "optical_watts": 70,
                    "power_pct": 50,
                    "freq_hz": 3000,
                    "focal_length_mm": 18,
                    "beam_x_mm": 0.1,
                    "beam_y_mm": 0.1,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            bad_code = None
            try:
                urllib.request.urlopen(bad_req, timeout=5)
            except urllib.error.HTTPError as he:
                bad_code = he.code
            assert bad_code == 400, f"Expected HTTP 400 for 3000Hz, got {bad_code}"

            # Valid POST + G-code preview + DELETE
            good_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/lasers",
                data=json.dumps({
                    "name": "A70",
                    "controller": "fluidnc",
                    "optical_watts": 70,
                    "power_pct": 50,
                    "freq_hz": 20000,
                    "focal_length_mm": 18.86,
                    "focal_reference": "from face of output port",
                    "beam_x_mm": 0.12,
                    "beam_y_mm": 0.18,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(good_req, timeout=5) as r:
                saved = json.loads(r.read())
                assert saved["status"] == "ok" and saved["laser"]["effective_watts"] == 35.0
                lid = saved["laser"]["id"]

            gc_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/gcode/preview",
                data=json.dumps({"laser_id": lid, "power_pct": 50, "freq_hz": 22000}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(gc_req, timeout=5) as r:
                gc_res = json.loads(r.read())
                assert "$/laser/pwm_hz=22000" in gc_res["gcode"]

            del_req = urllib.request.Request(f"http://127.0.0.1:{port}/api/lasers?id={lid}", method="DELETE")
            with urllib.request.urlopen(del_req, timeout=5) as r:
                assert json.loads(r.read())["deleted"] == lid
        finally:
            srv.shutdown()
            srv.server_close()
    print("[PASS] Gate 6: WebTool HTM node --check (0 errors) + live HTTP routes & validation verified.")


def gate_7_webtools_merge_and_installer():
    """Gate 7: Read-only webtools.json unlock/merge/relock preserving CLE/Vellum/JStart/FluidNC + MMLASER_Setup.exe present."""
    import stat
    from installer.post_install import install_millmage_webtool

    with tempfile.TemporaryDirectory(prefix="mmlaser_g7_") as tmp:
        tmp_p = Path(tmp)
        mm_dir = tmp_p / "Local" / "MillMage_PreRelease"
        mm_dir.mkdir(parents=True)
        existing_wt = {
            "CLE": {"URL": "http://127.0.0.1:8080/?caller=mm"},
            "Vellum": {"URL": "http://127.0.0.1:8080/vellum?caller=mm"},
            "JStart": {"URL": "http://127.0.0.1:8080/jumpstart?caller=mm"},
            "FluidNC": {"URL": "http://127.0.0.1:8080/fluidnc?caller=mm"},
            "ThirdPartyTool": {"URL": "https://example.org/tool"},
        }
        wt_path = mm_dir / "webtools.json"
        dbg_path = mm_dir / "debug_webtools.json"
        wt_path.write_text(json.dumps(existing_wt, indent=4), encoding="utf-8")
        # Simulate CLE installer read-only lock before MMLASER merges 'Laser'
        os.chmod(wt_path, stat.S_IREAD)
        try:
            written = install_millmage_webtool(local_appdata=tmp_p / "Local", roaming_appdata=tmp_p / "Roaming")
            assert len(written) == 2

            merged = json.loads(wt_path.read_text(encoding="utf-8"))
            for k, v in existing_wt.items():
                assert merged.get(k) == v, f"Existing WebTool '{k}' was altered!"
            assert merged["Laser"]["URL"] == "http://127.0.0.1:8085/?caller=mm"
            assert "127.0.0.1:8085" in merged["Laser"]["AllowedDomains"]
            assert not bool(wt_path.stat().st_mode & stat.S_IWRITE), "webtools.json must be re-locked read-only!"
        finally:
            for p in (wt_path, dbg_path):
                if p.exists():
                    os.chmod(p, stat.S_IWRITE | stat.S_IREAD)

    exe = PROJECT_ROOT / "dist" / "MMLASER_Setup.exe"
    assert exe.exists() and exe.stat().st_size > 1_000_000, f"Missing/invalid installer executable: {exe}"
    print(f"[PASS] Gate 7: Read-only WebTools merge + MMLASER_Setup.exe ({exe.stat().st_size:,} B) verified.")


def run_all():
    gate_1_mil_spec_ast_audit()
    gate_2_schema_bounds_and_optical_watts()
    gate_3_non_destructive_tool_library_merge()
    gate_4_mage_operations_and_post_close_forceload()
    gate_5_gcode_and_zero_z_focus_invariant()
    gate_6_ui_js_syntax_and_http_routes()
    gate_7_webtools_merge_and_installer()
    print("\n========================================================")
    print("   >>> ALL 7/7 MMLASER RELEASE GATES PASSED! <<<")
    print("========================================================")


if __name__ == "__main__":
    run_all()
