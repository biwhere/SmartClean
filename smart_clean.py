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
from PIL import Image, ImageTk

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
# Premium Launcher-Style Dark UI (English)
# ---------------------------------------------------------------------------

SIDEBAR_BG = "#0C0E13"
MAIN_BG = "#10131A"
CARD_BG = "#161A23"
CARD_ALT = "#1D222E"
BORDER = "#242A38"
DANGER_BG = "#2A121B"
DANGER_BORDER = "#881337"

BLUE = "#0EA5E9"
BLUE_HOVER = "#38BDF8"
GREEN = "#22C55E"
AMBER = "#F59E0B"
RED = "#F43F5E"
TEXT = "#F1F5F9"
MUTED = "#8B95A5"

RISK_BADGE = {
    "safe": ("SAFE", GREEN, "#052E16"),
    "caution": ("CHECK FIRST", AMBER, "#422006"),
    "danger": ("HIGH RISK", RED, "#4C0519"),
}


class SmartCleanApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SmartClean")
        self.geometry("920x580")
        self.minsize(780, 500)
        self.configure(bg=MAIN_BG)

        self._load_assets()
        enable_dark_titlebar(self)
        try:
            self.iconbitmap(str(resource_path("assets/app.ico")))
        except Exception:
            pass

        self.items: list[dict] = []
        self.selected_drives: set[str] = set()
        self.drive_cards: dict[str, dict] = {}
        self.active_nav = "Home"
        self.recycle_enabled = True
        self.is_busy = False
        self.has_scanned = False
        self.card_widgets: list[dict] = []

        self._configure_styles()
        self._build_layout()
        self.refresh_drives(init_select_all=True)
        self.show_nav("Home")

    def _load_assets(self):
        def load_png(name: str):
            p = resource_path(f"assets/{name}")
            return ImageTk.PhotoImage(Image.open(p))

        self.img_logo = load_png("logo.png")
        self.img_hero = load_png("hero_bg.png")
        self.img_chk_on = load_png("chk_on.png")
        self.img_chk_off = load_png("chk_off.png")
        self.img_chk_danger = load_png("chk_danger.png")
        self.img_folder = load_png("folder.png")
        self.img_dot_green = load_png("dot_green.png")
        self.img_dot_amber = load_png("dot_amber.png")
        self.img_dot_red = load_png("dot_red.png")
        self.img_dot_blue = load_png("dot_blue.png")

    def _configure_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Slim.Horizontal.TProgressbar",
            troughcolor=CARD_BG,
            background=BLUE,
            borderwidth=0,
            thickness=3,
        )

    def _build_layout(self):
        # Left Sidebar
        self.sidebar = tk.Frame(self, bg=SIDEBAR_BG, width=215)
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)

        tk.Frame(self, bg=BORDER, width=1).pack(side=tk.LEFT, fill=tk.Y)

        # Brand Header
        brand = tk.Frame(self.sidebar, bg=SIDEBAR_BG, padx=16, pady=16)
        brand.pack(fill=tk.X)
        tk.Label(brand, image=self.img_logo, bg=SIDEBAR_BG).pack(side=tk.LEFT)
        brand_txt = tk.Frame(brand, bg=SIDEBAR_BG, padx=10)
        brand_txt.pack(side=tk.LEFT)
        tk.Label(
            brand_txt, text="SmartClean", font=("Segoe UI Semibold", 11), fg=TEXT, bg=SIDEBAR_BG
        ).pack(anchor="w")
        tk.Label(
            brand_txt, text="v2.1 • Storage Tool", font=("Segoe UI", 8), fg=MUTED, bg=SIDEBAR_BG
        ).pack(anchor="w")

        self.nav_buttons: dict[str, dict] = {}

        self._add_sidebar_section("GENERAL")
        self._add_nav_item("Home", "Home")

        self._add_sidebar_section("SCAN RESULTS")
        for key, label in [
            ("All", "All Items"),
            ("Safe", "Safe to Clean"),
            ("Dev Cache", "Dev Cache"),
            ("Downloads", "Downloads"),
            ("AppData", "AppData"),
            ("Other Drives", "Other Drives"),
        ]:
            self._add_nav_item(key, label)

        # Bottom Sidebar Controls
        sb_bot = tk.Frame(self.sidebar, bg=SIDEBAR_BG, padx=14, pady=14)
        sb_bot.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(sb_bot, bg=BORDER, height=1).pack(fill=tk.X, pady=(0, 10))

        rb_row = tk.Frame(sb_bot, bg=SIDEBAR_BG, cursor="hand2")
        rb_row.pack(fill=tk.X, pady=(0, 10))
        self.rb_chk_lbl = tk.Label(rb_row, image=self.img_chk_on, bg=SIDEBAR_BG)
        self.rb_chk_lbl.pack(side=tk.LEFT, padx=(0, 8))
        rb_txt = tk.Label(
            rb_row, text="Move to Recycle Bin", font=("Segoe UI", 8), fg=TEXT, bg=SIDEBAR_BG
        )
        rb_txt.pack(side=tk.LEFT)
        for w in (rb_row, self.rb_chk_lbl, rb_txt):
            w.bind("<Button-1>", self._toggle_recycle)

        btn_row = tk.Frame(sb_bot, bg=SIDEBAR_BG)
        btn_row.pack(fill=tk.X)
        tk.Button(
            btn_row,
            text="Select Safe",
            font=("Segoe UI Semibold", 8),
            bg=CARD_BG,
            fg=GREEN,
            activebackground=CARD_ALT,
            activeforeground=GREEN,
            relief=tk.FLAT,
            padx=8,
            pady=5,
            cursor="hand2",
            command=self.select_safe,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        tk.Button(
            btn_row,
            text="Clear All",
            font=("Segoe UI", 8),
            bg=CARD_BG,
            fg=MUTED,
            activebackground=CARD_ALT,
            activeforeground=TEXT,
            relief=tk.FLAT,
            padx=8,
            pady=5,
            cursor="hand2",
            command=self.deselect_all,
        ).pack(side=tk.RIGHT, fill=tk.X, expand=True)

        # Main Area
        self.main_area = tk.Frame(self, bg=MAIN_BG)
        self.main_area.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._build_home_view()
        self._build_results_view()

        # Bottom Status + Clean Bar
        self.progress = ttk.Progressbar(
            self.main_area, style="Slim.Horizontal.TProgressbar", mode="indeterminate"
        )
        self.progress.pack(fill=tk.X, side=tk.BOTTOM, padx=22)

        bottom = tk.Frame(self.main_area, bg=SIDEBAR_BG, padx=22, pady=12)
        bottom.pack(fill=tk.X, side=tk.BOTTOM)

        self.status_label = tk.Label(
            bottom,
            text="Ready. Choose target drives on Home, then click Start Scan.",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=SIDEBAR_BG,
            anchor="w",
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.selected_label = tk.Label(
            bottom,
            text="0 B (0)",
            font=("Segoe UI Semibold", 9),
            fg=TEXT,
            bg=SIDEBAR_BG,
            padx=12,
        )
        self.selected_label.pack(side=tk.LEFT)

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
            padx=18,
            pady=7,
            cursor="hand2",
            state=tk.DISABLED,
            command=self.start_clean,
        )
        self.clean_btn.pack(side=tk.RIGHT)

    def _toggle_recycle(self, _event=None):
        self.recycle_enabled = not self.recycle_enabled
        self.rb_chk_lbl.config(
            image=self.img_chk_on if self.recycle_enabled else self.img_chk_off
        )

    def _add_sidebar_section(self, title: str):
        tk.Label(
            self.sidebar,
            text=title,
            font=("Segoe UI Semibold", 7),
            fg="#5B6475",
            bg=SIDEBAR_BG,
            anchor="w",
            padx=16,
            pady=6,
        ).pack(fill=tk.X, pady=(6, 0))

    def _add_nav_item(self, key: str, label: str):
        row = tk.Frame(self.sidebar, bg=SIDEBAR_BG, padx=10, pady=2)
        row.pack(fill=tk.X)

        inner = tk.Frame(row, bg=SIDEBAR_BG, padx=10, pady=6, cursor="hand2")
        inner.pack(fill=tk.X)

        dot_img = (
            self.img_dot_blue
            if key in ("Home", "All")
            else (
                self.img_dot_green
                if key == "Safe"
                else (self.img_dot_red if key == "AppData" else self.img_dot_amber)
            )
        )

        dot = tk.Label(inner, image=dot_img, bg=SIDEBAR_BG)
        dot.pack(side=tk.LEFT, padx=(0, 8))

        lbl = tk.Label(
            inner, text=label, font=("Segoe UI", 9), fg=MUTED, bg=SIDEBAR_BG, anchor="w"
        )
        lbl.pack(side=tk.LEFT)

        cnt = tk.Label(
            inner, text="", font=("Segoe UI Semibold", 7), fg=MUTED, bg=SIDEBAR_BG, padx=4
        )
        cnt.pack(side=tk.RIGHT)

        for w in (inner, dot, lbl, cnt):
            w.bind("<Button-1>", lambda _e, k=key: self.show_nav(k))

        self.nav_buttons[key] = {"inner": inner, "dot": dot, "lbl": lbl, "cnt": cnt}

    def _style_nav(self):
        for key, nw in self.nav_buttons.items():
            active = key == self.active_nav
            bg = CARD_ALT if active else SIDEBAR_BG
            fg = TEXT if active else MUTED
            nw["inner"].config(bg=bg)
            nw["dot"].config(bg=bg)
            nw["lbl"].config(bg=bg, fg=fg, font=("Segoe UI Semibold" if active else "Segoe UI", 9))
            nw["cnt"].config(bg=bg)

    def _update_nav_counts(self):
        counts = {"All": len(self.items)}
        for grp in ("Safe", "Dev Cache", "Downloads", "AppData", "Other Drives"):
            counts[grp] = sum(1 for i in self.items if i["group"] == grp)
        for key, nw in self.nav_buttons.items():
            if key == "Home":
                continue
            val = counts.get(key, 0)
            nw["cnt"].config(text=str(val) if self.has_scanned else "")

    def show_nav(self, key: str):
        self.active_nav = key
        self._style_nav()
        if key == "Home":
            self.results_view.pack_forget()
            self.home_view.pack(fill=tk.BOTH, expand=True)
        else:
            self.home_view.pack_forget()
            self.results_view.pack(fill=tk.BOTH, expand=True)
            self._render_cards()

    # -----------------------------------------------------------------------
    # Home View with Custom Hero Banner
    # -----------------------------------------------------------------------

    def _build_home_view(self):
        self.home_view = tk.Frame(self.main_area, bg=MAIN_BG, padx=24, pady=20)

        hero_canvas = tk.Canvas(
            self.home_view, width=656, height=136, bg=MAIN_BG, highlightthickness=0, bd=0
        )
        hero_canvas.pack(fill=tk.X, pady=(0, 16))
        hero_canvas.create_image(0, 0, anchor="nw", image=self.img_hero)
        hero_canvas.create_text(
            24, 34, anchor="nw", text="Quick Scan", font=("Segoe UI Semibold", 18), fill=TEXT
        )
        hero_canvas.create_text(
            24,
            70,
            anchor="nw",
            text="Select the drives you want to inspect below, then click Start Scan.\nNothing will be deleted until you review and choose the items.",
            font=("Segoe UI", 9),
            fill=MUTED,
        )

        self.start_scan_btn = tk.Button(
            hero_canvas,
            text="Start Scan",
            font=("Segoe UI Semibold", 10),
            bg=BLUE,
            fg="#FFFFFF",
            activebackground=BLUE_HOVER,
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            bd=0,
            padx=22,
            pady=9,
            cursor="hand2",
            command=self.start_scan,
        )
        hero_canvas.create_window(632, 68, anchor="e", window=self.start_scan_btn)

        # Two-Column Cards Row
        cols = tk.Frame(self.home_view, bg=MAIN_BG)
        cols.pack(fill=tk.BOTH, expand=True)

        # Left Card: Drive Selector
        left_col = tk.Frame(cols, bg=MAIN_BG)
        left_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))

        left_hdr = tk.Frame(left_col, bg=MAIN_BG)
        left_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            left_hdr, text="Select Target Drives", font=("Segoe UI Semibold", 11), fg=TEXT, bg=MAIN_BG
        ).pack(side=tk.LEFT)
        tk.Button(
            left_hdr,
            text="Select All",
            font=("Segoe UI", 8),
            bg=CARD_BG,
            fg=BLUE,
            activebackground=CARD_ALT,
            activeforeground=TEXT,
            relief=tk.FLAT,
            padx=8,
            pady=2,
            cursor="hand2",
            command=self.select_all_drives,
        ).pack(side=tk.RIGHT)

        self.drives_box = tk.Frame(
            left_col, bg=CARD_BG, padx=14, pady=12, highlightthickness=1, highlightbackground=BORDER
        )
        self.drives_box.pack(fill=tk.BOTH, expand=True)

        # Right Card: Safety Guide
        right_col = tk.Frame(cols, bg=MAIN_BG)
        right_col.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(10, 0))

        tk.Label(
            right_col,
            text="Safety Guide",
            font=("Segoe UI Semibold", 11),
            fg=TEXT,
            bg=MAIN_BG,
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))

        guide_box = tk.Frame(
            right_col, bg=CARD_BG, padx=14, pady=12, highlightthickness=1, highlightbackground=BORDER
        )
        guide_box.pack(fill=tk.BOTH, expand=True)

        tips = [
            (self.img_dot_green, "SAFE — Temp, Shader Cache, CrashDumps, and Recycle Bin are safe to remove."),
            (self.img_dot_amber, "CHECK FIRST — Large files in Downloads & other drives (ISOs, installers, videos)."),
            (self.img_dot_red, "HIGH RISK — Large AppData & app folders. May contain logins or save data!"),
            (self.img_dot_blue, "Recycle Bin mode is enabled by default so deleted items can be restored."),
        ]
        for icon_img, text in tips:
            r = tk.Frame(guide_box, bg=CARD_BG, pady=6)
            r.pack(fill=tk.X)
            tk.Label(r, image=icon_img, bg=CARD_BG).pack(side=tk.LEFT, anchor="n", pady=3)
            tk.Label(
                r,
                text=text,
                font=("Segoe UI", 8),
                fg=MUTED,
                bg=CARD_BG,
                wraplength=280,
                justify=tk.LEFT,
                anchor="w",
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))

    def refresh_drives(self, init_select_all: bool = False):
        for w in self.drives_box.winfo_children():
            w.destroy()
        self.drive_cards.clear()
        drives = get_drives_info()
        if init_select_all:
            self.selected_drives = {d["letter"].upper() for d in drives}

        for drv in drives:
            ltr = drv["letter"].upper()
            is_sel = ltr in self.selected_drives
            row_bg = CARD_ALT if is_sel else MAIN_BG
            row_border = BLUE if is_sel else BORDER

            card = tk.Frame(
                self.drives_box,
                bg=row_bg,
                padx=12,
                pady=8,
                highlightthickness=1,
                highlightbackground=row_border,
                cursor="hand2",
            )
            card.pack(fill=tk.X, pady=(0, 8))

            dot_img = (
                self.img_dot_red
                if drv["free"] < 15
                else (self.img_dot_amber if drv["free"] < 30 else self.img_dot_green)
            )
            dot_col = RED if drv["free"] < 15 else (AMBER if drv["free"] < 30 else GREEN)

            top = tk.Frame(card, bg=row_bg)
            top.pack(fill=tk.X)

            chk = tk.Label(
                top,
                image=self.img_chk_on if is_sel else self.img_chk_off,
                bg=row_bg,
            )
            chk.pack(side=tk.LEFT, padx=(0, 8))

            dot = tk.Label(top, image=dot_img, bg=row_bg)
            dot.pack(side=tk.LEFT, padx=(0, 6))

            title = tk.Label(
                top,
                text=f"Drive {drv['letter']}",
                font=("Segoe UI Semibold", 9),
                fg=TEXT if is_sel else MUTED,
                bg=row_bg,
            )
            title.pack(side=tk.LEFT)

            free_lbl = tk.Label(
                top,
                text=f"{drv['free']:.1f} GB free  ({drv['used']:.0f}/{drv['total']:.0f} GB)",
                font=("Segoe UI", 8),
                fg=dot_col,
                bg=row_bg,
            )
            free_lbl.pack(side=tk.RIGHT)

            clickable = (card, top, chk, dot, title, free_lbl)
            for w in clickable:
                w.bind("<Button-1>", lambda _e, d=ltr: self.toggle_drive(d))

            self.drive_cards[ltr] = {
                "card": card,
                "chk": chk,
                "title": title,
                "bg_targets": clickable,
            }

    def toggle_drive(self, letter: str):
        if self.is_busy:
            return
        if letter in self.selected_drives:
            self.selected_drives.remove(letter)
        else:
            self.selected_drives.add(letter)
        self._style_drive_cards()

    def select_all_drives(self):
        if self.is_busy:
            return
        self.selected_drives = set(self.drive_cards.keys())
        self._style_drive_cards()

    def _style_drive_cards(self):
        for ltr, dw in self.drive_cards.items():
            is_sel = ltr in self.selected_drives
            bg = CARD_ALT if is_sel else MAIN_BG
            dw["card"].config(highlightbackground=BLUE if is_sel else BORDER)
            for w in dw["bg_targets"]:
                w.config(bg=bg)
            dw["chk"].config(image=self.img_chk_on if is_sel else self.img_chk_off)
            dw["title"].config(fg=TEXT if is_sel else MUTED)

    # -----------------------------------------------------------------------
    # Results View
    # -----------------------------------------------------------------------

    def _build_results_view(self):
        self.results_view = tk.Frame(self.main_area, bg=MAIN_BG, padx=22, pady=14)

        top = tk.Frame(self.results_view, bg=MAIN_BG)
        top.pack(fill=tk.X, pady=(0, 8))

        self.res_title = tk.Label(
            top, text="Scan Results", font=("Segoe UI Semibold", 13), fg=TEXT, bg=MAIN_BG
        )
        self.res_title.pack(side=tk.LEFT)

        self.rescan_btn = tk.Button(
            top,
            text="Rescan",
            font=("Segoe UI Semibold", 8),
            bg=CARD_BG,
            fg=BLUE,
            activebackground=CARD_ALT,
            activeforeground=TEXT,
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            command=self.start_scan,
        )
        self.rescan_btn.pack(side=tk.RIGHT)

        self.warn_banner = tk.Frame(
            self.results_view,
            bg=DANGER_BG,
            padx=10,
            pady=6,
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

        list_wrap = tk.Frame(self.results_view, bg=MAIN_BG)
        list_wrap.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(list_wrap, bg=MAIN_BG, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(
            list_wrap, orient="vertical", command=self.canvas.yview
        )
        self.cards_frame = tk.Frame(self.canvas, bg=MAIN_BG)
        self.cards_window = self.canvas.create_window(
            (0, 0), window=self.cards_frame, anchor="nw"
        )
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))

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
        if self.active_nav != "Home":
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def start_scan(self):
        if self.is_busy:
            return
        if not self.selected_drives:
            messagebox.showwarning("Select Drive", "Please select at least 1 drive on Home first.")
            self.show_nav("Home")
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
                progress_cb=lambda m: self.after(
                    0, lambda msg=m: self.status_label.config(text=msg)
                ),
                selected_drives=drives_copy,
            )
            self.after(0, lambda: self._on_scan_done(found, drives_copy))

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self, found: list[dict], scanned_drives: set[str]):
        self.progress.stop()
        self.items = found
        self.is_busy = False
        self.has_scanned = True
        self.start_scan_btn.config(state=tk.NORMAL, text="Start Scan")
        self.rescan_btn.config(state=tk.NORMAL)
        self._update_nav_counts()

        total_found = sum(i["size"] for i in self.items)
        drv_list = ", ".join(sorted(scanned_drives))
        self.status_label.config(
            text=f"Scan [{drv_list}] complete: {len(self.items)} items ({format_size(total_found)})"
        )
        self.show_nav("All")
        self._update_selected_summary()

    def _render_cards(self):
        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.card_widgets.clear()

        if not self.has_scanned:
            tk.Label(
                self.cards_frame,
                text="No scan results yet. Select drives on Home and click Start Scan.",
                font=("Segoe UI", 9),
                fg=MUTED,
                bg=MAIN_BG,
                pady=40,
            ).pack()
            return

        cat = self.active_nav
        self.res_title.config(text="All Scan Results" if cat == "All" else f"Category: {cat}")

        filtered = [
            (idx, item)
            for idx, item in enumerate(self.items)
            if cat == "All" or item["group"] == cat
        ]

        if not filtered:
            tk.Label(
                self.cards_frame,
                text="No items found in this category.",
                font=("Segoe UI", 9),
                fg=MUTED,
                bg=MAIN_BG,
                pady=30,
            ).pack()
            return

        for idx, item in filtered:
            is_danger = item["risk"] == "danger"
            card_bg = DANGER_BG if (is_danger and item["checked"]) else CARD_BG
            card_border = DANGER_BORDER if (is_danger and item["checked"]) else BORDER

            card = tk.Frame(
                self.cards_frame,
                bg=card_bg,
                padx=12,
                pady=7,
                highlightthickness=1,
                highlightbackground=card_border,
                cursor="hand2",
            )
            card.pack(fill=tk.X, pady=(0, 5))

            chk_img = (
                (self.img_chk_danger if is_danger else self.img_chk_on)
                if item["checked"]
                else self.img_chk_off
            )
            chk_lbl = tk.Label(card, image=chk_img, bg=card_bg)
            chk_lbl.pack(side=tk.LEFT, padx=(0, 10))

            info = tk.Frame(card, bg=card_bg)
            info.pack(side=tk.LEFT, fill=tk.X, expand=True)

            top_row = tk.Frame(info, bg=card_bg)
            top_row.pack(fill=tk.X)

            b_text, b_fg, b_bg = RISK_BADGE.get(item["risk"], ("INFO", MUTED, CARD_ALT))
            badge = tk.Label(
                top_row,
                text=b_text,
                font=("Segoe UI Semibold", 7),
                fg=b_fg,
                bg=b_bg,
                padx=6,
                pady=1,
            )
            badge.pack(side=tk.LEFT, padx=(0, 7))

            name_lbl = tk.Label(
                top_row,
                text=item["name"],
                font=("Segoe UI Semibold", 9),
                fg=TEXT,
                bg=card_bg,
                anchor="w",
            )
            name_lbl.pack(side=tk.LEFT, fill=tk.X)

            desc_fg = "#FDA4AF" if is_danger else ("#FCD34D" if item["risk"] == "caution" else MUTED)
            desc_lbl = tk.Label(
                info,
                text=item["desc"],
                font=("Segoe UI", 8),
                fg=desc_fg,
                bg=card_bg,
                anchor="w",
            )
            desc_lbl.pack(fill=tk.X, pady=(1, 0))

            right = tk.Frame(card, bg=card_bg)
            right.pack(side=tk.RIGHT, padx=(8, 0))

            sz_color = RED if item["size"] >= 2 * 1024**3 else (AMBER if item["size"] >= 500 * 1024**2 else TEXT)
            sz_lbl = tk.Label(
                right,
                text=format_size(item["size"]),
                font=("Segoe UI Semibold", 9),
                fg=sz_color,
                bg=card_bg,
            )
            sz_lbl.pack(side=tk.LEFT, padx=(0, 10))

            if not item.get("is_recycle_bin"):
                open_btn = tk.Button(
                    right,
                    image=self.img_folder,
                    bg=CARD_ALT,
                    activebackground=BORDER,
                    relief=tk.FLAT,
                    bd=0,
                    padx=6,
                    pady=4,
                    cursor="hand2",
                    command=lambda p=item["path"]: self._open_path(p),
                )
                open_btn.pack(side=tk.RIGHT)

            clickable = (card, chk_lbl, info, top_row, badge, name_lbl, desc_lbl, right, sz_lbl)
            for widget in clickable:
                widget.bind("<Button-1>", lambda _e, i=idx: self._toggle_item(i))

            self.card_widgets.append(
                {
                    "idx": idx,
                    "card": card,
                    "chk": chk_lbl,
                    "bg_targets": clickable,
                }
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
        sel_count = len(sel)
        danger_count = sum(1 for i in sel if i["risk"] == "danger")

        self.selected_label.config(text=f"{format_size(sel_bytes)} ({sel_count})")
        self.clean_btn.config(
            state=tk.NORMAL if sel_count > 0 else tk.DISABLED,
            bg=RED if sel_count > 0 else "#262B38",
            fg=TEXT if sel_count > 0 else "#64748B",
        )

        if danger_count > 0:
            self.warn_label.config(
                text=f"WARNING: {danger_count} HIGH RISK item(s) selected (large app/data folders)!"
            )
            if not self.warn_banner.winfo_ismapped() and self.active_nav != "Home":
                self.warn_banner.pack(
                    fill=tk.X,
                    pady=(0, 6),
                    before=self.canvas.master,
                )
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
        for cw in self.card_widgets:
            item = self.items[cw["idx"]]
            checked = item["checked"]
            is_danger = item["risk"] == "danger"
            new_bg = DANGER_BG if (is_danger and checked) else CARD_BG
            new_border = DANGER_BORDER if (is_danger and checked) else BORDER

            cw["card"].config(highlightbackground=new_border)
            for w in cw["bg_targets"]:
                if w.cget("bg") not in (GREEN, AMBER, RED, "#052E16", "#422006", "#4C0519"):
                    w.config(bg=new_bg)
            chk_img = (
                (self.img_chk_danger if is_danger else self.img_chk_on)
                if checked
                else self.img_chk_off
            )
            cw["chk"].config(image=chk_img)
        self._update_selected_summary()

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
                        move_to_recycle_bin(item["path"])
                        if to_recycle
                        else delete_permanently(item["path"])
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
