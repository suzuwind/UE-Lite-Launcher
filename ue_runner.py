"""Monitor enumeration, UE command-line builder, and process launcher."""

from __future__ import annotations

import ctypes
import gc
import shlex
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from ue_scanner import UEEngine, UEProject


_K32 = None
_PSAPI = None


def trim_process_memory() -> None:
    """Release unreachable Python objects and trim cold pages from Windows working set."""
    global _K32, _PSAPI
    gc.collect()
    try:
        if _K32 is None:
            _K32 = ctypes.WinDLL("kernel32")
            _K32.GetCurrentProcess.restype = ctypes.c_void_p
        if _PSAPI is None:
            _PSAPI = ctypes.WinDLL("psapi")
            _PSAPI.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
            _PSAPI.EmptyWorkingSet.restype = ctypes.c_int
        handle = _K32.GetCurrentProcess()
        if handle:
            _PSAPI.EmptyWorkingSet(handle)
    except Exception:
        pass


@dataclass(slots=True)
class MonitorInfo:
    index: int
    name: str
    left: int
    top: int
    width: int
    height: int
    is_primary: bool

    @property
    def label(self) -> str:
        primary_tag = " [主屏]" if self.is_primary else ""
        return f"显示器 {self.index + 1}{primary_tag} ({self.width}×{self.height})"


def get_monitors() -> List[MonitorInfo]:
    """Enumerate active Windows displays using Win32 API with safe fallback."""
    monitors: List[MonitorInfo] = []
    try:
        user32 = ctypes.windll.user32

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_ulong),
                ("rcMonitor", RECT),
                ("rcWork", RECT),
                ("dwFlags", ctypes.c_ulong),
                ("szDevice", ctypes.c_wchar * 32),
            ]

        MONITORINFOF_PRIMARY = 1
        MonitorEnumProc = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(RECT),
            ctypes.c_longlong,
        )

        def _callback(hMonitor, hdcMonitor, lprcMonitor, dwData):
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(ctypes.c_void_p(hMonitor), ctypes.byref(info)):
                r = info.rcMonitor
                idx = len(monitors)
                monitors.append(
                    MonitorInfo(
                        index=idx,
                        name=info.szDevice,
                        left=r.left,
                        top=r.top,
                        width=max(1, r.right - r.left),
                        height=max(1, r.bottom - r.top),
                        is_primary=bool(info.dwFlags & MONITORINFOF_PRIMARY),
                    )
                )
            return 1

        cb = MonitorEnumProc(_callback)
        user32.EnumDisplayMonitors(0, 0, cb, 0)
    except Exception:
        pass

    if not monitors:
        monitors.append(
            MonitorInfo(
                index=0,
                name="DISPLAY1",
                left=0,
                top=0,
                width=1920,
                height=1080,
                is_primary=True,
            )
        )
    # Put primary monitor first while keeping stable ordering
    monitors.sort(key=lambda m: (not m.is_primary, m.index))
    for i, m in enumerate(monitors):
        m.index = i
    return monitors


@dataclass(slots=True)
class LaunchOptions:
    launch_target: str = "editor"  # "editor" | "game"
    window_mode: str = "windowed"  # "windowed" | "borderless" | "fullscreen"
    width: int = 1280
    height: int = 720
    monitor_index: int = 0
    mouse_free: bool = True
    extra_args: str = ""


def parse_resolution(res_str: str, custom_w: int = 1280, custom_h: int = 720, monitor: MonitorInfo | None = None) -> Tuple[int, int]:
    """Parse resolution string such as '1280x720', '桌面分辨率', or fallback to custom_w x custom_h."""
    cleaned = res_str.strip().lower()
    if "桌面" in cleaned or "native" in cleaned:
        if monitor is not None:
            return monitor.width, monitor.height
        return 1920, 1080
    if "x" in cleaned or "×" in cleaned:
        sep = "×" if "×" in cleaned else "x"
        parts = cleaned.split(sep, 1)
        try:
            w = max(640, int("".join(ch for ch in parts[0] if ch.isdigit())))
            h = max(360, int("".join(ch for ch in parts[1].split()[0] if ch.isdigit())))
            return w, h
        except ValueError:
            pass
    return max(640, custom_w), max(360, custom_h)


