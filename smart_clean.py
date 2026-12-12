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
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res == 0 and not op.fAnyOperationsAborted:
            return True, "Moved to Recycle Bin"
        return False, f"Failed (code {res}) or file is in use"
    except Exception as exc:
        return False, str(exc)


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


def clear_folder_contents(folder_path: str, to_recycle: bool) -> tuple[bool, str]:
    """Delete contents inside a folder without deleting the root folder itself."""
    p = Path(folder_path)
    if not p.exists():
        return False, "Folder does not exist"
    deleted_any = False
    skipped = 0
    for child in list(p.iterdir()):
        ok, _ = (
            move_to_recycle_bin(str(child))
            if to_recycle
            else delete_permanently(str(child))
        )
        if ok:
            deleted_any = True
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


def dir_size_bytes(path: Path, max_depth: int = 10) -> int:
    """Fast recursive directory size calculation using os.scandir."""
    total = 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False) and max_depth > 0:
                        total += dir_size_bytes(Path(entry.path), max_depth - 1)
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


def scan_other_drive(drive_letter: str, drive_root: str, report) -> list[dict]:
    """Scan large files (>=200 MB) and large root folders (>=1 GB) on non-system drives."""
    results = []
    root_path = Path(drive_root)
    if not root_path.exists():
        return results

    report(f"Scanning drive {drive_letter} (large folders & files)...")
    large_files = []

    def walk_limited(current: Path, depth: int):
        if depth < 0:
            return
        try:
            with os.scandir(current) as it:
                for entry in it:
                    name_low = entry.name.lower()
                    if entry.is_dir(follow_symlinks=False):
                        if name_low in SKIP_DRIVE_DIRS or name_low.startswith("$"):
                            continue
                        walk_limited(Path(entry.path), depth - 1)
                    elif entry.is_file(follow_symlinks=False):
                        try:
                            st = entry.stat(follow_symlinks=False)
                            if st.st_size >= 200 * 1024**2:
                                mtime = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y")
                                ext = Path(entry.name).suffix.lower()
                                tag = "Installer/ISO" if ext in {".exe", ".msi", ".iso"} else "Large file"
                                large_files.append((entry.path, entry.name, st.st_size, mtime, tag))
                        except OSError:
                            pass
        except OSError:
            pass

    try:
        for entry in os.scandir(root_path):
            if entry.is_dir(follow_symlinks=False):
                if entry.name.lower() in SKIP_DRIVE_DIRS or entry.name.startswith("$"):
                    continue
                sz = dir_size_bytes(Path(entry.path), max_depth=4)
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

    walk_limited(root_path, depth=5)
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
# Minimal Dashboard UI (single screen, storage ring, no sidebar)
# ---------------------------------------------------------------------------
import math

BG = "#0B0E14"
PANEL = "#121722"
PANEL_ALT = "#192030"
BORDER = "#222A3B"
TRACK = "#1C2333"
DANGER_BG = "#2A121B"
DANGER_BORDER = "#881337"

ACCENT = "#22D3EE"
ACCENT_HOVER = "#67E8F9"
GREEN = "#34D399"
AMBER = "#FBBF24"
RED = "#F43F5E"
TEXT = "#F1F5F9"
MUTED = "#7C8799"

RISK_BADGE = {
    "safe": ("SAFE", GREEN, "#06281D"),
    "caution": ("CHECK FIRST", AMBER, "#3A2705"),
    "danger": ("HIGH RISK", RED, "#4C0519"),
}

RING = 236
FILTERS = ["All", "Safe", "Dev Cache", "Downloads", "AppData", "Other Drives"]


class SmartCleanApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SmartClean")
        self.geometry("980x640")
        self.minsize(900, 600)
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
            troughcolor=PANEL,
            background=ACCENT,
            borderwidth=0,
            thickness=3,
        )

    # -----------------------------------------------------------------------
    # Layout
    # -----------------------------------------------------------------------

    def _build_layout(self):
        # Header
        header = tk.Frame(self, bg=BG, padx=24, pady=14)
        header.pack(fill=tk.X)
        tk.Label(header, image=self.img_logo, bg=BG).pack(side=tk.LEFT)
        tk.Label(
            header, text="SmartClean", font=("Segoe UI Semibold", 14), fg=TEXT, bg=BG, padx=10
        ).pack(side=tk.LEFT)
        tk.Label(
            header, text="v2.2", font=("Segoe UI", 8), fg=MUTED, bg=BG
        ).pack(side=tk.LEFT, pady=(4, 0))

        self.rescan_btn = tk.Button(
            header,
            text="Rescan",
            font=("Segoe UI Semibold", 8),
            bg=PANEL,
            fg=ACCENT,
            activebackground=PANEL_ALT,
            activeforeground=TEXT,
            relief=tk.FLAT,
            bd=0,
            padx=14,
            pady=5,
            cursor="hand2",
            command=self.start_scan,
            state=tk.DISABLED,
        )
        self.rescan_btn.pack(side=tk.RIGHT)

        # Bottom bar (packed first so it stays at the bottom)
        self.progress = ttk.Progressbar(
            self, style="Slim.Horizontal.TProgressbar", mode="indeterminate"
        )
        self.progress.pack(fill=tk.X, side=tk.BOTTOM, padx=24)

        bottom = tk.Frame(self, bg=PANEL, padx=24, pady=12)
        bottom.pack(fill=tk.X, side=tk.BOTTOM)

        rb_row = tk.Frame(bottom, bg=PANEL, cursor="hand2")
        rb_row.pack(side=tk.LEFT)
        self.rb_chk_lbl = tk.Label(rb_row, image=self.img_chk_on, bg=PANEL)
        self.rb_chk_lbl.pack(side=tk.LEFT, padx=(0, 8))
        rb_txt = tk.Label(
            rb_row, text="Move to Recycle Bin", font=("Segoe UI", 8), fg=TEXT, bg=PANEL
        )
        rb_txt.pack(side=tk.LEFT)
        for w in (rb_row, self.rb_chk_lbl, rb_txt):
            w.bind("<Button-1>", self._toggle_recycle)

        self.status_label = tk.Label(
            bottom,
            text="Select drives, then press Scan.",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=PANEL,
            anchor="w",
            padx=18,
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.clean_btn = tk.Button(
            bottom,
            text="Clean Selected",
            font=("Segoe UI Semibold", 9),
            bg="#262B38",
            fg="#64748B",
            activebackground="#FB7185",
            activeforeground=TEXT,
            relief=tk.FLAT,
            bd=0,
            padx=20,
            pady=8,
            cursor="hand2",
            state=tk.DISABLED,
            command=self.start_clean,
        )
        self.clean_btn.pack(side=tk.RIGHT)

        self.selected_label = tk.Label(
            bottom,
            text="0 B selected",
            font=("Segoe UI Semibold", 9),
            fg=TEXT,
            bg=PANEL,
            padx=14,
        )
        self.selected_label.pack(side=tk.RIGHT)

        # Body: left dashboard card + right results
        body = tk.Frame(self, bg=BG, padx=24)
        body.pack(fill=tk.BOTH, expand=True, pady=(0, 14))

        self._build_left_card(body)
        self._build_right_panel(body)

    def _build_left_card(self, parent):
        left = tk.Frame(
            parent, bg=PANEL, width=316, padx=20, pady=18,
            highlightthickness=1, highlightbackground=BORDER,
        )
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 16))
        left.pack_propagate(False)

        tk.Label(
            left, text="STORAGE", font=("Segoe UI Semibold", 8), fg=MUTED, bg=PANEL, anchor="w"
        ).pack(fill=tk.X)

        self.ring_canvas = tk.Canvas(
            left, width=RING, height=RING, bg=PANEL, highlightthickness=0, bd=0
        )
        self.ring_canvas.pack(pady=(6, 10))
        self.ring_img_id = self.ring_canvas.create_image(RING // 2, RING // 2, image="")
        self.ring_main_id = self.ring_canvas.create_text(
            RING // 2, RING // 2 - 12, text="--", font=("Segoe UI Semibold", 26), fill=TEXT
        )
        self.ring_sub_id = self.ring_canvas.create_text(
            RING // 2, RING // 2 + 18, text="", font=("Segoe UI", 9), fill=MUTED
        )
        self.ring_pct_id = self.ring_canvas.create_text(
            RING // 2, RING // 2 + 40, text="", font=("Segoe UI Semibold", 8), fill=ACCENT
        )

        head = tk.Frame(left, bg=PANEL)
        head.pack(fill=tk.X, pady=(2, 6))
        tk.Label(
            head, text="DRIVES TO SCAN", font=("Segoe UI Semibold", 8), fg=MUTED, bg=PANEL
        ).pack(side=tk.LEFT)
        self.all_btn = tk.Label(
            head, text="Select all", font=("Segoe UI", 8), fg=ACCENT, bg=PANEL, cursor="hand2"
        )
        self.all_btn.pack(side=tk.RIGHT)
        self.all_btn.bind("<Button-1>", lambda _e: self.select_all_drives())

        self.chips_frame = tk.Frame(left, bg=PANEL)
        self.chips_frame.pack(fill=tk.X)

        self.start_scan_btn = tk.Button(
            left,
            text="Scan",
            font=("Segoe UI Semibold", 11),
            bg=ACCENT,
            fg="#04222A",
            activebackground=ACCENT_HOVER,
            activeforeground="#04222A",
            relief=tk.FLAT,
            bd=0,
            pady=11,
            cursor="hand2",
            command=self.start_scan,
        )
        self.start_scan_btn.pack(side=tk.BOTTOM, fill=tk.X)

        tk.Label(
            left,
            text="Nothing is deleted until you review\nand confirm the items.",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=PANEL,
            justify=tk.CENTER,
        ).pack(side=tk.BOTTOM, pady=(0, 10))

    def _build_right_panel(self, parent):
        right = tk.Frame(parent, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        top = tk.Frame(right, bg=BG)
        top.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            top, text="Results", font=("Segoe UI Semibold", 12), fg=TEXT, bg=BG
        ).pack(side=tk.LEFT)

        sel_row = tk.Frame(top, bg=BG)
        sel_row.pack(side=tk.RIGHT)
        for text, cmd, color in (
            ("Select safe", self.select_safe, GREEN),
            ("Clear", self.deselect_all, MUTED),
        ):
            b = tk.Label(sel_row, text=text, font=("Segoe UI", 8), fg=color, bg=BG, cursor="hand2", padx=6)
            b.pack(side=tk.LEFT)
            b.bind("<Button-1>", lambda _e, c=cmd: c())

        # Filter chips
        chips = tk.Frame(right, bg=BG)
        chips.pack(fill=tk.X, pady=(0, 8))
        for name in FILTERS:
            lbl = tk.Label(
                chips,
                text=name,
                font=("Segoe UI", 8),
                bg=PANEL,
                fg=MUTED,
                padx=11,
                pady=4,
                cursor="hand2",
            )
            lbl.pack(side=tk.LEFT, padx=(0, 6))
            lbl.bind("<Button-1>", lambda _e, n=name: self.set_filter(n))
            self.filter_chips[name] = {"lbl": lbl}
        self._style_filter_chips()

        self.warn_banner = tk.Frame(
            right, bg=DANGER_BG, padx=10, pady=6,
            highlightthickness=1, highlightbackground=DANGER_BORDER,
        )
        self.warn_label = tk.Label(
            self.warn_banner, text="", font=("Segoe UI Semibold", 8),
            fg="#FDA4AF", bg=DANGER_BG, anchor="w",
        )
        self.warn_label.pack(fill=tk.X)

        self.list_wrap = tk.Frame(right, bg=BG)
        self.list_wrap.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(self.list_wrap, bg=BG, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(self.list_wrap, orient="vertical", command=self.canvas.yview)
        self.cards_frame = tk.Frame(self.canvas, bg=BG)
        self.cards_window = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))

        self.cards_frame.bind(
            "<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas.bind(
            "<Configure>", lambda e: self.canvas.itemconfig(self.cards_window, width=e.width)
        )
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _on_mousewheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _toggle_recycle(self, _event=None):
        self.recycle_enabled = not self.recycle_enabled
        self.rb_chk_lbl.config(image=self.img_chk_on if self.recycle_enabled else self.img_chk_off)

    # -----------------------------------------------------------------------
    # Storage ring + drive chips
    # -----------------------------------------------------------------------

    def _make_ring_image(self, pct: float, color: str):
        s = 4
        size = RING * s
        w = 18 * s
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad = w // 2 + 4 * s
        box = [pad, pad, size - pad, size - pad]
        d.arc(box, 0, 360, fill=TRACK, width=w)
        if pct > 0:
            end = -90 + 360 * min(pct, 100) / 100
            d.arc(box, -90, end, fill=color, width=w)
            r = (size - 2 * pad) / 2
            c = size / 2
            for ang in (-90, end):
                x = c + r * math.cos(math.radians(ang))
                y = c + r * math.sin(math.radians(ang))
                d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=color)
        return ImageTk.PhotoImage(img.resize((RING, RING), Image.Resampling.LANCZOS))

    def update_ring(self):
        sel = [d for d in self.drives if d["letter"].upper() in self.selected_drives]
        if not sel:
            self.ring_photo = self._make_ring_image(0, ACCENT)
            self.ring_canvas.itemconfig(self.ring_img_id, image=self.ring_photo)
            self.ring_canvas.itemconfig(self.ring_main_id, text="--")
            self.ring_canvas.itemconfig(self.ring_sub_id, text="select a drive")
            self.ring_canvas.itemconfig(self.ring_pct_id, text="")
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
        self.ring_canvas.itemconfig(self.ring_pct_id, text=f"{pct:.0f}% USED  ·  {names}", fill=color)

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
            dot = (
                self.img_dot_red if drv["free"] < 15
                else (self.img_dot_amber if drv["free"] < 30 else self.img_dot_green)
            )
            row = tk.Frame(self.chips_frame, bg=PANEL_ALT, padx=10, pady=7, cursor="hand2",
                           highlightthickness=1)
            row.pack(fill=tk.X, pady=(0, 6))
            chk = tk.Label(row, bg=PANEL_ALT)
            chk.pack(side=tk.LEFT, padx=(0, 8))
            dot_lbl = tk.Label(row, image=dot, bg=PANEL_ALT)
            dot_lbl.pack(side=tk.LEFT, padx=(0, 6))
            name = tk.Label(row, text=drv["letter"], font=("Segoe UI Semibold", 9), bg=PANEL_ALT)
            name.pack(side=tk.LEFT)
            info = tk.Label(row, text=f"{drv['free']:.1f} GB free", font=("Segoe UI", 8),
                            fg=MUTED, bg=PANEL_ALT)
            info.pack(side=tk.RIGHT)
            for w in (row, chk, dot_lbl, name, info):
                w.bind("<Button-1>", lambda _e, d=ltr: self.toggle_drive(d))
            self.drive_chips[ltr] = {"row": row, "chk": chk, "name": name, "bg": (row, chk, dot_lbl, name, info)}

        self._style_drive_chips()
        self.update_ring()

    def _style_drive_chips(self):
        for ltr, dc in self.drive_chips.items():
            sel = ltr in self.selected_drives
            bg = PANEL_ALT if sel else PANEL
            dc["row"].config(highlightbackground=ACCENT if sel else BORDER, highlightcolor=ACCENT)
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
    # Filters
    # -----------------------------------------------------------------------

    def _style_filter_chips(self):
        counts = {"All": len(self.items)}
        for grp in FILTERS[1:]:
            counts[grp] = sum(1 for i in self.items if i["group"] == grp)
        for name, fc in self.filter_chips.items():
            active = name == self.active_filter
            suffix = f"  {counts.get(name, 0)}" if self.has_scanned else ""
            fc["lbl"].config(
                text=name + suffix,
                bg="#0E3A45" if active else PANEL,
                fg=ACCENT if active else MUTED,
            )

    def set_filter(self, name: str):
        self.active_filter = name
        self._style_filter_chips()
        self._render_cards()

    # -----------------------------------------------------------------------
    # Scan
    # -----------------------------------------------------------------------

    def start_scan(self):
        if self.is_busy:
            return
        if not self.selected_drives:
            messagebox.showwarning("Select Drive", "Please select at least 1 drive to scan.")
            return

        self.is_busy = True
        self.start_scan_btn.config(state=tk.DISABLED, text="Scanning...")
        self.rescan_btn.config(state=tk.DISABLED)
        self.clean_btn.config(state=tk.DISABLED)
        self.warn_banner.pack_forget()
        self.progress.config(mode="indeterminate")
        self.progress.start(10)
        drives_copy = set(self.selected_drives)

        def worker():
            found = scan_system(
                progress_cb=lambda m: self.after(0, lambda msg=m: self.status_label.config(text=msg)),
                selected_drives=drives_copy,
            )
            self.after(0, lambda: self._on_scan_done(found, drives_copy))

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self, found: list[dict], scanned_drives: set[str]):
        self.progress.stop()
        self.items = found
        self.is_busy = False
        self.has_scanned = True
        self.start_scan_btn.config(state=tk.NORMAL, text="Scan")
        self.rescan_btn.config(state=tk.NORMAL)
        total = sum(i["size"] for i in self.items)
        self.status_label.config(
            text=f"Scan [{', '.join(sorted(scanned_drives))}] done: {len(self.items)} items ({format_size(total)})"
        )
        self._style_filter_chips()
        self._render_cards()
        self._update_selected_summary()

    # -----------------------------------------------------------------------
    # Result cards
    # -----------------------------------------------------------------------

    def _render_cards(self):
        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.card_widgets.clear()

        if not self.has_scanned:
            holder = tk.Frame(self.cards_frame, bg=BG, pady=70)
            holder.pack(fill=tk.X)
            tk.Label(holder, text="Ready when you are", font=("Segoe UI Semibold", 13),
                     fg=TEXT, bg=BG).pack()
            tk.Label(holder, text="Pick the drives on the left and press Scan.\nResults will appear here.",
                     font=("Segoe UI", 9), fg=MUTED, bg=BG, justify=tk.CENTER).pack(pady=(6, 0))
            return

        cat = self.active_filter
        filtered = [(i, it) for i, it in enumerate(self.items) if cat == "All" or it["group"] == cat]
        if not filtered:
            tk.Label(self.cards_frame, text="No items in this category.", font=("Segoe UI", 9),
                     fg=MUTED, bg=BG, pady=40).pack()
            return

        for idx, item in filtered:
            is_danger = item["risk"] == "danger"
            hot = is_danger and item["checked"]
            card_bg = DANGER_BG if hot else PANEL
            card = tk.Frame(
                self.cards_frame, bg=card_bg, padx=12, pady=7, cursor="hand2",
                highlightthickness=1, highlightbackground=DANGER_BORDER if hot else BORDER,
            )
            card.pack(fill=tk.X, pady=(0, 5))

            chk_img = (self.img_chk_danger if is_danger else self.img_chk_on) if item["checked"] else self.img_chk_off
            chk_lbl = tk.Label(card, image=chk_img, bg=card_bg)
            chk_lbl.pack(side=tk.LEFT, padx=(0, 10))

            info = tk.Frame(card, bg=card_bg)
            info.pack(side=tk.LEFT, fill=tk.X, expand=True)
            top_row = tk.Frame(info, bg=card_bg)
            top_row.pack(fill=tk.X)

            b_text, b_fg, b_bg = RISK_BADGE.get(item["risk"], ("INFO", MUTED, PANEL_ALT))
            badge = tk.Label(top_row, text=b_text, font=("Segoe UI Semibold", 7),
                             fg=b_fg, bg=b_bg, padx=6, pady=1)
            badge.pack(side=tk.LEFT, padx=(0, 7))
            name_lbl = tk.Label(top_row, text=item["name"], font=("Segoe UI Semibold", 9),
                                fg=TEXT, bg=card_bg, anchor="w")
            name_lbl.pack(side=tk.LEFT)

            desc_fg = "#FDA4AF" if is_danger else ("#FCD34D" if item["risk"] == "caution" else MUTED)
            desc_lbl = tk.Label(info, text=item["desc"], font=("Segoe UI", 8),
                                fg=desc_fg, bg=card_bg, anchor="w")
            desc_lbl.pack(fill=tk.X, pady=(1, 0))

            right = tk.Frame(card, bg=card_bg)
            right.pack(side=tk.RIGHT, padx=(8, 0))
            sz_color = RED if item["size"] >= 2 * 1024**3 else (AMBER if item["size"] >= 500 * 1024**2 else TEXT)
            sz_lbl = tk.Label(right, text=format_size(item["size"]), font=("Segoe UI Semibold", 9),
                              fg=sz_color, bg=card_bg)
            sz_lbl.pack(side=tk.LEFT, padx=(0, 10))
            if not item.get("is_recycle_bin"):
                tk.Button(
                    right, image=self.img_folder, bg=PANEL_ALT, activebackground=BORDER,
                    relief=tk.FLAT, bd=0, padx=6, pady=4, cursor="hand2",
                    command=lambda p=item["path"]: self._open_path(p),
                ).pack(side=tk.RIGHT)

            clickable = (card, chk_lbl, info, top_row, badge, name_lbl, desc_lbl, right, sz_lbl)
            for w in clickable:
                w.bind("<Button-1>", lambda _e, i=idx: self._toggle_item(i))
            self.card_widgets.append({"idx": idx, "card": card, "chk": chk_lbl, "bg_targets": clickable})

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
        self.selected_label.config(text=f"{format_size(sel_bytes)} selected ({len(sel)})")
        self.clean_btn.config(
            state=tk.NORMAL if sel else tk.DISABLED,
            bg=RED if sel else "#262B38",
            fg=TEXT if sel else "#64748B",
        )
        if danger_count > 0:
            self.warn_label.config(
                text=f"WARNING: {danger_count} HIGH RISK item(s) selected (large app/data folders)!"
            )
            if not self.warn_banner.winfo_ismapped():
                self.warn_banner.pack(fill=tk.X, pady=(0, 6), before=self.list_wrap)
        else:
            self.warn_banner.pack_forget()

    def select_safe(self):
        if not self.has_scanned:
            return
        for item in self.items:
            item["checked"] = item["risk"] == "safe"
        self._refresh_visible_checks()

    def deselect_all(self):
        if not self.has_scanned:
            return
        for item in self.items:
            item["checked"] = False
        self._refresh_visible_checks()

    def _refresh_visible_checks(self):
        badge_bgs = {GREEN, AMBER, RED, "#06281D", "#3A2705", "#4C0519"}
        for cw in self.card_widgets:
            item = self.items[cw["idx"]]
            checked = item["checked"]
            is_danger = item["risk"] == "danger"
            new_bg = DANGER_BG if (is_danger and checked) else PANEL
            cw["card"].config(highlightbackground=DANGER_BORDER if (is_danger and checked) else BORDER)
            for w in cw["bg_targets"]:
                if w.cget("bg") not in badge_bgs:
                    w.config(bg=new_bg)
            cw["chk"].config(
                image=(self.img_chk_danger if is_danger else self.img_chk_on) if checked else self.img_chk_off
            )
        self._update_selected_summary()

    # -----------------------------------------------------------------------
    # Clean
    # -----------------------------------------------------------------------

    def start_clean(self):
        if self.is_busy:
            return
        targets = [i for i in self.items if i["checked"]]
        if not targets:
            return

        total_bytes = sum(i["size"] for i in targets)
        danger_items = [i["name"] for i in targets if i["risk"] == "danger"]
        mode_text = "moved to Recycle Bin (recoverable)" if self.recycle_enabled else "PERMANENTLY DELETED"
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
        self.start_scan_btn.config(state=tk.DISABLED)
        self.rescan_btn.config(state=tk.DISABLED)
        self.clean_btn.config(state=tk.DISABLED)
        self.progress.config(mode="determinate", maximum=len(targets), value=0)
        to_recycle = self.recycle_enabled

        def worker():
            freed = 0
            logs = []
            for step, item in enumerate(targets, 1):
                self.after(
                    0,
                    lambda n=item["name"], s=step: (
                        self.status_label.config(text=f"Cleaning: {n}..."),
                        self.progress.config(value=s),
                    ),
                )
                if item.get("is_recycle_bin"):
                    ok, msg = empty_recycle_bin()
                elif item["keep_folder"]:
                    ok, msg = clear_folder_contents(item["path"], to_recycle)
                else:
                    ok, msg = (
                        move_to_recycle_bin(item["path"]) if to_recycle else delete_permanently(item["path"])
                    )
                if ok:
                    freed += item["size"]
                logs.append(f"{'✓' if ok else '✗'} {item['name']}: {msg}")
            self.after(0, lambda: self._on_clean_done(freed, logs))

        threading.Thread(target=worker, daemon=True).start()

    def _on_clean_done(self, freed: int, logs: list[str]):
        self.is_busy = False
        self.start_scan_btn.config(state=tk.NORMAL)
        self.rescan_btn.config(state=tk.NORMAL)
        self.refresh_drives(init_select_all=False)
        self.status_label.config(text=f"Done! Freed {format_size(freed)}")
        summary = "\n".join(logs[:18])
        if len(logs) > 18:
            summary += f"\n... and {len(logs) - 18} more items."
        messagebox.showinfo(
            "Cleanup Complete",
            f"Cleanup finished!\nSpace freed: {format_size(freed)}\n\n{summary}",
        )
        self.start_scan()


if __name__ == "__main__":
    app = SmartCleanApp()
    app.mainloop()
