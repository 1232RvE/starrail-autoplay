"""Windows Win32 game input, window tracking, capture exclusion, and emergency stop.

Uses Win32 `SendInput` with hardware scan codes (`KEYEVENTF_SCANCODE`) so DirectX/Unity
games such as Honkai: Star Rail reliably receive keyboard and 3D camera inputs.
Also exposes `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` so our Skydive
HUD and click-through overlay stay invisible to screen captures sent to the AI.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

import psutil

IS_WINDOWS = sys.platform == "win32"

# Win32 constants
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1

MAPVK_VK_TO_VSC = 0
SW_RESTORE = 9

# Virtual-Key codes
VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "return": 0x0D,
    "enter": 0x0D,
    "kp_enter": 0x0D,
    "shift": 0x10,
    "lshift": 0xA0,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "lalt": 0xA4,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "page_up": 0x21,
    "pagedown": 0x22,
    "page_down": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "cmd": 0x5B,
    "super": 0x5B,
    "meta": 0x5B,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
}
for _i in range(1, 20):
    VK_MAP[f"f{_i}"] = 0x70 + (_i - 1)
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)

EXTENDED_KEYS: frozenset[str] = frozenset(
    {
        "left",
        "right",
        "up",
        "down",
        "insert",
        "delete",
        "del",
        "home",
        "end",
        "pageup",
        "page_up",
        "pagedown",
        "page_down",
        "win",
        "cmd",
    }
)


if IS_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    shell32 = ctypes.windll.shell32

    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wt.LONG),
            ("dy", wt.LONG),
            ("mouseData", wt.DWORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wt.WORD),
            ("wScan", wt.WORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wt.DWORD),
            ("wParamL", wt.WORD),
            ("wParamH", wt.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("_u",)
        _fields_ = [("type", wt.DWORD), ("_u", _INPUT_UNION)]

    # Tag our own injected events so we can ignore self-sent keys if needed
    INJECTED_EXTRA_INFO = 0x53524341  # 'SRCA'


@dataclass
class WindowRect:
    """Physical screen coordinates of a target window's client area."""

    hwnd: int
    title: str
    pid: int
    process_name: str
    left: int
    top: int
    width: int
    height: int
    is_foreground: bool = False
    is_minimized: bool = False

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def as_mss_monitor(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness so coordinates match physical pixels 1:1."""
    if not IS_WINDOWS:
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass


def is_admin() -> bool:
    """Return True if the current process is running with Windows Administrator privileges."""
    if not IS_WINDOWS:
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Prompt UAC to relaunch the current script or frozen EXE with Administrator privileges."""
    if not IS_WINDOWS:
        return False
    try:
        argv = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
        params = " ".join(f'"{a}"' for a in argv)
        res = shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        return int(res) > 32
    except Exception:
        return False


def exclude_window_from_capture(hwnd: int, exclude: bool = True) -> bool:
    """Hide a Qt/Win32 window from screenshots (WDA_EXCLUDEFROMCAPTURE, Win10 2004+).

    Mirrors FlashCUA's macOS panel behavior: human sees HUD & overlay clearly on top
    of Honkai: Star Rail, while the VLM receives clean game frames without obstruction.
    """
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        affinity = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        return bool(user32.SetWindowDisplayAffinity(wt.HWND(hwnd), wt.DWORD(affinity)))
    except Exception:
        return False


def get_primary_monitor_rect() -> WindowRect:
    """Return the primary monitor bounds as a fallback WindowRect."""
    if not IS_WINDOWS:
        return WindowRect(0, "Primary Monitor", 0, "desktop", 0, 0, 1920, 1080, True, False)
    w = int(user32.GetSystemMetrics(SM_CXSCREEN))
    h = int(user32.GetSystemMetrics(SM_CYSCREEN))
    return WindowRect(0, "主显示器 (全屏)", 0, "desktop", 0, 0, w, h, True, False)


def find_game_window(
    title_keywords: list[str] | None = None,
    process_names: list[str] | None = None,
) -> WindowRect | None:
    """Locate the running Honkai: Star Rail client area on Windows."""
    if not IS_WINDOWS:
        return None

    titles = [t.lower() for t in (title_keywords or ["崩坏：星穹铁道", "Honkai: Star Rail", "Star Rail"])]
    procs = {p.lower() for p in (process_names or ["StarRail.exe"])}
    fg_hwnd = int(user32.GetForegroundWindow())

    matches: list[WindowRect] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()

        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_val = int(pid.value)

        # Skip our own window!
        if pid_val == os.getpid():
            return True

        proc_name = ""
        proc_match = False
        if pid_val > 0:
            try:
                proc_name = psutil.Process(pid_val).name()
                proc_match = proc_name.lower() in procs
            except Exception:
                pass

        title_lower = title.lower()
        title_match = any(k in title_lower for k in titles) and "flashcua" not in title_lower

        if not (proc_match or title_match):
            return True

        minimized = bool(user32.IsIconic(hwnd))
        crect = wt.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(crect)):
            return True
        w = int(crect.right - crect.left)
        h = int(crect.bottom - crect.top)
        if not minimized and (w < 320 or h < 200):
            return True

        pt = wt.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))

        matches.append(
            WindowRect(
                hwnd=int(hwnd),
                title=title or proc_name,
                pid=pid_val,
                process_name=proc_name,
                left=int(pt.x),
                top=int(pt.y),
                width=w,
                height=h,
                is_foreground=(int(hwnd) == fg_hwnd),
                is_minimized=minimized,
            )
        )
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    if not matches:
        return None

    # Prefer exact StarRail.exe match and largest visible client area
    matches.sort(
        key=lambda r: (
            r.process_name.lower() in procs,
            not r.is_minimized,
            r.width * r.height,
        ),
        reverse=True,
    )
    return matches[0]


