import ctypes
from ctypes import wintypes
import datetime
import os
from pathlib import Path
import shutil
import string
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from PIL import Image, ImageDraw, ImageTk

# Enable crisp High-DPI rendering on Windows 10/11
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def resource_path(rel_path: str) -> Path:
    """Resolve resource path both in dev and PyInstaller onefile bundle."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel_path
    return Path(__file__).parent / rel_path


def enable_dark_titlebar(window: tk.Tk):
    """Enable Windows 11/10 dark immersive title bar via DWM API."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Windows Native Helpers (Recycle Bin & Disk Info)
# ---------------------------------------------------------------------------

FO_DELETE = 3
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMATION = 0x0010
FOF_SILENT = 0x0004
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.UINT),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", wintypes.LPVOID),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


def get_recycle_bin_size() -> tuple[int, int]:
    """Return total (bytes, item_count) in Windows Recycle Bin."""
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        res = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if res == 0:
            return max(0, info.i64Size), max(0, info.i64NumItems)
    except Exception:
        pass
    return 0, 0


def empty_recycle_bin() -> tuple[bool, str]:
    """Empty Windows Recycle Bin."""
    try:
        res = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)
        if res == 0:
            return True, "Recycle Bin emptied"
        return False, f"Failed to empty Recycle Bin (code {res})"
    except Exception as exc:
        return False, str(exc)


def move_to_recycle_bin(path_str: str) -> tuple[bool, str]:
    """Move a file or folder to the Windows Recycle Bin using Shell API."""
    try:
        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = path_str + "\0\0"
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res == 0 and not op.fAnyOperationsAborted:
            return True, "Moved to Recycle Bin"
        return False, f"Failed (code {res}) or file is in use"
    except Exception as exc:
        return False, str(exc)


def _recycle_batch(paths: list[str]) -> bool:
    """Send a batch of file paths to the Recycle Bin in a single Shell call."""
    if not paths:
        return True
    try:
        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = "\0".join(paths) + "\0\0"
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return res == 0 and not op.fAnyOperationsAborted
    except Exception:
        return False


def delete_permanently(path_str: str) -> tuple[bool, str]:
    """Permanently delete a file or directory contents."""
    p = Path(path_str)
    try:
        if p.is_file() or p.is_symlink():
            p.unlink()
            return True, "Permanently deleted"
        if p.is_dir():
            errors = 0
            for root, dirs, files in os.walk(p, topdown=False):
                for name in files:
                    try:
                        (Path(root) / name).unlink()
                    except Exception:
                        errors += 1
                for name in dirs:
                    try:
                        (Path(root) / name).rmdir()
                    except Exception:
                        errors += 1
            try:
                p.rmdir()
            except Exception:
                pass
            if errors == 0:
                return True, "Permanently deleted"
            return True, f"Cleaned ({errors} locked files skipped)"
        return False, "Not found"
    except Exception as exc:
        return False, str(exc)


def _is_file_unlocked(fp: Path) -> bool:
    """Check if a file can be opened exclusively for deletion (not locked)."""
    try:
        with open(fp, "r+b"):
            return True
    except PermissionError:
        return False
    except OSError:
        return False


def clear_folder_contents(folder_path: str, to_recycle: bool) -> tuple[bool, str]:
    """Delete contents inside a folder without deleting the root folder itself."""
    p = Path(folder_path)
    if not p.exists():
        return False, "Folder does not exist"
    deleted_any = False
    skipped = 0

    for child in list(p.iterdir()):
        if not to_recycle:
            ok, _ = delete_permanently(str(child))
            if ok:
                deleted_any = True
            else:
                skipped += 1
            continue

        # Fast path: try recycling the top-level child directly
        ok, _ = move_to_recycle_bin(str(child))
        if ok:
            deleted_any = True
            continue

        # Fallback for folders with locked files or deep/long paths:
        # batch-recycle unlocked files, and unlink deep cache files if Shell rejects long paths
        if child.is_dir():
            batch: list[str] = []
            for root, dirs, files in os.walk(child, topdown=False):
                for fname in files:
                    fp = Path(root) / fname
                    fp_str = str(fp)
                    if len(fp_str) < 250 and _is_file_unlocked(fp):
                        batch.append(fp_str)
                        if len(batch) >= 150:
                            if _recycle_batch(batch):
                                deleted_any = True
                            else:
                                for one in batch:
                                    ok1, _ = move_to_recycle_bin(one)
                                    if ok1:
                                        deleted_any = True
                                    else:
                                        try:
                                            Path(one).unlink()
                                            deleted_any = True
                                        except Exception:
                                            skipped += 1
                            batch.clear()
                    else:
                        try:
                            fp.unlink()
                            deleted_any = True
                        except Exception:
                            skipped += 1
                if batch:
                    if _recycle_batch(batch):
                        deleted_any = True
                    else:
                        for one in batch:
                            ok1, _ = move_to_recycle_bin(one)
                            if ok1:
                                deleted_any = True
                            else:
                                try:
                                    Path(one).unlink()
                                    deleted_any = True
                                except Exception:
                                    skipped += 1
                    batch.clear()
                for dname in dirs:
                    try:
                        (Path(root) / dname).rmdir()
                    except Exception:
                        pass
            try:
                child.rmdir()
            except Exception:
                pass
        else:
            skipped += 1

    if deleted_any and skipped == 0:
        return True, "Fully cleaned"
    if deleted_any:
        return True, f"Cleaned ({skipped} in-use items skipped)"
    if skipped > 0:
        return False, f"{skipped} items locked by another app"
    return True, "Already empty"


def get_drives_info() -> list[dict]:
    """Return disk usage info for all fixed Windows drives."""
    drives = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    for idx, letter in enumerate(string.ascii_uppercase):
        if bitmask & (1 << idx):
            root = f"{letter}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
                try:
                    usage = shutil.disk_usage(root)
                    drives.append(
                        {
                            "letter": f"{letter}:",
                            "root": root,
                            "total": usage.total / (1024**3),
                            "used": usage.used / (1024**3),
                            "free": usage.free / (1024**3),
                            "pct": (usage.used / usage.total * 100) if usage.total else 0,
                        }
                    )
                except Exception:
                    pass
    return drives


def dir_size_bytes(path: Path | str, max_depth: int = 8) -> int:
    """Fast recursive directory size calculation using string paths and os.scandir."""
    total = 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False) and max_depth > 0:
                        total += dir_size_bytes(entry.path, max_depth - 1)
                except OSError:
                    pass
    except OSError:
        pass
    return total


def format_size(num_bytes: int) -> str:
    if num_bytes >= 1024**3:
        return f"{num_bytes / (1024**3):.2f} GB"
    if num_bytes >= 1024**2:
        return f"{num_bytes / (1024**2):.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes} B"


# ---------------------------------------------------------------------------
# Scanner Logic (Selectable Drives + Risk Levels)
# ---------------------------------------------------------------------------

SKIP_DRIVE_DIRS = {
    "$recycle.bin",
    "system volume information",
    "windows",
    "recovery",
    "windowsapps",
    "programdata",
    "program files",
    "program files (x86)",
    "msocache",
}

