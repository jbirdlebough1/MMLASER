# MMLASER — MillMage Laser Extension (`WebTools -> Laser`)

Standalone MillMage WebTool extension (`127.0.0.1:8085/?caller=mm`) adding per-laser configuration and MillMage `"Laser"` Tool Library + Operations synchronization for generic **FluidNC** and **GRBL** laser controllers.

## Key Features
- **Zero-Data Default:** Ships completely empty (`[NO LASERS CONFIGURED]`) until you create each laser head.
- **Per-Laser Controller Selection:** Independent **`FluidNC`** or **`GRBL`** selector on each laser head.
- **0–100% Power + Optical Output Watts:** Enter your laser's rated optical wattage (e.g., `70 W`, `5 W`) to see real-time optical output in Watts alongside `S`-value scaling (`50%` -> `35.0 W` / `2.5 W`).
- **Restricted PWM Frequency:** Strictly validated **`5,000 – 25,000 Hz`** emitted as `$/laser/pwm_hz=<hz>` (FluidNC) or `$32=1` / `$33=<hz>` (GRBL).
- **Beam Size (`X × Y mm`):** Stores both X and Y beam dimensions in `mm`, mapping `max(X, Y)` kerf to `ToolDef.Diameter`, `min(X, Y)` to `StepOver`, and derived optimal DPI.
- **Manual Focus Reference Note Only:** Records `focal_length_mm` + datum description (e.g. `30 mm from base of outer frame`) for operator clarity and Operation labels — **never emits Z-axis focus movement commands**.
- **MillMage `"Laser"` Folder & Operations Reload:** Non-destructively merges a `"Laser"` folder into `MillMageDefault.tools` + `MMLASER.tools`, applies profiles cleanly to companion `_mmlaser.mage` operations, and reloads via post-close UDP `19845` `FORCELOAD:`.