def build_launch_command(
    engine: UEEngine,
    project: UEProject,
    options: LaunchOptions,
    monitors: List[MonitorInfo] | None = None,
) -> List[str]:
    """Build the exact UnrealEditor.exe argument list."""
    if not engine.editor_exe:
        raise ValueError(f"引擎可执行文件不存在: {engine.root_path}")

    cmd: List[str] = [engine.editor_exe, project.uproject_path]

    if options.launch_target == "game":
        cmd.append("-game")

    mon_list = monitors or get_monitors()
    mon = mon_list[options.monitor_index] if 0 <= options.monitor_index < len(mon_list) else mon_list[0]
    w = max(640, int(options.width))
    h = max(360, int(options.height))

    if options.window_mode == "fullscreen":
        cmd.extend(["-fullscreen", f"-ResX={w}", f"-ResY={h}"])
        if mon.left != 0 or mon.top != 0:
            cmd.extend([f"-WinX={mon.left}", f"-WinY={mon.top}"])
    elif options.window_mode == "borderless":
        cmd.extend(["-windowed", "-borderless", f"-ResX={w}", f"-ResY={h}"])
        cmd.extend([f"-WinX={mon.left}", f"-WinY={mon.top}"])
    else:
        # Default windowed mode, centered on chosen monitor
        win_x = mon.left + max(0, (mon.width - w) // 2)
        win_y = mon.top + max(0, (mon.height - h) // 2)
        cmd.extend(["-windowed", f"-ResX={w}", f"-ResY={h}", f"-WinX={win_x}", f"-WinY={win_y}"])

    # Launch without loading mouse into viewport; click frame to capture & lock inside window (custom key releases)
    if options.mouse_free:
        cmd.extend([
            "-ini:Input:[/Script/Engine.InputSettings]:bCaptureMouseOnLaunch=False",
            "-ini:Input:[/Script/Engine.InputSettings]:DefaultViewportMouseCaptureMode=CapturePermanently_IncludingInitialMouseDown",
            "-ini:Input:[/Script/Engine.InputSettings]:DefaultViewportMouseLockMode=LockOnCapture",
        ])

    if options.launch_target == "editor":
        cmd.extend([
            f"-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorPlaySettings]:StandaloneWindowWidth={w}",
            f"-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorPlaySettings]:StandaloneWindowHeight={h}",
        ])

    if options.extra_args.strip():
        try:
            extra = shlex.split(options.extra_args.strip(), posix=False)
        except ValueError:
            extra = options.extra_args.strip().split()
        cmd.extend(extra)

    return cmd


def format_command_preview(cmd: List[str]) -> str:
    """Format command list for readable UI preview."""
    return subprocess.list2cmdline(cmd)


def launch_ue_process(
    cmd: List[str],
    working_dir: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.Popen:
    """Launch UnrealEditor.exe detached from the launcher."""
    creation_flags = 0
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        creation_flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(
        cmd,
        cwd=working_dir or None,
        env=env,
        creationflags=creation_flags,
        close_fds=True,
    )


# ------------------------------------------------------------------
# Custom Hotkey -> Release / Summon Mouse Out of UE Window
# ------------------------------------------------------------------

HOTKEY_PRESETS: Tuple[str, ...] = (
    "F8",
    "F1",
    "F2",
    "F9",
    "F10",
    "Alt+M",
    "Alt+X",
    "Ctrl+M",
    "Tab",
    "~",
)

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012

_NAMED_VK: dict[str, int] = {
    "BACKSPACE": 0x08,
    "BACK": 0x08,
    "TAB": 0x09,
    "SPACE": 0x20,
    "PAGEUP": 0x21,
    "PRIOR": 0x21,
    "PAGEDOWN": 0x22,
    "NEXT": 0x22,
    "END": 0x23,
    "HOME": 0x24,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "CAPSLOCK": 0x14,
    "CAPS_LOCK": 0x14,
    "PAUSE": 0x13,
    "SCROLL": 0x91,
    "~": 0xC0,
    "`": 0xC0,
    "TILDE": 0xC0,
    "GRAVE": 0xC0,
    "QUOTELEFT": 0xC0,
    "MINUS": 0xBD,
    "-": 0xBD,
    "EQUAL": 0xBB,
    "=": 0xBB,
    "[": 0xDB,
    "BRACKETLEFT": 0xDB,
    "]": 0xDD,
    "BRACKETRIGHT": 0xDD,
    "\\": 0xDC,
    "BACKSLASH": 0xDC,
    ";": 0xBA,
    "SEMICOLON": 0xBA,
    "'": 0xDE,
    "APOSTROPHE": 0xDE,
    ",": 0xBC,
    "COMMA": 0xBC,
    ".": 0xBE,
    "PERIOD": 0xBE,
    "/": 0xBF,
    "SLASH": 0xBF,
}
for _fn in range(1, 13):
    _NAMED_VK[f"F{_fn}"] = 0x70 + (_fn - 1)


def parse_hotkey_spec(spec: str) -> Optional[Tuple[int, int]]:
    """Parse hotkey string like 'F8' or 'Alt+M' into (win32_mods, vk_code)."""
    cleaned = (spec or "").strip()
    if not cleaned:
        return None
    parts = [p.strip() for p in cleaned.split("+") if p.strip()]
    if not parts:
        return None

    mods = _MOD_NOREPEAT
    key_token = parts[-1].upper()
    for mod_tok in parts[:-1]:
        mt = mod_tok.upper()
        if mt in ("ALT", "MOD_ALT"):
            mods |= _MOD_ALT
        elif mt in ("CTRL", "CONTROL", "MOD_CONTROL"):
            mods |= _MOD_CONTROL
        elif mt in ("SHIFT", "MOD_SHIFT"):
            mods |= _MOD_SHIFT
        else:
            return None

    if key_token in _NAMED_VK:
        return mods, _NAMED_VK[key_token]
    if len(key_token) == 1 and ("A" <= key_token <= "Z" or "0" <= key_token <= "9"):
        return mods, ord(key_token)
    return None


def _get_process_image_basename(pid: int) -> str:
    if pid <= 0:
        return ""
    k32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_ulong(512)
        if k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(size)):
            path = buf.value
            return path.rsplit("\\", 1)[-1].lower()
    except Exception:
        pass
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))
    return ""