SKIP_WALK_DIRS = SKIP_DRIVE_DIRS | {
    "node_modules",
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    ".nuxt",
}


def scan_other_drive(drive_letter: str, drive_root: str, report) -> list[dict]:
    """Single-pass scan for large files (>=200 MB) and large root folders (>=1 GB)."""
    results = []
    if not os.path.exists(drive_root):
        return results

    report(f"Scanning drive {drive_letter} (large folders & files)...")
    large_files = []

    def walk_and_sum(current: str, depth: int) -> int:
        subtotal = 0
        try:
            with os.scandir(current) as it:
                for entry in it:
                    name_low = entry.name.lower()
                    try:
                        if entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            sz = st.st_size
                            subtotal += sz
                            if sz >= 200 * 1024**2:
                                mtime = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y")
                                ext = os.path.splitext(name_low)[1]
                                tag = "Installer/ISO" if ext in {".exe", ".msi", ".iso"} else "Large file"
                                large_files.append((entry.path, entry.name, sz, mtime, tag))
                        elif entry.is_dir(follow_symlinks=False) and depth > 0:
                            if name_low in SKIP_WALK_DIRS or name_low.startswith("$"):
                                continue
                            subtotal += walk_and_sum(entry.path, depth - 1)
                    except OSError:
                        pass
        except OSError:
            pass
        return subtotal

    try:
        with os.scandir(drive_root) as it:
            for entry in it:
                name_low = entry.name.lower()
                try:
                    if entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        if st.st_size >= 200 * 1024**2:
                            mtime = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y")
                            ext = os.path.splitext(name_low)[1]
                            tag = "Installer/ISO" if ext in {".exe", ".msi", ".iso"} else "Large file"
                            large_files.append((entry.path, entry.name, st.st_size, mtime, tag))
                    elif entry.is_dir(follow_symlinks=False):
                        if name_low in SKIP_DRIVE_DIRS or name_low.startswith("$"):
                            continue
                        sz = walk_and_sum(entry.path, depth=4)
                        if sz >= 1024**3:
                            results.append(
                                {
                                    "group": "Other Drives",
                                    "risk": "danger",
                                    "name": f"[{drive_letter}] Folder: {entry.name}",
                                    "path": entry.path,
                                    "size": sz,
                                    "desc": f"DO NOT DELETE BLINDLY: large folder on {drive_letter} — inspect contents first!",
                                    "checked": False,
                                    "keep_folder": False,
                                    "is_recycle_bin": False,
                                }
                            )
                except OSError:
                    pass
    except OSError:
        pass
    large_files.sort(key=lambda x: x[2], reverse=True)
    for fpath, fname, sz, mtime, tag in large_files[:25]:
        results.append(
            {
                "group": "Other Drives",
                "risk": "caution",
                "name": f"[{drive_letter}] {fname}",
                "path": fpath,
                "size": sz,
                "desc": f"Check file on {drive_letter} ({tag} • {mtime}) — make sure it is no longer needed",
                "checked": False,
                "keep_folder": False,
                "is_recycle_bin": False,
            }
        )

    return results


def scan_system(progress_cb=None, selected_drives: set[str] | None = None) -> list[dict]:
    """Scan selected drives (e.g. {'C:', 'D:'}). If None, scans all fixed drives."""
    items = []
    home = Path(os.environ.get("USERPROFILE", Path.home()))
    local_app = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    roaming_app = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    downloads = home / "Downloads"
    sys_drive = os.environ.get("SystemDrive", "C:").upper()

    all_drives = get_drives_info()
    if selected_drives is None:
        target_drives = {d["letter"].upper() for d in all_drives}
    else:
        target_drives = {d.upper() for d in selected_drives}

    def report(msg: str):
        if progress_cb:
            progress_cb(msg)

    if sys_drive in target_drives:
        report("Checking Recycle Bin...")
        rb_bytes, rb_count = get_recycle_bin_size()
        if rb_bytes >= 10 * 1024**2:
            items.append(
                {
                    "group": "Safe",
                    "risk": "safe",
                    "name": f"Recycle Bin ({rb_count} items)",
                    "path": "Recycle Bin",
                    "size": rb_bytes,
                    "desc": "Safe: files already moved to the Recycle Bin",
                    "checked": True,
                    "keep_folder": False,
                    "is_recycle_bin": True,
                }
            )

        safe_targets = [
            ("Windows User Temp", local_app / "Temp", "Safe: temporary app & installer files", True, True),
            ("Windows System Temp", Path(os.environ.get("WINDIR", "C:\\Windows")) / "Temp", "Safe: Windows system temporary files", True, True),
            ("Windows Crash Dumps", local_app / "CrashDumps", "Safe: app crash dump logs", True, True),
            ("DirectX Shader Cache", local_app / "D3DSCache", "Safe: DirectX shader cache (rebuilt automatically)", True, True),
            ("NVIDIA DXCache", local_app / "NVIDIA" / "DXCache", "Safe: NVIDIA shader cache (safe to delete)", True, True),
            ("NVIDIA GLCache", local_app / "NVIDIA" / "GLCache", "Safe: NVIDIA OpenGL cache", True, True),
            ("AMD Shader Cache", local_app / "AMD" / "DxCache", "Safe: AMD shader cache", True, True),
        ]

        for name, path, desc, checked, keep_folder in safe_targets:
            report(f"Scanning {name}...")
            if path.exists():
                sz = dir_size_bytes(path)
                if sz >= 5 * 1024**2:
                    items.append(
                        {
                            "group": "Safe",
                            "risk": "safe",
                            "name": name,
                            "path": str(path),
                            "size": sz,
                            "desc": desc,
                            "checked": checked,
                            "keep_folder": keep_folder,
                            "is_recycle_bin": False,
                        }
                    )

        report("Scanning leftover updaters...")
        if local_app.exists():
            try:
                for entry in os.scandir(local_app):
                    if entry.is_dir() and entry.name.lower().endswith("-updater"):
                        sz = dir_size_bytes(Path(entry.path))
                        if sz >= 20 * 1024**2:
                            items.append(
                                {
                                    "group": "Safe",
                                    "risk": "safe",
                                    "name": f"Updater: {entry.name}",
                                    "path": entry.path,
                                    "size": sz,
                                    "desc": "Safe: leftover app update installers",
                                    "checked": True,
                                    "keep_folder": True,
                                    "is_recycle_bin": False,
                                }
                            )
            except OSError:
                pass

        dev_targets = [
            ("pip Cache", local_app / "pip" / "cache", "Safe: Python pip package cache", "safe", True, True),
            ("uv Cache", local_app / "uv" / "cache", "Safe: Python uv package cache", "safe", True, True),
            ("npm Cache (Local)", local_app / "npm-cache", "Safe: Node.js npm package cache", "safe", True, True),
            ("npm Cache (Roaming)", roaming_app / "npm-cache", "Safe: Node.js npm package cache", "safe", True, True),
            ("Playwright Browsers", local_app / "ms-playwright", "Check first: Playwright browser binaries (can be re-downloaded)", "caution", False, False),
            ("Ollama Local Data", local_app / "Ollama", "CAUTION: contains downloaded local Ollama AI models", "danger", False, False),
            ("Antigravity Scratch", home / ".gemini" / "antigravity" / "scratch", "Check first: local Antigravity scratch/project files", "caution", False, True),
        ]

        for name, path, desc, risk, checked, keep_folder in dev_targets:
            report(f"Scanning {name}...")
            if path.exists():
                sz = dir_size_bytes(path)
                if sz >= 20 * 1024**2:
                    items.append(
                        {
                            "group": "Dev Cache",
                            "risk": risk,
                            "name": name,
                            "path": str(path),
                            "size": sz,
                            "desc": desc,
                            "checked": checked,
                            "keep_folder": keep_folder,
                            "is_recycle_bin": False,
                        }
                    )

        report("Scanning large files in Downloads...")
        if downloads.exists():
            large_files = []
            for root, _, files in os.walk(downloads):
                for fname in files:
                    fp = Path(root) / fname
                    try:
                        st = fp.stat()
                        if st.st_size >= 50 * 1024**2:
                            mtime = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y")
                            ext = fp.suffix.lower()
                            tag = "Installer/ISO" if ext in {".exe", ".msi", ".iso"} else "Personal file"
                            large_files.append((fp, st.st_size, mtime, tag))
                    except OSError:
                        pass
            large_files.sort(key=lambda x: x[1], reverse=True)
            for fp, sz, mtime, tag in large_files[:40]:
                items.append(
                    {
                        "group": "Downloads",
                        "risk": "caution",
                        "name": fp.name,
                        "path": str(fp),
                        "size": sz,
                        "desc": f"Check file ({tag} • {mtime}) — make sure you no longer need it",
                        "checked": False,
                        "keep_folder": False,
                        "is_recycle_bin": False,
                    }
                )

        covered = {item["path"].lower() for item in items}
        report("Scanning large AppData folders...")
        for base_label, base_dir in [("Local", local_app), ("Roaming", roaming_app)]:
            if not base_dir.exists():
                continue
            try:
                for entry in os.scandir(base_dir):
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if entry.name.lower() in {"temp", "microsoft", "packages", "programs"}:
                        continue
                    if entry.path.lower() in covered:
                        continue
                    sz = dir_size_bytes(Path(entry.path), max_depth=6)
                    if sz >= 500 * 1024**2:
                        items.append(
                            {
                                "group": "AppData",
                                "risk": "danger",
                                "name": f"{base_label}\\{entry.name}",
                                "path": entry.path,
                                "size": sz,
                                "desc": "HIGH RISK: may contain app logins, settings, or game save data!",
                                "checked": False,
                                "keep_folder": False,
                                "is_recycle_bin": False,
                            }
                        )
            except OSError:
                pass

    for drv in all_drives:
        ltr = drv["letter"].upper()
        if ltr != sys_drive and ltr in target_drives:
            items.extend(scan_other_drive(drv["letter"], drv["root"], report))

    risk_order = {"safe": 0, "caution": 1, "danger": 2}
    items.sort(key=lambda x: (risk_order.get(x["risk"], 9), -x["size"]))
    return items





