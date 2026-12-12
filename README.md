# SmartClean

A lightweight, standalone Windows 10/11 storage cleaner with a modern dark UI. Designed so anyone can scan and clean junk files without installing Python or extra dependencies.

## Features

- **Single-Screen Dashboard (v2.2):** A big storage ring shows the combined usage of the drives you pick, with drive selectors on the left and filterable scan results on the right. No sidebar, no page switching.
- **Manual Drive Selection:** Choose which drives to scan (`C:`, `D:`, `E:`, or all fixed drives) from the Home screen before scanning.
- **Clear Risk Labels:**
  - **SAFE:** Temp files, Shader Caches (DirectX / NVIDIA / AMD), CrashDumps, leftover app updaters, and Recycle Bin.
  - **CHECK FIRST:** Large files (`>= 50 MB`) in `Downloads` and large files (`>= 200 MB`) on other drives.
  - **HIGH RISK:** Large `AppData` folders (`>= 500 MB`) and local AI model data, highlighted with explicit warnings so you never accidentally delete logins or save data.
- **Recycle Bin Protection:** Enabled by default so deleted items can be restored if needed.
- **Zero Dependencies:** Packaged as a single portable `SmartClean.exe` for Windows 10/11 (64-bit).

## Download

Download the latest `SmartClean.exe` from the [Releases](../../releases/latest) page and double-click to run.

> **Note:** Since the executable is not code-signed, Windows Defender SmartScreen may show *"Windows protected your PC"* on first launch. Click **More info** → **Run anyway**.

## Build from Source

```bash
pip install pillow pyinstaller
python generate_assets.py
python -m PyInstaller --clean --noconfirm --onefile --windowed --icon assets/app.ico --add-data "assets;assets" --name SmartClean smart_clean.py
```
