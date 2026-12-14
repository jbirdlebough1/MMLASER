# MMLASER — MillMage Laser Extension (`WebTools -> Laser`)

**Release:** `mmlaser.00.01.0006` | **Platform:** Windows 11 x64 | **CAM Host:** MillMage (`WebTools -> Laser`) | **Controllers:** FluidNC & GRBL

MMLASER is a standalone, free & open-source MillMage WebTool extension (`http://127.0.0.1:8085/?caller=mm`) that adds dedicated **Laser Head Library** management, **`"Laser"`** Tool Library folder synchronization, **0–100% power with live Optical Output Watts**, restricted **`5,000–25,000 Hz`** PWM frequency, **`Beam X × Y mm`**, and **manual-focus reference notes** (zero Z-axis focus movement) for **FluidNC** and **GRBL** laser heads.

---

## 1-Click Windows 11 Installer

* **Download:** [MMLASER_Setup.exe (15,374,598 B)](https://github.com/jbirdlebough1/MMLASER/raw/main/dist/MMLASER_Setup.exe)
* **SHA-256:** `957C420CB5D4CA3C1717902EA79B6255D41B83174D588586E8E13E7C613C0601`
* **Install Steps:**
  1. Close MillMage if running.
  2. Download and double-click `MMLASER_Setup.exe` (bundles Python 3.11 stdlib runtime; installs to `C:\Program Files\MMLASER`).
  3. Installer non-destructively unlocks, merges ONLY `"Laser"` into MillMage's `webtools.json` / `debug_webtools.json`, re-locks read-only, initializes the empty `"Laser"` folder in `MillMageDefault.tools` + `MMLASER.tools`, and launches the background daemon non-elevated on `127.0.0.1:8085`.
  4. Open MillMage -> **`Web Tools -> Laser`**.

---

## Core Capabilities & Strict Parameter Contracts

| Parameter | Constraint / Validation | Behavior in MillMage & G-Code Output |
| :--- | :--- | :--- |
| **Laser Library Default** | Zero-Data Reality | Ships completely empty (`[NO LASERS CONFIGURED]`) until you create each laser head. |
| **Controller Type** | Per-laser selector: **`FluidNC`** or **`GRBL`** | Selects `$/laser/pwm_hz=<hz>` (`FluidNC`) or `$32=1` + `$33=<hz>` (`GRBL`). |
| **Power (`0–100%`) + Optical Watts** | `0.0–100.0%` + rated `optical_watts > 0` | Live readout displays **Optical Output (W)** & `S`-value (`S_max` default `1000`, `M4`/`M3`). Example: `70W @ 50% = 35.0W (S500)`; `5W @ 50% = 2.5W (S500)`. |
| **PWM Frequency** | Clamped **`5,000 – 25,000 Hz`** | Enforced in UI, API (`HTTP 400` out-of-bounds), and G-code header/post-processor. |
| **Beam Size (`X × Y mm`)** | `beam_x_mm > 0`, `beam_y_mm > 0` | Maps `Diameter = max(X, Y)` (kerf), `StepOver = min(X, Y)` (fill interval), and computes Optimal DPI (`25.4 / min(X, Y)`). |
| **Focal Length & Datum** | Numeric `mm >= 0` + datum text note | Reference metadata only (e.g., `30 mm from surface to outer frame lowest point`, `18.86 mm from face of output port`). **Zero Z-axis focus movement ever generated.** |

---

## End-to-End MillMage Workflow

1. **Tab 1 — `1. Laser Library`:** Create each laser head (`Name`, `Controller: FluidNC/GRBL`, `Rated Optical Output (W)`, `Power 0–100%`, `M4/M3`, `S_max`, `5,000–25,000 Hz`, `Beam X/Y mm`, `Focal Length + Reference Note`, `Feed Rate mm/min`). Saving automatically updates MillMage's `"Laser"` folder inside `MillMageDefault.tools` and `MMLASER.tools`, displaying full laser specs directly in MillMage's Tool Selector (`<Name> | <pct>% (<eff>W/<rated>W) | <hz>Hz | F:<focal>mm | <X>x<Y>mm`).
2. **Tab 2 — `2. Apply to MillMage Ops`:** Inspects the active saved MillMage `.mage` workspace, applies the chosen laser (with optional per-op `%` and `Hz` overrides) into an alternating companion project (`_mmlaser.mage` <-> `_mmlaser2.mage`, converting speeds to MillMage's `mm/s`, disabling `Trochoidal`/`Spiral`/`Tabs`, setting clean 1-pass `0.1mm` `PassDepth`), closes the WebTool dock, and reloads MillMage via post-close UDP `19845` `FORCELOAD:`.
3. **Tab 3 — `3. FluidNC / GRBL G-Code`:** Generates controller-specific headers or post-processes MillMage `.nc` G-code with `5,000–25,000 Hz`, `M4`/`M3` `S`-scaling, optical wattage comments, manual focus notes, and automatic CNC Z-plunge stripping (`strip_z_moves=True`).

---

## System Architecture & Co-Existence

| Component | Path / Port | Purpose |
| :--- | :--- | :--- |
| **HTTP Daemon** | `127.0.0.1:8085` ([core/server.py](core/server.py)) | Isolated from CLE (`:8080`), BFM (`:8999`), and CLEBUGGER (`:10000`). |
| **Laser Store** | [core/laser_store.py](core/laser_store.py) | Thread-safe JSON CRUD (`config/lasers.json`, preserved across upgrades). |
| **Tool Library Sync** | [core/mm_tools_sync.py](core/mm_tools_sync.py) | Non-destructive `"Laser"` category merge into `MillMageDefault.tools` + `MMLASER.tools`. |
| **Project Bridge** | [core/mm_project_bridge.py](core/mm_project_bridge.py) | Win32 MillMage window detection, `.mage` Profile `Operation` writer, & post-close UDP `19845` `FORCELOAD:` retry. |
| **G-Code Post-Processor** | [core/gcode_post.py](core/gcode_post.py) | FluidNC/GRBL laser headers, spindle remap, & zero-Z plunge stripping. |
| **WebTool Frontend** | [tools/mmlaser/index.htm](tools/mmlaser/index.htm) | Standalone HTML/CSS/JS UI with `file:///` dynamic API parity. |
| **Installer & Configurator** | [installer/mmlaser_setup.iss](installer/mmlaser_setup.iss), [installer/post_install.py](installer/post_install.py) | Unlocks/merges/re-locks read-only MillMage `webtools.json` and launches daemon via `runasoriginaluser`. |

---

## Automated MIL-SPEC Verification (`7/7` Release Gates)

Run from source using the bundled Python 3.11 runtime:

```powershell
& 'C:\Program Files\CLE\python_runtime\python.exe' 'D:\MMLASER\tests\test_mmlaser_gate.py'
```

| Gate | Coverage |
| :--- | :--- |
| **Gate 1** | Full Python AST compile + MIL-SPEC zero-silent-`except` audit across `core/*.py` & `installer/*.py`. |
| **Gate 2** | Empty initial store, `70W @ 50% = 35.0W` & `5W @ 50% = 2.5W` optical watts, `5,000–25,000 Hz` rejection/acceptance, & FluidNC/GRBL bounds. |
| **Gate 3** | Non-destructive `"Laser"` folder merge into `MillMageDefault.tools` (preserves `"Baltic Birch"` & `"CLE Tool Library"`) + `mm/s` FeedRate/PlungeRate. |
| **Gate 4** | `.mage` Profile XML fields (`useTrochoidal=0`, `cutEntryType=0`, `whichSide=0`, `doTabs=0`, `PassDepth=0.1`), `_mmlaser`/`_mmlaser2` alternation, & post-close UDP `19845` `FORCELOAD:` retry. |
| **Gate 5** | FluidNC (`$/laser/pwm_hz`) & GRBL (`$32=1`/`$33`) G-code output + strict **ZERO** active `G0/G1/G92 Z` focus-move invariant. |
| **Gate 6** | Portable HTM `node --check` (`0` JS syntax errors), `step="any"` regression guard, & live HTTP API route validation. |
| **Gate 7** | Read-only `webtools.json` unlock -> non-destructive `"Laser"` merge -> re-lock + `dist/MMLASER_Setup.exe` validation. |

---

## Release History

| Build Tag | Summary |
| :--- | :--- |
| `mmlaser.00.01.0001` | Initial standalone `D:\MMLASER` (`127.0.0.1:8085`), FluidNC/GRBL selector, optical Watts, `5,000–25,000 Hz`, `X×Y` beam, manual focus notes, & `MMLASER_Setup.exe`. |
| `mmlaser.00.01.0002` | Fix read-only MillMage `webtools.json` unlock/merge/re-lock and multi-profile AppData discovery. |
| `mmlaser.00.01.0003` | Fix HTML feed-rate `step="any"`, `mm/s` `.mage` Operation speed conversion, disable Trochoidal/Spiral/Tabs, and strip CNC Z-plunge moves in `gcode_post.py`. |
| `mmlaser.00.01.0004` | Display full power (`%` + optical `W`), `Hz`, focal datum, & `X×Y mm` beam directly in MillMage Tool Selector & `<ToolDef>` names. |
| `mmlaser.00.01.0005` | Set single-pass `0.1mm` `PassDepth` & matching `PlungeRate` (`mm/s`), plus explicit `whichSide=0`/`cutEntryType=0` (`Along Line` + `Direct`) to clear MillMage `0.00mm` PassDepth warning. |
| `mmlaser.00.01.0006` | Add comprehensive `README.md`, track `dist/MMLASER_Setup.exe`, archive session `.jsonl` logs, and sync Git remotes. |