# ---------------------------------------------------------------------------
# Polished Minimal Dashboard UI (Single-Screen, Aligned Grid, Rounded Controls)
# ---------------------------------------------------------------------------
import math

BG = "#0B0E14"
SURFACE = "#111622"
SURFACE_ALT = "#171E2E"
CARD = "#131926"
CARD_HOVER = "#1A2233"
BORDER = "#1F283A"
BORDER_LIGHT = "#2B364D"
TRACK = "#1B2232"
DANGER_BG = "#28121B"
DANGER_BORDER = "#881337"

ACCENT = "#0EA5E9"
ACCENT_HOVER = "#38BDF8"
ACCENT_DARK = "#0C3B54"
GREEN = "#10B981"
GREEN_BG = "#062C22"
AMBER = "#F59E0B"
AMBER_BG = "#362304"
RED = "#F43F5E"
RED_HOVER = "#FB7185"
RED_BG = "#3D0A18"
DISABLED_BG = "#1D2433"
DISABLED_FG = "#5A657A"
TEXT = "#F1F5F9"
MUTED = "#8793A6"

RISK_BADGE = {
    "safe": ("SAFE", GREEN, GREEN_BG),
    "caution": ("CHECK FIRST", AMBER, AMBER_BG),
    "danger": ("HIGH RISK", RED, RED_BG),
}

RING_SIZE = 168
FILTERS = ["All", "Safe", "Dev Cache", "Downloads", "AppData", "Other Drives"]


def make_rounded_rect_img(
    w: int,
    h: int,
    radius: int,
    fill: str,
    outline: str | None = None,
    outline_width: int = 1,
) -> ImageTk.PhotoImage:
    """Render an anti-aliased rounded rectangle using 4x supersampling."""
    s = 4
    img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = outline_width * s if outline else 0
    d.rounded_rectangle(
        [pad, pad, w * s - 1 - pad, h * s - 1 - pad],
        radius=radius * s,
        fill=fill,
        outline=outline,
        width=outline_width * s if outline else 0,
    )
    return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))


class RoundedButton(tk.Canvas):
    """Crisp anti-aliased rounded button widget."""

    def __init__(
        self,
        parent,
        text: str,
        width: int,
        height: int,
        radius: int = 8,
        bg_color: str = ACCENT,
        hover_color: str = ACCENT_HOVER,
        fg_color: str = "#FFFFFF",
        outline_color: str | None = None,
        parent_bg: str = SURFACE,
        font=("Segoe UI Semibold", 9),
        command=None,
    ):
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.w = width
        self.h = height
        self.radius = radius
        self.bg_color = bg_color
        self.hover_color = hover_color
        self.fg_color = fg_color
        self.outline_color = outline_color
        self.command = command
        self.enabled = True
        self.text = text

        self._img_normal = None
        self._img_hover = None
        self._img_disabled = None
        self._rebuild_images()

        self._bg_id = self.create_image(0, 0, anchor="nw", image=self._img_normal)
        self._txt_id = self.create_text(
            width // 2, height // 2, text=text, font=font, fill=fg_color
        )

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _rebuild_images(self):
        self._img_normal = make_rounded_rect_img(
            self.w, self.h, self.radius, self.bg_color, self.outline_color
        )
        self._img_hover = make_rounded_rect_img(
            self.w, self.h, self.radius, self.hover_color, self.outline_color
        )
        self._img_disabled = make_rounded_rect_img(
            self.w, self.h, self.radius, DISABLED_BG, BORDER
        )

    def _on_enter(self, _e):
        if self.enabled:
            self.itemconfig(self._bg_id, image=self._img_hover)

    def _on_leave(self, _e):
        if self.enabled:
            self.itemconfig(self._bg_id, image=self._img_normal)

    def _on_click(self, _e):
        if self.enabled and self.command:
            self.command()

    def configure_btn(
        self,
        enabled: bool | None = None,
        text: str | None = None,
        bg_color: str | None = None,
        hover_color: str | None = None,
        fg_color: str | None = None,
    ):
        if bg_color is not None:
            self.bg_color = bg_color
        if hover_color is not None:
            self.hover_color = hover_color
        if bg_color is not None or hover_color is not None:
            self._rebuild_images()
        if text is not None:
            self.text = text
            self.itemconfig(self._txt_id, text=text)
        if fg_color is not None:
            self.fg_color = fg_color
        if enabled is not None:
            self.enabled = enabled

        if self.enabled:
            self.config(cursor="hand2")
            self.itemconfig(self._bg_id, image=self._img_normal)
            self.itemconfig(self._txt_id, fill=self.fg_color)
        else:
            self.config(cursor="arrow")
            self.itemconfig(self._bg_id, image=self._img_disabled)
            self.itemconfig(self._txt_id, fill=DISABLED_FG)


class SmartCleanApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SmartClean")
        self.geometry("1020x670")
        self.minsize(940, 620)
        self.configure(bg=BG)

        self._load_assets()
        enable_dark_titlebar(self)
        try:
            self.iconbitmap(str(resource_path("assets/app.ico")))
        except Exception:
            pass

        self.items: list[dict] = []
        self.drives: list[dict] = []
        self.selected_drives: set[str] = set()
        self.drive_chips: dict[str, dict] = {}
        self.filter_chips: dict[str, dict] = {}
        self.active_filter = "All"
        self.recycle_enabled = True
        self.is_busy = False
        self.has_scanned = False
        self.card_widgets: list[dict] = []
        self.ring_photo = None

        self._configure_styles()
        self._build_layout()
        self.refresh_drives(init_select_all=True)
        self._render_cards()

    def _load_assets(self):
        def load_png(name: str):
            return ImageTk.PhotoImage(Image.open(resource_path(f"assets/{name}")))

        self.img_logo = load_png("logo.png")
        self.img_chk_on = load_png("chk_on.png")
        self.img_chk_off = load_png("chk_off.png")
        self.img_chk_danger = load_png("chk_danger.png")
        self.img_folder = load_png("folder.png")
        self.img_dot_green = load_png("dot_green.png")
        self.img_dot_amber = load_png("dot_amber.png")
        self.img_dot_red = load_png("dot_red.png")

    def _configure_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Slim.Horizontal.TProgressbar",
            troughcolor=BG,
            background=ACCENT,
            borderwidth=0,
            thickness=3,
        )
        style.configure(
            "Dark.Vertical.TScrollbar",
            gripcount=0,
            background="#252E42",
            darkcolor="#252E42",
            lightcolor="#252E42",
            troughcolor=BG,
            bordercolor=BG,
            arrowcolor=MUTED,
            arrowsize=12,
        )
        style.map(
            "Dark.Vertical.TScrollbar",
            background=[("active", "#36435E"), ("pressed", ACCENT)],
        )

    # -----------------------------------------------------------------------
    # Main Layout (Header + 2-Column Body + Footer)
    # -----------------------------------------------------------------------

    def _build_layout(self):
        # 1. Top Header Bar
        header = tk.Frame(self, bg=BG, padx=24, pady=12)
        header.pack(fill=tk.X)

        brand = tk.Frame(header, bg=BG)
        brand.pack(side=tk.LEFT)
        tk.Label(brand, image=self.img_logo, bg=BG).pack(side=tk.LEFT)

        title_col = tk.Frame(brand, bg=BG, padx=10)
        title_col.pack(side=tk.LEFT)
        top_t = tk.Frame(title_col, bg=BG)
        top_t.pack(anchor="w")
        tk.Label(
            top_t, text="SmartClean", font=("Segoe UI Semibold", 14), fg=TEXT, bg=BG
        ).pack(side=tk.LEFT)
        tk.Label(
            top_t,
            text="v2.2",
            font=("Segoe UI Semibold", 7),
            fg=ACCENT,
            bg=ACCENT_DARK,
            padx=6,
            pady=1,
        ).pack(side=tk.LEFT, padx=(8, 0), pady=(2, 0))
        tk.Label(
            title_col,
            text="Windows Storage Analyzer & Safe Cleanup",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=BG,
        ).pack(anchor="w")

        # Right status pill in header
        self.header_status = tk.Label(
            header,
            text="Ready to scan",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=SURFACE,
            padx=12,
            pady=5,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.header_status.pack(side=tk.RIGHT)

        # 2. Footer Action Bar (packed bottom-first for rock-solid anchoring)
        footer_wrap = tk.Frame(self, bg=SURFACE)
        footer_wrap.pack(fill=tk.X, side=tk.BOTTOM)

        # Custom 3px Canvas progress bar (zero ttk glitch)
        self.prog_canvas = tk.Canvas(
            footer_wrap, height=3, bg=BORDER, highlightthickness=0, bd=0
        )
        self.prog_canvas.pack(fill=tk.X)
        self._prog_bar_id = self.prog_canvas.create_rectangle(
            0, 0, 0, 3, fill=ACCENT, outline=""
        )
        self._prog_anim_job = None
        self._prog_pos = 0.0

        footer = tk.Frame(footer_wrap, bg=SURFACE, padx=24, pady=12)
        footer.pack(fill=tk.X)

        # Left: Recycle Bin toggle
        rb_box = tk.Frame(footer, bg=SURFACE, cursor="hand2")
        rb_box.pack(side=tk.LEFT)
        self.rb_chk_lbl = tk.Label(rb_box, image=self.img_chk_on, bg=SURFACE)
        self.rb_chk_lbl.pack(side=tk.LEFT, padx=(0, 10))
        rb_text_col = tk.Frame(rb_box, bg=SURFACE)
        rb_text_col.pack(side=tk.LEFT)
        rb_t1 = tk.Label(
            rb_text_col,
            text="Move to Recycle Bin",
            font=("Segoe UI Semibold", 9),
            fg=TEXT,
            bg=SURFACE,
            anchor="w",
        )
        rb_t1.pack(anchor="w")
        rb_t2 = tk.Label(
            rb_text_col,
            text="Recommended — deleted items remain recoverable",
            font=("Segoe UI", 7),
            fg=MUTED,
            bg=SURFACE,
            anchor="w",
        )
        rb_t2.pack(anchor="w")
        for w in (rb_box, self.rb_chk_lbl, rb_t1, rb_t2):
            w.bind("<Button-1>", self._toggle_recycle)

        # Right: Selected summary + Clean RoundedButton
        self.clean_btn = RoundedButton(
            footer,
            text="Clean Selected",
            width=142,
            height=36,
            radius=8,
            bg_color=RED,
            hover_color=RED_HOVER,
            fg_color="#FFFFFF",
            parent_bg=SURFACE,
            font=("Segoe UI Semibold", 9),
            command=self.start_clean,
        )
        self.clean_btn.configure_btn(enabled=False)
        self.clean_btn.pack(side=tk.RIGHT)

        self.selected_label = tk.Label(
            footer,
            text="0 B selected",
            font=("Segoe UI Semibold", 9),
            fg=MUTED,
            bg=SURFACE,
            padx=16,
        )
        self.selected_label.pack(side=tk.RIGHT)

        # 3. Main 2-Column Body
        body = tk.Frame(self, bg=BG, padx=24)
        body.pack(fill=tk.BOTH, expand=True, pady=(2, 14))

        self._build_left_card(body)
        self._build_right_panel(body)

    def _build_left_card(self, parent):
        left = tk.Frame(
            parent,
            bg=SURFACE,
            width=308,
            padx=18,
            pady=16,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 18))
        left.pack_propagate(False)

        # Storage Overview Header
        tk.Label(
            left,
            text="STORAGE OVERVIEW",
            font=("Segoe UI Semibold", 8),
            fg=MUTED,
            bg=SURFACE,
            anchor="w",
        ).pack(fill=tk.X)

        # Ring Gauge (compact 168x168 — 2 clean lines inside, pct pill below)
        self.ring_canvas = tk.Canvas(
            left, width=RING_SIZE, height=RING_SIZE, bg=SURFACE, highlightthickness=0, bd=0
        )
        self.ring_canvas.pack(pady=(6, 4))
        cx = RING_SIZE // 2
        self.ring_img_id = self.ring_canvas.create_image(cx, cx, image="")
        self.ring_main_id = self.ring_canvas.create_text(
            cx, cx - 8, text="--", font=("Segoe UI Semibold", 20), fill=TEXT
        )
        self.ring_sub_id = self.ring_canvas.create_text(
            cx, cx + 16, text="", font=("Segoe UI", 8), fill=MUTED
        )

        self.ring_pct_lbl = tk.Label(
            left,
            text="",
            font=("Segoe UI Semibold", 8),
            fg=ACCENT,
            bg=SURFACE_ALT,
            padx=10,
            pady=2,
        )
        self.ring_pct_lbl.pack(pady=(0, 6))

        # Divider
        tk.Frame(left, bg=BORDER, height=1).pack(fill=tk.X, pady=(2, 8))

        # Target Drives Header + Select All link
        drv_hdr = tk.Frame(left, bg=SURFACE)
        drv_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            drv_hdr,
            text="TARGET DRIVES",
            font=("Segoe UI Semibold", 8),
            fg=MUTED,
            bg=SURFACE,
        ).pack(side=tk.LEFT)

        all_lbl = tk.Label(
            drv_hdr,
            text="Select All",
            font=("Segoe UI Semibold", 8),
            fg=ACCENT,
            bg=SURFACE,
            cursor="hand2",
        )
        all_lbl.pack(side=tk.RIGHT)
        all_lbl.bind("<Button-1>", lambda _e: self.select_all_drives())

        # Bottom Scan Button anchored first so it NEVER clips
        self.start_scan_btn = RoundedButton(
            left,
            text="Scan Selected Drives",
            width=270,
            height=40,
            radius=9,
            bg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            fg_color="#FFFFFF",
            parent_bg=SURFACE,
            font=("Segoe UI Semibold", 10),
            command=self.start_scan,
        )
        self.start_scan_btn.pack(side=tk.BOTTOM, pady=(8, 0))

        tk.Label(
            left,
            text="Review items before anything is removed.",
            font=("Segoe UI", 7),
            fg=MUTED,
            bg=SURFACE,
        ).pack(side=tk.BOTTOM, pady=(6, 0))

        # Scrollable/clean container for Drive Chips in middle
        self.chips_frame = tk.Frame(left, bg=SURFACE)
        self.chips_frame.pack(fill=tk.BOTH, expand=True)

    def _build_right_panel(self, parent):
        right = tk.Frame(parent, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Toolbar Row: Title on left, Select Safe + Clear All pill buttons on right
        top = tk.Frame(right, bg=BG)
        top.pack(fill=tk.X, pady=(0, 10))

        title_wrap = tk.Frame(top, bg=BG)
        title_wrap.pack(side=tk.LEFT)
        tk.Label(
            title_wrap,
            text="Scan Results",
            font=("Segoe UI Semibold", 13),
            fg=TEXT,
            bg=BG,
        ).pack(side=tk.LEFT)
        self.res_count_lbl = tk.Label(
            title_wrap,
            text="",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=BG,
            padx=10,
        )
        self.res_count_lbl.pack(side=tk.LEFT, pady=(3, 0))

        btn_group = tk.Frame(top, bg=BG)
        btn_group.pack(side=tk.RIGHT)

        self.btn_clear_all = RoundedButton(
            btn_group,
            text="Clear All",
            width=82,
            height=28,
            radius=6,
            bg_color=SURFACE,
            hover_color=SURFACE_ALT,
            fg_color=MUTED,
            outline_color=BORDER_LIGHT,
            parent_bg=BG,
            font=("Segoe UI", 8),
            command=self.deselect_all,
        )
        self.btn_clear_all.pack(side=tk.RIGHT)

        self.btn_select_safe = RoundedButton(
            btn_group,
            text="Select Safe",
            width=92,
            height=28,
            radius=6,
            bg_color=GREEN_BG,
            hover_color="#093D2F",
            fg_color=GREEN,
            outline_color="#115E46",
            parent_bg=BG,
            font=("Segoe UI Semibold", 8),
            command=self.select_safe,
        )
        self.btn_select_safe.pack(side=tk.RIGHT, padx=(0, 8))

        # Filter Tabs Bar
        tabs_bar = tk.Frame(right, bg=SURFACE, padx=6, pady=5, highlightthickness=1, highlightbackground=BORDER)
        tabs_bar.pack(fill=tk.X, pady=(0, 10))

        for name in FILTERS:
            lbl = tk.Label(
                tabs_bar,
                text=name,
                font=("Segoe UI", 8),
                bg=SURFACE,
                fg=MUTED,
                padx=10,
                pady=4,
                cursor="hand2",
            )
            lbl.pack(side=tk.LEFT, padx=(0, 4))
            lbl.bind("<Button-1>", lambda _e, n=name: self.set_filter(n))
            self.filter_chips[name] = {"lbl": lbl}
        self._style_filter_chips()

        # High Risk Warning Banner (shown only when danger items are checked)
        self.warn_banner = tk.Frame(
            right,
            bg=DANGER_BG,
            padx=12,
            pady=7,
            highlightthickness=1,
            highlightbackground=DANGER_BORDER,
        )
        self.warn_label = tk.Label(
            self.warn_banner,
            text="",
            font=("Segoe UI Semibold", 8),
            fg="#FDA4AF",
            bg=DANGER_BG,
            anchor="w",
        )
        self.warn_label.pack(fill=tk.X)

        # Results Scrollable Container
        self.list_wrap = tk.Frame(right, bg=BG)
        self.list_wrap.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(self.list_wrap, bg=BG, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(
            self.list_wrap,
            orient="vertical",
            command=self.canvas.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.cards_frame = tk.Frame(self.canvas, bg=BG)
        self.cards_window = self.canvas.create_window(
            (0, 0), window=self.cards_frame, anchor="nw"
        )
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(6, 0))

        self.cards_frame.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfig(self.cards_window, width=e.width),
        )
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _on_mousewheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _toggle_recycle(self, _event=None):
        if self.is_busy:
            return
        self.recycle_enabled = not self.recycle_enabled
        self.rb_chk_lbl.config(
            image=self.img_chk_on if self.recycle_enabled else self.img_chk_off
        )

    def _start_prog_indeterminate(self):
        self._stop_prog()
        self._prog_pos = 0.0
        self._tick_prog()

    def _tick_prog(self):
        w = max(1, self.prog_canvas.winfo_width())
        seg = max(80, int(w * 0.24))
        x1 = int(self._prog_pos * (w + seg)) - seg
        x2 = x1 + seg
        self.prog_canvas.coords(self._prog_bar_id, max(0, x1), 0, min(w, x2), 3)
        self._prog_pos += 0.025
        if self._prog_pos > 1.0:
            self._prog_pos = 0.0
        self._prog_anim_job = self.after(16, self._tick_prog)

    def _set_prog_determinate(self, step: int, total: int):
        self._stop_prog()
        w = max(1, self.prog_canvas.winfo_width())
        fill_w = int(w * min(1.0, step / max(1, total)))
        self.prog_canvas.coords(self._prog_bar_id, 0, 0, fill_w, 3)

    def _stop_prog(self):
        if self._prog_anim_job is not None:
            self.after_cancel(self._prog_anim_job)
            self._prog_anim_job = None
        self.prog_canvas.coords(self._prog_bar_id, 0, 0, 0, 3)

    # -----------------------------------------------------------------------
    # Storage Ring & Drive Selector Chips
    # -----------------------------------------------------------------------

    def _make_ring_image(self, pct: float, color: str):
        s = 4
        size = RING_SIZE * s
        w = 10 * s
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad = w // 2 + 6 * s
        box = [pad, pad, size - pad, size - pad]
        d.arc(box, 0, 360, fill=TRACK, width=w)
        if pct > 0:
            end = -90 + 360 * min(pct, 100) / 100
            d.arc(box, -90, end, fill=color, width=w)
        return ImageTk.PhotoImage(
            img.resize((RING_SIZE, RING_SIZE), Image.Resampling.LANCZOS)
        )

    def update_ring(self):
        sel = [d for d in self.drives if d["letter"].upper() in self.selected_drives]
        if not sel:
            self.ring_photo = self._make_ring_image(0, ACCENT)
            self.ring_canvas.itemconfig(self.ring_img_id, image=self.ring_photo)
            self.ring_canvas.itemconfig(self.ring_main_id, text="--")
            self.ring_canvas.itemconfig(self.ring_sub_id, text="select a drive")
            self.ring_pct_lbl.config(text="No drive selected", fg=MUTED)
            return
        total = sum(d["total"] for d in sel)
        used = sum(d["used"] for d in sel)
        free = sum(d["free"] for d in sel)
        pct = used / total * 100 if total else 0
        color = GREEN if pct < 70 else (AMBER if pct < 88 else RED)
        self.ring_photo = self._make_ring_image(pct, color)
        self.ring_canvas.itemconfig(self.ring_img_id, image=self.ring_photo)
        self.ring_canvas.itemconfig(self.ring_main_id, text=f"{free:.1f} GB")
        self.ring_canvas.itemconfig(self.ring_sub_id, text=f"free of {total:.0f} GB")
        names = " + ".join(sorted(d["letter"] for d in sel))
        self.ring_pct_lbl.config(text=f"{pct:.0f}% USED  •  {names}", fg=color)

    def refresh_drives(self, init_select_all: bool = False):
        for w in self.chips_frame.winfo_children():
            w.destroy()
        self.drive_chips.clear()
        self.drives = get_drives_info()
        if init_select_all:
            self.selected_drives = {d["letter"].upper() for d in self.drives}
        else:
            self.selected_drives &= {d["letter"].upper() for d in self.drives}

        for drv in self.drives:
            ltr = drv["letter"].upper()
            dot_col = RED if drv["free"] < 15 else (AMBER if drv["free"] < 30 else GREEN)
            dot_img = (
                self.img_dot_red
                if drv["free"] < 15
                else (self.img_dot_amber if drv["free"] < 30 else self.img_dot_green)
            )

            row = tk.Frame(
                self.chips_frame,
                bg=SURFACE_ALT,
                padx=10,
                pady=5,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=BORDER,
            )
            row.pack(fill=tk.X, pady=(0, 5))

            top = tk.Frame(row, bg=SURFACE_ALT)
            top.pack(fill=tk.X)

            chk = tk.Label(top, bg=SURFACE_ALT)
            chk.pack(side=tk.LEFT, padx=(0, 8))
            dot_lbl = tk.Label(top, image=dot_img, bg=SURFACE_ALT)
            dot_lbl.pack(side=tk.LEFT, padx=(0, 6))
            name = tk.Label(
                top, text=f"Drive {drv['letter']}", font=("Segoe UI Semibold", 9), bg=SURFACE_ALT
            )
            name.pack(side=tk.LEFT)
            info = tk.Label(
                top,
                text=f"{drv['free']:.1f} GB free",
                font=("Segoe UI Semibold", 8),
                fg=dot_col,
                bg=SURFACE_ALT,
            )
            info.pack(side=tk.RIGHT)

            # Mini drive capacity bar
            bar_bg = tk.Frame(row, bg=BG, height=2)
            bar_bg.pack(fill=tk.X, pady=(4, 0))
            bar_bg.pack_propagate(False)
            pct = max(2, min(100, int(drv["pct"])))
            tk.Frame(bar_bg, bg=dot_col, height=2).place(
                relx=0, rely=0, relwidth=pct / 100.0, relheight=1
            )

            targets = (row, top, chk, dot_lbl, name, info)
            for w in targets:
                w.bind("<Button-1>", lambda _e, d=ltr: self.toggle_drive(d))

            self.drive_chips[ltr] = {
                "row": row,
                "chk": chk,
                "name": name,
                "bg": targets,
            }

        self._style_drive_chips()
        self.update_ring()

    def _style_drive_chips(self):
        for ltr, dc in self.drive_chips.items():
            sel = ltr in self.selected_drives
            bg = SURFACE_ALT if sel else BG
            dc["row"].config(highlightbackground=ACCENT if sel else BORDER)
            for w in dc["bg"]:
                w.config(bg=bg)
            dc["chk"].config(image=self.img_chk_on if sel else self.img_chk_off)
            dc["name"].config(fg=TEXT if sel else MUTED)

    def toggle_drive(self, letter: str):
        if self.is_busy:
            return
        if letter in self.selected_drives:
            self.selected_drives.discard(letter)
        else:
            self.selected_drives.add(letter)
        self._style_drive_chips()
        self.update_ring()

    def select_all_drives(self):
        if self.is_busy:
            return
        self.selected_drives = set(self.drive_chips.keys())
        self._style_drive_chips()
        self.update_ring()

    # -----------------------------------------------------------------------
    # Filter Tabs
    # -----------------------------------------------------------------------

    def _style_filter_chips(self):
        counts = {"All": len(self.items)}
        for grp in FILTERS[1:]:
            counts[grp] = sum(1 for i in self.items if i["group"] == grp)
        for name, fc in self.filter_chips.items():
            active = name == self.active_filter
            suffix = f" ({counts.get(name, 0)})" if self.has_scanned else ""
            fc["lbl"].config(
                text=name + suffix,
                bg=ACCENT_DARK if active else SURFACE,
                fg=ACCENT_HOVER if active else MUTED,
                font=("Segoe UI Semibold" if active else "Segoe UI", 8),
            )

    def set_filter(self, name: str):
        if self.is_busy:
            return
        self.active_filter = name
        self._style_filter_chips()
        self._render_cards()

    # -----------------------------------------------------------------------
    # Scan Execution
    # -----------------------------------------------------------------------

    def start_scan(self):
        if self.is_busy:
            return
        if not self.selected_drives:
            messagebox.showwarning("Select Drive", "Please select at least 1 drive to scan.")
            return

        self.is_busy = True
        self.has_scanned = False
        self.items = []
        self.active_filter = "All"
        self.res_count_lbl.config(text="")
        self.selected_label.config(text="0 B  •  0 selected", fg=MUTED)
        self._style_filter_chips()
        self._render_cards()

        self.start_scan_btn.configure_btn(enabled=False, text="Scanning...")
        self.clean_btn.configure_btn(enabled=False)
        self.warn_banner.pack_forget()
        self.header_status.config(text="Scanning...", fg=ACCENT)
        self._start_prog_indeterminate()
        drives_copy = set(self.selected_drives)

        def worker():
            found = scan_system(
                progress_cb=lambda m: self.after(
                    0, lambda msg=m: self.header_status.config(text=msg)
                ),
                selected_drives=drives_copy,
            )
            self.after(0, lambda: self._on_scan_done(found, drives_copy))

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self, found: list[dict], scanned_drives: set[str]):
        self._stop_prog()
        self.items = found
        self.is_busy = False
        self.has_scanned = True
        self.start_scan_btn.configure_btn(enabled=True, text="Rescan Selected Drives")
        total = sum(i["size"] for i in self.items)
        drv_txt = ", ".join(sorted(scanned_drives))
        self.header_status.config(
            text=f"Scanned [{drv_txt}] • {len(self.items)} items ({format_size(total)})",
            fg=GREEN,
        )
        self.res_count_lbl.config(text=f"{len(self.items)} items found")
        self._style_filter_chips()
        self._render_cards()
        self._update_selected_summary()

    # -----------------------------------------------------------------------
    # Result Cards (Uniform Grid Columns)
    # -----------------------------------------------------------------------

    def _truncate(self, text: str, limit: int) -> str:
        return text if len(text) <= limit else text[: limit - 3] + "..."

    def _render_cards(self):
        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.card_widgets.clear()

        if not self.has_scanned:
            holder = tk.Frame(self.cards_frame, bg=SURFACE, padx=28, pady=48,
                              highlightthickness=1, highlightbackground=BORDER)
            holder.pack(fill=tk.X, pady=40)
            if self.is_busy:
                tk.Label(
                    holder,
                    text="Scanning Storage...",
                    font=("Segoe UI Semibold", 13),
                    fg=ACCENT,
                    bg=SURFACE,
                ).pack()
                tk.Label(
                    holder,
                    text="Analyzing selected drives for temp files, caches, and large items.\nPlease wait a moment.",
                    font=("Segoe UI", 9),
                    fg=MUTED,
                    bg=SURFACE,
                    justify=tk.CENTER,
                ).pack(pady=(8, 0))
            else:
                tk.Label(
                    holder,
                    text="Ready to Analyze Storage",
                    font=("Segoe UI Semibold", 13),
                    fg=TEXT,
                    bg=SURFACE,
                ).pack()
                tk.Label(
                    holder,
                    text="Choose one or more target drives on the left panel, then click\n“Scan Selected Drives” to inspect junk files and large folders.",
                    font=("Segoe UI", 9),
                    fg=MUTED,
                    bg=SURFACE,
                    justify=tk.CENTER,
                ).pack(pady=(8, 0))
            return

        cat = self.active_filter
        filtered = [
            (i, it)
            for i, it in enumerate(self.items)
            if cat == "All" or it["group"] == cat
        ]
        if not filtered:
            tk.Label(
                self.cards_frame,
                text="No items found in this category.",
                font=("Segoe UI", 9),
                fg=MUTED,
                bg=BG,
                pady=48,
            ).pack()
            return

        for idx, item in filtered:
            is_danger = item["risk"] == "danger"
            hot = is_danger and item["checked"]
            card_bg = DANGER_BG if hot else CARD

            card = tk.Frame(
                self.cards_frame,
                bg=card_bg,
                padx=12,
                pady=8,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=DANGER_BORDER if hot else BORDER,
            )
            card.pack(fill=tk.X, pady=(0, 5))
            card.columnconfigure(1, weight=1)

            # Col 0: Checkbox
            chk_img = (
                (self.img_chk_danger if is_danger else self.img_chk_on)
                if item["checked"]
                else self.img_chk_off
            )
            chk_lbl = tk.Label(card, image=chk_img, bg=card_bg)
            chk_lbl.grid(row=0, column=0, padx=(0, 10), sticky="w")

            # Col 1: Info (Badge + Title, Description)
            info = tk.Frame(card, bg=card_bg)
            info.grid(row=0, column=1, sticky="ew")

            top_row = tk.Frame(info, bg=card_bg)
            top_row.pack(fill=tk.X)

            b_text, b_fg, b_bg = RISK_BADGE.get(item["risk"], ("INFO", MUTED, SURFACE_ALT))
            badge = tk.Label(
                top_row,
                text=b_text,
                font=("Segoe UI Semibold", 7),
                fg=b_fg,
                bg=b_bg,
                padx=6,
                pady=1,
            )
            badge.pack(side=tk.LEFT, padx=(0, 8))

            name_lbl = tk.Label(
                top_row,
                text=self._truncate(item["name"], 46),
                font=("Segoe UI Semibold", 9),
                fg=TEXT,
                bg=card_bg,
                anchor="w",
            )
            name_lbl.pack(side=tk.LEFT, fill=tk.X)

            desc_fg = "#FDA4AF" if is_danger else ("#FCD34D" if item["risk"] == "caution" else MUTED)
            desc_lbl = tk.Label(
                info,
                text=self._truncate(item["desc"], 74),
                font=("Segoe UI", 8),
                fg=desc_fg,
                bg=card_bg,
                anchor="w",
            )
            desc_lbl.pack(fill=tk.X, pady=(2, 0))

            # Col 2: Fixed-width right-aligned size
            sz_color = (
                RED
                if item["size"] >= 2 * 1024**3
                else (AMBER if item["size"] >= 500 * 1024**2 else TEXT)
            )
            sz_lbl = tk.Label(
                card,
                text=format_size(item["size"]),
                font=("Segoe UI Semibold", 9),
                fg=sz_color,
                bg=card_bg,
                width=10,
                anchor="e",
            )
            sz_lbl.grid(row=0, column=2, padx=(10, 8), sticky="e")

            # Col 3: Fixed-width Open Folder action
            if not item.get("is_recycle_bin"):
                open_btn = tk.Button(
                    card,
                    image=self.img_folder,
                    bg=SURFACE_ALT,
                    activebackground=BORDER_LIGHT,
                    relief=tk.FLAT,
                    bd=0,
                    padx=7,
                    pady=5,
                    cursor="hand2",
                    command=lambda p=item["path"]: self._open_path(p),
                )
                open_btn.grid(row=0, column=3, sticky="e")
            else:
                spacer = tk.Frame(card, width=30, height=26, bg=card_bg)
                spacer.grid(row=0, column=3, sticky="e")

            clickable = (card, chk_lbl, info, top_row, badge, name_lbl, desc_lbl, sz_lbl)
            for w in clickable:
                w.bind("<Button-1>", lambda _e, i=idx: self._toggle_item(i))
            self.card_widgets.append(
                {"idx": idx, "card": card, "chk": chk_lbl, "bg_targets": clickable}
            )

        self.canvas.yview_moveto(0)

    def _toggle_item(self, idx: int):
        if self.is_busy:
            return
        self.items[idx]["checked"] = not self.items[idx]["checked"]
        self._refresh_visible_checks()

    def _open_path(self, path_str: str):
        p = Path(path_str)
        target = p if p.is_dir() else p.parent
        if target.exists():
            os.startfile(str(target))
        else:
            messagebox.showwarning("Info", f"Location not found:\n{target}")

    def _update_selected_summary(self):
        sel = [i for i in self.items if i["checked"]]
        sel_bytes = sum(i["size"] for i in sel)
        danger_count = sum(1 for i in sel if i["risk"] == "danger")

        self.selected_label.config(
            text=f"{format_size(sel_bytes)}  •  {len(sel)} selected",
            fg=TEXT if sel else MUTED,
        )
        self.clean_btn.configure_btn(enabled=bool(sel))

        if danger_count > 0:
            self.warn_label.config(
                text=f"WARNING: {danger_count} HIGH RISK item(s) selected — verify they do not contain logins or save data."
            )
            if not self.warn_banner.winfo_ismapped():
                self.warn_banner.pack(fill=tk.X, pady=(0, 8), before=self.list_wrap)
        else:
            self.warn_banner.pack_forget()

    def select_safe(self):
        if self.is_busy or not self.has_scanned:
            return
        for item in self.items:
            item["checked"] = item["risk"] == "safe"
        self._refresh_visible_checks()

    def deselect_all(self):
        if self.is_busy or not self.has_scanned:
            return
        for item in self.items:
            item["checked"] = False
        self._refresh_visible_checks()

    def _refresh_visible_checks(self):
        badge_bgs = {GREEN, AMBER, RED, GREEN_BG, AMBER_BG, RED_BG}
        for cw in self.card_widgets:
            item = self.items[cw["idx"]]
            checked = item["checked"]
            is_danger = item["risk"] == "danger"
            new_bg = DANGER_BG if (is_danger and checked) else CARD
            cw["card"].config(
                highlightbackground=DANGER_BORDER if (is_danger and checked) else BORDER
            )
            for w in cw["bg_targets"]:
                if w.cget("bg") not in badge_bgs:
                    w.config(bg=new_bg)
            cw["chk"].config(
                image=(self.img_chk_danger if is_danger else self.img_chk_on)
                if checked
                else self.img_chk_off
            )
        self._update_selected_summary()

    # -----------------------------------------------------------------------
    # Cleanup Execution
    # -----------------------------------------------------------------------

    def start_clean(self):
        if self.is_busy:
            return
        targets = [i for i in self.items if i["checked"]]
        if not targets:
            return

        total_bytes = sum(i["size"] for i in targets)
        danger_items = [i["name"] for i in targets if i["risk"] == "danger"]
        mode_text = (
            "moved to Recycle Bin (recoverable)"
            if self.recycle_enabled
            else "PERMANENTLY DELETED"
        )
        warn_extra = ""
        if danger_items:
            listed = ", ".join(danger_items[:5])
            if len(danger_items) > 5:
                listed += f" (+{len(danger_items) - 5} more)"
            warn_extra = f"\n\nHIGH RISK ITEMS SELECTED:\n{listed}\nMake sure they do not contain important data or logins!"

        if not messagebox.askyesno(
            "Confirm Cleanup",
            f"Clean {len(targets)} selected items ({format_size(total_bytes)})?\nMode: {mode_text}.{warn_extra}",
        ):
            return

        self.is_busy = True
        self.start_scan_btn.configure_btn(enabled=False)
        self.clean_btn.configure_btn(enabled=False, text="Cleaning...")
        self._set_prog_determinate(0, len(targets))
        to_recycle = self.recycle_enabled

        def worker():
            try:
                ctypes.windll.ole32.CoInitialize(None)
            except Exception:
                pass
            freed = 0
            logs = []
            try:
                for step, item in enumerate(targets, 1):
                    self.after(
                        0,
                        lambda n=item["name"], s=step, t=len(targets): (
                            self.header_status.config(text=f"Cleaning: {n}...", fg=AMBER),
                            self._set_prog_determinate(s, t),
                        ),
                    )
                    if item.get("is_recycle_bin"):
                        ok, msg = empty_recycle_bin()
                        delta = item["size"] if ok else 0
                        after_sz = 0 if ok else item["size"]
                    else:
                        p_obj = Path(item["path"])
                        before_sz = (
                            dir_size_bytes(p_obj)
                            if p_obj.is_dir()
                            else (p_obj.stat().st_size if p_obj.exists() else 0)
                        )
                        if item["keep_folder"]:
                            ok, msg = clear_folder_contents(item["path"], to_recycle)
                        else:
                            ok, msg = (
                                move_to_recycle_bin(item["path"])
                                if to_recycle
                                else delete_permanently(item["path"])
                            )
                        after_sz = (
                            dir_size_bytes(p_obj)
                            if p_obj.is_dir()
                            else (p_obj.stat().st_size if p_obj.exists() else 0)
                        )
                        delta = max(0, before_sz - after_sz)
                    item["_after_size"] = after_sz
                    item["_cleaned_ok"] = ok
                    freed += delta
                    logs.append(f"{'✓' if ok else '✗'} {item['name']}: {msg}")
            finally:
                try:
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass
            self.after(0, lambda: self._on_clean_done(freed, logs))

        threading.Thread(target=worker, daemon=True).start()

    def _on_clean_done(self, freed: int, logs: list[str]):
        self.is_busy = False
        self._stop_prog()
        self.start_scan_btn.configure_btn(enabled=True)
        self.clean_btn.configure_btn(enabled=False, text="Clean Selected")

        # Update items in-place instantly (no 2-minute blocking rescan)
        updated_items = []
        for item in self.items:
            if item["checked"]:
                after_sz = item.pop("_after_size", 0)
                item.pop("_cleaned_ok", None)
                item["checked"] = False
                if after_sz >= 5 * 1024**2:
                    item["size"] = after_sz
                    updated_items.append(item)
            else:
                updated_items.append(item)
        self.items = updated_items

        self.refresh_drives(init_select_all=False)
        self.res_count_lbl.config(text=f"{len(self.items)} items found")
        self._style_filter_chips()
        self._render_cards()
        self._update_selected_summary()
        self.header_status.config(
            text=f"Cleaned! Freed {format_size(freed)} • {len(self.items)} items remaining",
            fg=GREEN,
        )
        summary = "\n".join(logs[:18])
        if len(logs) > 18:
            summary += f"\n... and {len(logs) - 18} more items."
        messagebox.showinfo(
            "Cleanup Complete",
            f"Cleanup finished!\nSpace freed: {format_size(freed)}\n\n{summary}",
        )


if __name__ == "__main__":
    app = SmartCleanApp()
    app.mainloop()