def release_mouse_from_foreground_ue(fallback_hwnd: int = 0) -> bool:
    """Unlock cursor clipping and release UE capture so mouse is immediately usable outside UE."""
    user32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    try:
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.AttachThreadInput.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]

        # Always lift OS cursor clip rectangle first
        user32.ClipCursor(None)
        fg = user32.GetForegroundWindow()
        if not fg:
            return False

        pid = ctypes.c_ulong(0)
        fg_tid = user32.GetWindowThreadProcessId(ctypes.c_void_p(fg), ctypes.byref(pid))
        img = _get_process_image_basename(pid.value)
        is_ue = any(tag in img for tag in ("unrealeditor", "ue4editor"))
        if not is_ue:
            return False

        curr_tid = k32.GetCurrentThreadId()
        if fg_tid and curr_tid and fg_tid != curr_tid:
            attached = user32.AttachThreadInput(curr_tid, fg_tid, True)
            try:
                user32.ReleaseCapture()
            finally:
                if attached:
                    user32.AttachThreadInput(curr_tid, fg_tid, False)
        else:
            user32.ReleaseCapture()

        # Activating launcher/helper briefly triggers UE WM_ACTIVATE(WA_INACTIVE) -> restores OS cursor cleanly
        if fallback_hwnd:
            user32.AllowSetForegroundWindow(-1)
            user32.SetForegroundWindow(ctypes.c_void_p(fallback_hwnd))
        return True
    except Exception:
        return False


class MouseReleaseHotkeyListener:
    """Zero-polling Win32 RegisterHotKey listener to summon/release mouse from UE on custom key."""

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._thread: Optional[threading.Thread] = None
        self._tid: int = 0
        self._lock = threading.Lock()
        self._ready_evt = threading.Event()
        self._register_ok: bool = False
        self._spec: str = ""

    def start(self, spec: str) -> Tuple[bool, str]:
        self.stop()
        parsed = parse_hotkey_spec(spec)
        if parsed is None:
            return False, f"无效快捷键格式: {spec}"
        mods, vk = parsed

        self._ready_evt.clear()
        self._register_ok = False
        self._spec = spec

        def _worker() -> None:
            user32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32

            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            class MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", ctypes.c_void_p),
                    ("message", ctypes.c_uint),
                    ("wParam", ctypes.c_size_t),
                    ("lParam", ctypes.c_ssize_t),
                    ("time", ctypes.c_ulong),
                    ("pt", POINT),
                ]

            self._tid = k32.GetCurrentThreadId()
            msg = MSG()
            # Ensure thread message queue exists before signalling ready
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            ok = bool(user32.RegisterHotKey(None, 1, mods, vk))
            self._register_ok = ok
            self._ready_evt.set()
            if not ok:
                return

            try:
                while True:
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret <= 0:
                        break
                    if msg.message == _WM_HOTKEY and msg.wParam == 1:
                        try:
                            self._on_trigger()
                        except Exception:
                            pass
            finally:
                user32.UnregisterHotKey(None, 1)

        with self._lock:
            self._thread = threading.Thread(target=_worker, name="UEL_MouseHotkey", daemon=True)
            self._thread.start()

        self._ready_evt.wait(timeout=1.5)
        if not self._register_ok:
            self.stop()
            return False, f"快捷键 {spec} 可能已被系统或其他程序占用，请更换按键"
        return True, ""

    def stop(self) -> None:
        with self._lock:
            tid = self._tid
            th = self._thread
            self._tid = 0
            self._thread = None
        if tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if th is not None and th.is_alive():
            th.join(timeout=0.8)
