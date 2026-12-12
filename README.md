# SmartClean

A lightweight, standalone Windows 10/11 storage cleaner with a modern dark UI. No Python or extra installation required.

---

## Download & Run (For Users)

1. **Direct Download:** 👉 [**Download SmartClean.exe (v2.2.1)**](https://github.com/biwhere/SmartClean/releases/latest/download/SmartClean.exe)
   *(Or open [Releases](https://github.com/biwhere/SmartClean/releases/latest), expand **Assets**, and click **`SmartClean.exe`** — ignore `Source code (zip)` / `tar.gz`.)*
2. Double-click **`SmartClean.exe`** to run (Windows 10 / 11 64-bit).
3. If Windows Defender SmartScreen shows *"Windows protected your PC"*, click **More info** → **Run anyway**.
4. Select the drives you want to inspect (`C:`, `D:`, etc.) and click **Scan Selected Drives**.
5. Review the results, keep anything you still need unchecked, and click **Clean Selected**.

---

## Features

- **Single-Screen Dashboard:** Live storage ring showing usage for the drives you select, drive toggle chips on the left, and filterable scan results on the right.
- **Manual Drive Selection:** Choose `C:` only, `D:` only, or multiple drives before scanning — nothing starts automatically.
- **Clear Risk Labels:**
  - **SAFE:** Temp files, Shader Caches (DirectX / NVIDIA / AMD), CrashDumps, leftover app updaters, and Recycle Bin.
  - **CHECK FIRST:** Large files (`>= 50 MB`) in `Downloads` and large files (`>= 200 MB`) on other drives.
  - **HIGH RISK:** Large `AppData` folders (`>= 500 MB`) and local AI model data, highlighted with explicit warnings so you never accidentally delete logins or save data.
- **Recycle Bin Protection:** Enabled by default so deleted items remain recoverable.

## Build from Source (Developers)

```bash
pip install pillow pyinstaller
python generate_assets.py
python -m PyInstaller --clean --noconfirm --onefile --windowed --icon assets/app.ico --add-data "assets;assets" --name SmartClean smart_clean.py
```
