"""Isolated Built-In Cloud Browser runtime (Playwright + Edge/Chrome CDP).

Allows running Honkai: Star Rail Cloud Web (`https://sr.mihoyo.com/cloud/`) inside a
dedicated, isolated Chromium/Edge instance so the AI operates the game purely through
CDP (`Page.captureScreenshot`, `Input.dispatchMouseEvent`, `Input.dispatchKeyEvent`)
WITHOUT EVER touching the user's local mouse cursor, keyboard focus, or foreground desktop!

All Playwright API calls are marshaled onto a single dedicated actor thread so Qt UI
and background agent loops can interact safely without greenlet cross-thread errors.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import io
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .config import APP_ROOT, EngineConfig
from .screen_capture import CapturedFrame
from .win32_input import WindowRect

IS_WINDOWS = sys.platform == "win32"
DEFAULT_CLOUD_URL = "https://sr.mihoyo.com/cloud/"
DEFAULT_PROFILE_DIR = APP_ROOT / "browser_profile"

# Playwright keyboard key name normalization (RIL key -> Playwright key)
PW_KEY_MAP: dict[str, str] = {
    "esc": "Escape",
    "escape": "Escape",
    "return": "Enter",
    "enter": "Enter",
    "kp_enter": "Enter",
    "space": "Space",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "page_up": "PageUp",
    "pagedown": "PageDown",
    "page_down": "PageDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "up": "ArrowUp",
    "down": "ArrowDown",
    "shift": "Shift",
    "lshift": "Shift",
    "ctrl": "Control",
    "control": "Control",
    "alt": "Alt",
    "lalt": "Alt",
    "win": "Meta",
    "cmd": "Meta",
    "capslock": "CapsLock",
}
for _i in range(1, 20):
    PW_KEY_MAP[f"f{_i}"] = f"F{_i}"


def to_playwright_key(key: str) -> str:
    k = key.strip().strip('"')
    low = k.lower()
    if low in PW_KEY_MAP:
        return PW_KEY_MAP[low]
    if len(k) == 1:
        return low
    return k


def detect_chromium_channel() -> tuple[str | None, str]:
    """Find system Microsoft Edge or Chrome (needed for H.264/WebRTC cloud gaming codecs)."""
    if IS_WINDOWS:
        edge_paths = [
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        ]
        chrome_paths = [
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        ]
        for p in edge_paths:
            if p.exists():
                return "msedge", f"Microsoft Edge ({p.name})"
        for p in chrome_paths:
            if p.exists():
                return "chrome", f"Google Chrome ({p.name})"
    return None, "Playwright Bundled Chromium"


@dataclass
class _RpcRequest:
    fn: Callable[[], Any]
    done: threading.Event
    result: Any = None
    error: BaseException | None = None


class _Win32BrowserWindowHelper:
    """Moves our dedicated browser window on/off screen without minimizing it.

    Why off-screen instead of SW_MINIMIZE?
    Minimizing stops Windows DWM compositing for WebRTC canvas video; moving off-screen
    with `--disable-features=CalculateNativeWinOcclusion` keeps 60 FPS GPU rendering
    alive while occupying zero screen space and zero local mouse/keyboard!
    """

    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SW_RESTORE = 9
    HWND_TOP = 0
    HWND_BOTTOM = 1

    @classmethod
    def find_hwnd_by_title_marker(cls, marker: str) -> int:
        if not IS_WINDOWS or not marker:
            return 0
        user32 = ctypes.windll.user32
        found = [0]
        EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def _cb(hwnd: int, _lp: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if marker in buf.value:
                found[0] = int(hwnd)
                return False
            return True

        user32.EnumWindows(EnumWindowsProc(_cb), 0)
        return found[0]

    @classmethod
    def set_background_offscreen(cls, hwnd: int, background: bool) -> bool:
        if not IS_WINDOWS or not hwnd:
            return False
        user32 = ctypes.windll.user32
        try:
            if background:
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, cls.SW_RESTORE)
                # Move cleanly off-screen & bottom of Z-order without activating
                user32.SetWindowPos(
                    wt.HWND(hwnd),
                    wt.HWND(cls.HWND_BOTTOM),
                    -3200,
                    60,
                    0,
                    0,
                    cls.SWP_NOSIZE | cls.SWP_NOACTIVATE,
                )
            else:
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, cls.SW_RESTORE)
                user32.SetWindowPos(
                    wt.HWND(hwnd),
                    wt.HWND(cls.HWND_TOP),
                    110,
                    70,
                    0,
                    0,
                    cls.SWP_NOSIZE,
                )
                user32.SetForegroundWindow(wt.HWND(hwnd))
            return True
        except Exception:
            return False


class IsolatedBrowserHost:
    """Thread-safe Playwright Chromium/Edge host for non-intrusive Cloud HSR automation."""

    def __init__(
        self,
        engine_cfg: EngineConfig,
        profile_dir: Path = DEFAULT_PROFILE_DIR,
    ) -> None:
        self.cfg = engine_cfg
        self.profile_dir = profile_dir

        self._rpc_queue: queue.Queue[_RpcRequest | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._start_error: str = ""

        # State owned exclusively by the actor thread
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._cdp: Any = None
        self._browser_hwnd: int = 0
        self._window_marker: str = ""
        self._is_running: bool = False
        self._is_background: bool = False
        self._is_muted: bool = True
        self._seq: int = 0
        self._prev_tiny: np.ndarray | None = None
        self._cursor_x: float = 640.0
        self._cursor_y: float = 360.0
        self.pressed_keys: list[str] = []
        self.mouse_down: bool = False
        self.last_action_time: float = 0.0
        self._channel_label: str = ""

    @property
    def is_running(self) -> bool:
        return self._is_running and self._thread is not None and self._thread.is_alive()

    @property
    def is_background(self) -> bool:
        return self._is_background

    @property
    def channel_label(self) -> str:
        return self._channel_label

    def start(
        self,
        url: str = DEFAULT_CLOUD_URL,
        background: bool = True,
        muted: bool = True,
        headless: bool = True,
    ) -> tuple[bool, str]:
        """Launch persistent embedded Chromium/Edge engine (default: zero-window headless=new)."""
        if self.is_running:
            return True, f"内置云游戏内核已在运行（{self._channel_label} · 应用内嵌入）"

        self._ready.clear()
        self._start_error = ""
        self._is_background = background or headless
        self._is_muted = muted
        self._rpc_queue = queue.Queue()

        self._thread = threading.Thread(
            target=self._actor_main,
            args=(url, background, muted, headless),
            name="IsolatedCloudBrowser",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=25.0)
        if not self._is_running:
            return False, self._start_error or "启动内置浏览器超时"
        return True, f"内置云游戏引擎已就绪（{self._channel_label} · 零弹窗应用内控制）"

    def stop(self) -> None:
        """Gracefully shut down Playwright browser & actor thread."""
        if not self._thread:
            return
        try:
            self._rpc_queue.put(None)
        except Exception:
            pass
        self._thread.join(timeout=6.0)
        self._thread = None
        self._is_running = False
        self.pressed_keys.clear()
        self.mouse_down = False

    def _call(self, fn: Callable[[], Any], timeout: float = 15.0) -> Any:
        if not self.is_running:
            raise RuntimeError("内置浏览器尚未启动")
        req = _RpcRequest(fn=fn, done=threading.Event())
        self._rpc_queue.put(req)
        if not req.done.wait(timeout=timeout):
            raise TimeoutError("内置浏览器操作超时")
        if req.error is not None:
            raise req.error
        return req.result

    def _actor_main(self, url: str, background: bool, muted: bool, headless: bool) -> None:
        try:
            from playwright.sync_api import sync_playwright

            channel, label = detect_chromium_channel()
            self._channel_label = label
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            self._window_marker = f"SRFCUA-{os.getpid()}"

            vw = self.cfg.capture_width
            vh = self.cfg.capture_height
            args = [
                f"--window-size={vw},{vh}",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling",
                "--disable-features=CalculateNativeWinOcclusion",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            if headless:
                args.insert(0, "--headless=new")
            else:
                args.insert(0, f"--window-position={'-3200,60' if background else '110,70'}")
            if muted:
                args.append("--mute-audio")

            self._pw = sync_playwright().start()
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(self.profile_dir),
                "headless": headless,
                "viewport": {"width": vw, "height": vh},
                "args": args,
                "ignore_default_args": ["--enable-automation"],
            }
            if channel:
                launch_kwargs["channel"] = channel

            try:
                self._context = self._pw.chromium.launch_persistent_context(**launch_kwargs)
            except Exception:
                # Fallback to bundled Chromium if Edge/Chrome channel failed
                launch_kwargs.pop("channel", None)
                self._channel_label = "Playwright Chromium"
                self._context = self._pw.chromium.launch_persistent_context(**launch_kwargs)

            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
            self._page.set_viewport_size({"width": vw, "height": vh})
            self._cdp = self._context.new_cdp_session(self._page)

            # Briefly tag document title to discover exact Win32 HWND for background toggle
            if not headless:
                try:
                    self._page.evaluate(f"document.title = '{self._window_marker}';")
                    time.sleep(0.15)
                    self._browser_hwnd = _Win32BrowserWindowHelper.find_hwnd_by_title_marker(
                        self._window_marker
                    )
                except Exception:
                    self._browser_hwnd = 0

            # Navigate to Cloud Star Rail (non-blocking wait so UI stays snappy)
            if url:
                try:
                    self._page.goto(url, wait_until="domcontentloaded", timeout=20000)
                except Exception:
                    pass

            if not headless and background and self._browser_hwnd:
                _Win32BrowserWindowHelper.set_background_offscreen(self._browser_hwnd, True)

            self._is_running = True
            self._ready.set()

            # Main RPC loop
            while True:
                req = self._rpc_queue.get()
                if req is None:
                    break
                try:
                    req.result = req.fn()
                except BaseException as exc:
                    req.error = exc
                finally:
                    req.done.set()

        except Exception as exc:
            self._start_error = f"启动内置浏览器失败：{exc}"
            self._is_running = False
            self._ready.set()
        finally:
            self._is_running = False
            try:
                if self._context is not None:
                    self._context.close()
            except Exception:
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._cdp = None
            self._page = None
            self._context = None
            self._pw = None

    # ------------------------------------------------------------------
    # Public Thread-Safe Browser Controls
    # ------------------------------------------------------------------
    def navigate(self, url: str) -> str:
        def _op() -> str:
            self._page.goto(url, wait_until="domcontentloaded", timeout=25000)
            return str(self._page.url)

        return str(self._call(_op, timeout=28.0))

    def reload(self) -> None:
        self._call(lambda: self._page.reload(wait_until="domcontentloaded", timeout=20000), timeout=25.0)

    def current_url(self) -> str:
        if not self.is_running:
            return ""
        try:
            return str(self._call(lambda: self._page.url, timeout=3.0))
        except Exception:
            return ""

    def set_background_mode(self, background: bool) -> bool:
        """Toggle between off-screen background mode (0 screen footprint) and foreground mode."""
        def _op() -> bool:
            self._is_background = background
            if not self._browser_hwnd:
                # Re-discover HWND if window title changed
                try:
                    old_title = self._page.title()
                    self._page.evaluate(f"document.title = '{self._window_marker}';")
                    time.sleep(0.08)
                    self._browser_hwnd = _Win32BrowserWindowHelper.find_hwnd_by_title_marker(
                        self._window_marker
                    )
                    self._page.evaluate("(t) => { document.title = t; }", old_title)
                except Exception:
                    pass
            if self._browser_hwnd:
                return _Win32BrowserWindowHelper.set_background_offscreen(
                    self._browser_hwnd, background
                )
            return False

        return bool(self._call(_op, timeout=5.0))

    # ------------------------------------------------------------------
    # Capturer Interface (Drop-in replacement for ScreenCapturer!)
    # ------------------------------------------------------------------
    def reset_diff(self) -> None:
        self._prev_tiny = None

    def resolve_target_rect(self) -> tuple[WindowRect, bool]:
        w, h = self.cfg.capture_width, self.cfg.capture_height
        return (
            WindowRect(
                hwnd=self._browser_hwnd,
                title=f"内置云游戏浏览器 ({self._channel_label or 'Chromium'})",
                pid=os.getpid(),
                process_name="browser_cloud",
                left=0,
                top=0,
                width=w,
                height=h,
                is_foreground=not self._is_background,
                is_minimized=False,
            ),
            self.is_running,
        )

    def capture(self, rect: WindowRect | None = None) -> CapturedFrame:
        """Capture `1280x720` frame directly from Chromium CDP without touching the local display."""
        def _op() -> CapturedFrame:
            t0 = time.perf_counter()
            full_w, full_h = self.cfg.capture_width, self.cfg.capture_height
            thumb_w, thumb_h = self.cfg.thumb_width, self.cfg.thumb_height

            # Fast CDP JPEG capture directly from the compositor (works even off-screen!)
            res = self._cdp.send(
                "Page.captureScreenshot",
                {
                    "format": "jpeg",
                    "quality": int(self.cfg.jpeg_quality),
                    "fromSurface": True,
                },
            )
            full_b64 = res["data"]
            raw_bytes = base64.b64decode(full_b64)
            img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")

            if img.size != (full_w, full_h):
                img = img.resize((full_w, full_h), Image.Resampling.BILINEAR)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=int(self.cfg.jpeg_quality))
                full_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

            thumb_img = img.resize((thumb_w, thumb_h), Image.Resampling.BILINEAR)
            tiny = np.asarray(
                thumb_img.resize((160, 90), Image.Resampling.BILINEAR).convert("L"),
                dtype=np.int16,
            )
            if self._prev_tiny is None or self._prev_tiny.shape != tiny.shape:
                diff_score = 255.0
            else:
                diff_score = float(np.mean(np.abs(tiny - self._prev_tiny)))
            self._prev_tiny = tiny

            tbuf = io.BytesIO()
            thumb_img.save(
                tbuf, format="JPEG", quality=max(55, int(self.cfg.jpeg_quality) - 12)
            )
            thumb_b64 = base64.b64encode(tbuf.getvalue()).decode("ascii")

            self._seq += 1
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            r = rect or self.resolve_target_rect()[0]
            return CapturedFrame(
                seq=self._seq,
                captured_at=time.monotonic(),
                rect=r,
                full_w=full_w,
                full_h=full_h,
                full_jpeg_b64=full_b64,
                thumb_jpeg_b64=thumb_b64,
                preview_rgb=thumb_img.tobytes(),
                preview_w=thumb_w,
                preview_h=thumb_h,
                diff_score=diff_score,
                capture_ms=elapsed_ms,
            )

        return self._call(_op, timeout=10.0)

    # ------------------------------------------------------------------
    # Input Driver Interface (Drop-in replacement for Win32InputDriver!)
    # ------------------------------------------------------------------
    def move_to(self, x: int, y: int, steps: int = 1) -> None:
        def _op() -> None:
            self._page.mouse.move(float(x), float(y), steps=max(1, steps))
            self._cursor_x, self._cursor_y = float(x), float(y)
            self.last_action_time = time.monotonic()

        self._call(_op)

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        clicks: int = 1,
        held_modifiers: list[str] | None = None,
    ) -> None:
        mods = [to_playwright_key(m) for m in (held_modifiers or [])]

        def _op() -> None:
            tx = self._cursor_x if x is None else float(x)
            ty = self._cursor_y if y is None else float(y)
            for m in mods:
                self._page.keyboard.down(m)
            try:
                self._page.mouse.move(tx, ty, steps=2)
                self._page.mouse.click(tx, ty, button=button, click_count=clicks, delay=35)
                self._cursor_x, self._cursor_y = tx, ty
                self.last_action_time = time.monotonic()
            finally:
                for m in reversed(mods):
                    self._page.keyboard.up(m)

        self._call(_op)

    def mouse_press(self, x: int | None = None, y: int | None = None) -> None:
        def _op() -> None:
            if x is not None and y is not None:
                self._page.mouse.move(float(x), float(y), steps=2)
                self._cursor_x, self._cursor_y = float(x), float(y)
            self._page.mouse.down(button="left")
            self.mouse_down = True
            self.last_action_time = time.monotonic()

        self._call(_op)

    def mouse_release(self, x: int | None = None, y: int | None = None) -> None:
        def _op() -> None:
            if x is not None and y is not None:
                self._page.mouse.move(float(x), float(y), steps=2)
                self._cursor_x, self._cursor_y = float(x), float(y)
            self._page.mouse.up(button="left")
            self.mouse_down = False
            self.last_action_time = time.monotonic()

        self._call(_op)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        def _op() -> None:
            self._page.mouse.move(float(x1), float(y1), steps=2)
            self._page.mouse.down(button="left")
            self._page.mouse.move(float(x2), float(y2), steps=12)
            self._page.mouse.up(button="left")
            self._cursor_x, self._cursor_y = float(x2), float(y2)
            self.last_action_time = time.monotonic()

        self._call(_op)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        def _op() -> None:
            if x is not None and y is not None:
                self._page.mouse.move(float(x), float(y), steps=2)
                self._cursor_x, self._cursor_y = float(x), float(y)
            # Negative clicks = scroll down (positive deltaY in browser wheel)
            self._page.mouse.wheel(0, float(-clicks * 120))
            self.last_action_time = time.monotonic()

        self._call(_op)

    def turn_camera(self, dx: int, dy: int, steps: int = 10) -> None:
        """Rotate 3D camera inside Cloud Star Rail web viewport via relative mousemove + drag fallback."""
        def _op() -> None:
            n = max(4, min(20, steps))
            sdx = dx / n
            sdy = dy / n
            # Dispatch synthetic relative MouseEvent(movementX/Y) on video/canvas for PC cloud pointer-lock
            self._page.evaluate(
                """([n, sdx, sdy]) => {
                    const target = document.pointerLockElement
                        || document.querySelector('video')
                        || document.querySelector('canvas')
                        || document.body;
                    for (let i = 0; i < n; i++) {
                        target.dispatchEvent(new MouseEvent('mousemove', {
                            bubbles: true, cancelable: true,
                            movementX: Math.round(sdx), movementY: Math.round(sdy),
                            clientX: 640 + Math.round(sdx * i), clientY: 360 + Math.round(sdy * i)
                        }));
                    }
                }""",
                [n, sdx, sdy],
            )
            self.last_action_time = time.monotonic()

        self._call(_op)

    def key_down(self, key: str) -> None:
        pk = to_playwright_key(key)

        def _op() -> None:
            self._page.keyboard.down(pk)
            if pk not in self.pressed_keys:
                self.pressed_keys.append(pk)
            self.last_action_time = time.monotonic()

        self._call(_op)

    def key_up(self, key: str) -> None:
        pk = to_playwright_key(key)

        def _op() -> None:
            self._page.keyboard.up(pk)
            self.pressed_keys = [k for k in self.pressed_keys if k != pk]
            self.last_action_time = time.monotonic()

        self._call(_op)

    def tap_keys(self, keys: list[str], hold_ms: int = 55) -> None:
        pks = [to_playwright_key(k) for k in keys]

        def _op() -> None:
            for pk in pks:
                self._page.keyboard.down(pk)
            time.sleep(max(0.025, hold_ms / 1000.0))
            for pk in reversed(pks):
                self._page.keyboard.up(pk)
            self.last_action_time = time.monotonic()

        self._call(_op)

    def hold_keys(
        self,
        keys: list[str],
        duration_ms: int,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Hold key(s) inside browser with safe release on cancellation."""
        duration_s = max(0.04, min(10.0, duration_ms / 1000.0))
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
                try:
                    self.key_up(k)
                except Exception:
                    pass

    def type_text(self, text: str) -> None:
        def _op() -> None:
            self._page.keyboard.insert_text(text)
            self.last_action_time = time.monotonic()

        self._call(_op)

    def release_all(self) -> None:
        if not self.is_running:
            self.pressed_keys.clear()
            self.mouse_down = False
            return

        def _op() -> None:
            for pk in list(reversed(self.pressed_keys)):
                try:
                    self._page.keyboard.up(pk)
                except Exception:
                    pass
            self.pressed_keys.clear()
            if self.mouse_down:
                try:
                    self._page.mouse.up(button="left")
                except Exception:
                    pass
                self.mouse_down = False

        try:
            self._call(_op, timeout=4.0)
        except Exception:
            self.pressed_keys.clear()
            self.mouse_down = False

    def user_took_over_mouse(self, threshold_px: int = 140) -> bool:
        # In isolated browser mode the local mouse belongs 100% to the user — never pause!
        return False