def focus_window(hwnd: int) -> bool:
    """Bring the game window to the foreground gently without disrupting fullscreen."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Allow SetForegroundWindow reliably even from a background helper
        fg = user32.GetForegroundWindow()
        if fg == hwnd:
            return True
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def get_cursor_pos() -> tuple[int, int]:
    """Get current physical mouse cursor position."""
    if not IS_WINDOWS:
        return (0, 0)
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return (int(pt.x), int(pt.y))


def is_vk_down(vk: int) -> bool:
    """Return True if a virtual key is currently pressed at hardware level."""
    if not IS_WINDOWS:
        return False
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class EmergencyHotkeyWatcher:
    """Background watcher for instant Skydive-style emergency stop (F12 / Ctrl+Shift+X)."""

    def __init__(self, on_trigger: Callable[[str], None], hotkey: str = "F12") -> None:
        self.on_trigger = on_trigger
        self.hotkey = hotkey
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_fire = 0.0

    def start(self) -> None:
        if not IS_WINDOWS or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="EmergencyHotkey", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            triggered = ""
            # Always monitor F12 and Ctrl+Shift+X as emergency stop
            if is_vk_down(0x7B):  # VK_F12
                triggered = "F12"
            elif is_vk_down(0x11) and is_vk_down(0x10) and is_vk_down(ord("X")):
                triggered = "Ctrl+Shift+X"

            if triggered and (now - self._last_fire) > 0.6:
                self._last_fire = now
                try:
                    self.on_trigger(triggered)
                except Exception:
                    pass
            time.sleep(0.03)


class Win32InputDriver:
    """Hardware-scancode Windows input driver tailored for Unity / Honkai: Star Rail."""

    def __init__(self) -> None:
        self.pressed_keys: list[str] = []
        self.mouse_down: bool = False
        self.last_agent_pos: tuple[int, int] | None = None
        self.last_action_time: float = 0.0
        self._lock = threading.Lock()

    def _send_inputs(self, *items: INPUT) -> None:
        if not IS_WINDOWS or not items:
            return
        arr = (INPUT * len(items))(*items)
        user32.SendInput(len(items), ctypes.byref(arr), ctypes.sizeof(INPUT))

    def _abs_mouse_coords(self, x: int, y: int) -> tuple[int, int]:
        vx = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        vy = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        vw = max(1, int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)) - 1)
        vh = max(1, int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)) - 1)
        nx = int(round((x - vx) * 65535 / vw))
        ny = int(round((y - vy) * 65535 / vh))
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    def move_to(self, x: int, y: int, steps: int = 1) -> None:
        """Move cursor to absolute physical screen pixel (x, y)."""
        if not IS_WINDOWS:
            self.last_agent_pos = (x, y)
            return
        with self._lock:
            if steps <= 1:
                nx, ny = self._abs_mouse_coords(x, y)
                inp = INPUT(
                    type=INPUT_MOUSE,
                    mi=MOUSEINPUT(
                        dx=nx,
                        dy=ny,
                        mouseData=0,
                        dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                        time=0,
                        dwExtraInfo=INJECTED_EXTRA_INFO,
                    ),
                )
                self._send_inputs(inp)
                user32.SetCursorPos(int(x), int(y))
            else:
                sx, sy = get_cursor_pos()
                for i in range(1, steps + 1):
                    t = i / steps
                    cx = int(round(sx + (x - sx) * t))
                    cy = int(round(sy + (y - sy) * t))
                    nx, ny = self._abs_mouse_coords(cx, cy)
                    inp = INPUT(
                        type=INPUT_MOUSE,
                        mi=MOUSEINPUT(
                            dx=nx,
                            dy=ny,
                            mouseData=0,
                            dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                            time=0,
                            dwExtraInfo=INJECTED_EXTRA_INFO,
                        ),
                    )
                    self._send_inputs(inp)
                    time.sleep(0.008)
                user32.SetCursorPos(int(x), int(y))
            self.last_agent_pos = (int(x), int(y))
            self.last_action_time = time.monotonic()

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        clicks: int = 1,
        held_modifiers: list[str] | None = None,
    ) -> None:
        """Click mouse button at (x, y) or current cursor position."""
        mods = held_modifiers or []
        for m in mods:
            self.key_down(m)
        try:
            if x is not None and y is not None:
                self.move_to(x, y, steps=3)
                time.sleep(0.025)
            down_flag, up_flag = {
                "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
                "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
                "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
            }[button]
            for i in range(clicks):
                if IS_WINDOWS:
                    with self._lock:
                        self._send_inputs(
                            INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, down_flag, 0, INJECTED_EXTRA_INFO))
                        )
                    time.sleep(0.035)
                    with self._lock:
                        self._send_inputs(
                            INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, up_flag, 0, INJECTED_EXTRA_INFO))
                        )
                if i + 1 < clicks:
                    time.sleep(0.055)
            self.last_action_time = time.monotonic()
        finally:
            for m in reversed(mods):
                self.key_up(m)

    def mouse_press(self, x: int | None = None, y: int | None = None) -> None:
        if x is not None and y is not None:
            self.move_to(x, y, steps=2)
            time.sleep(0.02)
        if IS_WINDOWS:
            with self._lock:
                self._send_inputs(
                    INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, INJECTED_EXTRA_INFO))
                )
        self.mouse_down = True
        self.last_action_time = time.monotonic()

    def mouse_release(self, x: int | None = None, y: int | None = None) -> None:
        if x is not None and y is not None:
            self.move_to(x, y, steps=2)
            time.sleep(0.015)
        if IS_WINDOWS:
            with self._lock:
                self._send_inputs(
                    INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, INJECTED_EXTRA_INFO))
                )
        self.mouse_down = False
        self.last_action_time = time.monotonic()

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        """Drag from (x1, y1) to (x2, y2) smoothly."""
        self.move_to(x1, y1, steps=2)
        time.sleep(0.025)
        self.mouse_press()
        time.sleep(0.03)
        self.move_to(x2, y2, steps=12)
        time.sleep(0.03)
        self.mouse_release()

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        """Scroll mouse wheel (`clicks` > 0 scrolls up, < 0 scrolls down)."""
        if x is not None and y is not None:
            self.move_to(x, y, steps=2)
            time.sleep(0.02)
        if clicks == 0 or not IS_WINDOWS:
            return
        delta = int(clicks * 120)
        with self._lock:
            self._send_inputs(
                INPUT(
                    type=INPUT_MOUSE,
                    mi=MOUSEINPUT(0, 0, wt.DWORD(delta & 0xFFFFFFFF), MOUSEEVENTF_WHEEL, 0, INJECTED_EXTRA_INFO),
                )
            )
        self.last_action_time = time.monotonic()

    def turn_camera(self, dx: int, dy: int, steps: int = 10) -> None:
        """Relative mouse movement for 3D camera rotation in Honkai: Star Rail."""
        if not IS_WINDOWS:
            return
        steps = max(1, min(30, steps))
        rem_x = float(dx)
        rem_y = float(dy)
        for i in range(steps):
            left = steps - i
            step_x = int(round(rem_x / left))
            step_y = int(round(rem_y / left))
            rem_x -= step_x
            rem_y -= step_y
            if step_x or step_y:
                with self._lock:
                    self._send_inputs(
                        INPUT(
                            type=INPUT_MOUSE,
                            mi=MOUSEINPUT(step_x, step_y, 0, MOUSEEVENTF_MOVE, 0, INJECTED_EXTRA_INFO),
                        )
                    )
            time.sleep(0.008)
        self.last_action_time = time.monotonic()

    def _vk_and_scan(self, key: str) -> tuple[int, int, bool]:
        k = key.strip().strip('"').lower()
        vk = VK_MAP.get(k)
        if vk is None and len(k) == 1:
            if IS_WINDOWS:
                res = user32.VkKeyScanW(ord(k))
                vk = res & 0xFF if res != -1 else 0
            else:
                vk = ord(k.upper())
        if not vk:
            return (0, 0, False)
        scan = int(user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)) if IS_WINDOWS else 0
        return (vk, scan, k in EXTENDED_KEYS)

    def key_down(self, key: str) -> None:
        k = key.strip().strip('"').lower()
        vk, scan, ext = self._vk_and_scan(k)
        if IS_WINDOWS and (scan or vk):
            flags = (KEYEVENTF_SCANCODE if scan else 0) | (KEYEVENTF_EXTENDEDKEY if ext else 0)
            with self._lock:
                self._send_inputs(
                    INPUT(
                        type=INPUT_KEYBOARD,
                        ki=KEYBDINPUT(
                            wVk=0 if scan else vk,
                            wScan=scan,
                            dwFlags=flags,
                            time=0,
                            dwExtraInfo=INJECTED_EXTRA_INFO,
                        ),
                    )
                )
        if k and k not in self.pressed_keys:
            self.pressed_keys.append(k)
        self.last_action_time = time.monotonic()

    def key_up(self, key: str) -> None:
        k = key.strip().strip('"').lower()
        vk, scan, ext = self._vk_and_scan(k)
        if IS_WINDOWS and (scan or vk):
            flags = (
                (KEYEVENTF_SCANCODE if scan else 0)
                | (KEYEVENTF_EXTENDEDKEY if ext else 0)
                | KEYEVENTF_KEYUP
            )
            with self._lock:
                self._send_inputs(
                    INPUT(
                        type=INPUT_KEYBOARD,
                        ki=KEYBDINPUT(
                            wVk=0 if scan else vk,
                            wScan=scan,
                            dwFlags=flags,
                            time=0,
                            dwExtraInfo=INJECTED_EXTRA_INFO,
                        ),
                    )
                )
        self.pressed_keys = [x for x in self.pressed_keys if x != k]
        self.last_action_time = time.monotonic()

    def tap_keys(self, keys: list[str], hold_ms: int = 45) -> None:
        """Press keys in order and release in reverse order (FlashCUA `key!` semantics)."""
        for k in keys:
            self.key_down(k)
            time.sleep(0.015)
        time.sleep(max(0.02, hold_ms / 1000.0))
        for k in reversed(keys):
            self.key_up(k)
            time.sleep(0.015)

    def hold_keys(
        self,
        keys: list[str],
        duration_ms: int,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Hold key(s) for `duration_ms` with instant cancellation support."""
        duration_s = max(0.03, min(10.0, duration_ms / 1000.0))
        for k in keys:
            self.key_down(k)
        try:
            end_t = time.monotonic() + duration_s
            while time.monotonic() < end_t:
                if stop_event is not None and stop_event.is_set():
                    break
                time.sleep(min(0.025, max(0.0, end_t - time.monotonic())))
        finally:
            for k in reversed(keys):
                self.key_up(k)

    def type_text(self, text: str) -> None:
        """Type arbitrary Unicode/Chinese/ASCII text using KEYEVENTF_UNICODE."""
        if not IS_WINDOWS or not text:
            return
        with self._lock:
            for ch in text:
                if ch == "\n":
                    self.tap_keys(["return"])
                    continue
                code = ord(ch)
                down = INPUT(
                    type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, INJECTED_EXTRA_INFO),
                )
                up = INPUT(
                    type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, INJECTED_EXTRA_INFO),
                )
                self._send_inputs(down, up)
                time.sleep(0.01)
        self.last_action_time = time.monotonic()

    def release_all(self) -> None:
        """Guarantee every held key and mouse button is released on pause/stop."""
        for k in list(reversed(self.pressed_keys)):
            try:
                self.key_up(k)
            except Exception:
                pass
        self.pressed_keys.clear()
        if self.mouse_down:
            try:
                self.mouse_release()
            except Exception:
                pass

    def user_took_over_mouse(self, threshold_px: int = 140) -> bool:
        """Return True if the human physically moved the mouse far from the agent's cursor."""
        if not IS_WINDOWS or self.last_agent_pos is None:
            return False
        cx, cy = get_cursor_pos()
        ax, ay = self.last_agent_pos
        return math.hypot(cx - ax, cy - ay) >= threshold_px
