"""High-speed screen capture, coordinate mapping, thumbnailing, and pixel-diff gating.

Implements FlashCUA's dual-resolution screenshot strategy:
  - Full frame (`1280x720`) for the newest observation.
  - Compact thumbnail (`448x256`) for recent history turns (drastically lowers VLM token cost).
  - Fast pixel-difference score to detect static loading screens / auto-battle frames.
"""

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image

from .config import EngineConfig
from .win32_input import WindowRect, find_game_window, get_primary_monitor_rect


@dataclass
class CapturedFrame:
    """One captured game frame with full/thumbnail JPEG payloads and coordinate metadata."""

    seq: int
    captured_at: float          # monotonic seconds
    rect: WindowRect            # physical screen region captured
    full_w: int
    full_h: int
    full_jpeg_b64: str
    thumb_jpeg_b64: str
    preview_rgb: bytes          # raw RGB bytes for live Qt preview (no re-decode needed)
    preview_w: int
    preview_h: int
    diff_score: float           # mean absolute diff vs previous frame (0..255)
    capture_ms: float


class CoordinateMapper:
    """Bidirectional mapper between VLM coordinates and physical screen pixels."""

    def __init__(self, rect: WindowRect, model_w: int = 1280, model_h: int = 720, coord_mode: str = "pixels_720p") -> None:
        self.rect = rect
        self.model_w = model_w
        self.model_h = model_h
        self.coord_mode = coord_mode

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Convert model-space (x, y) into physical screen (px, py)."""
        if self.coord_mode == "grid_1000":
            nx = max(0.0, min(999.0, x)) / 999.0
            ny = max(0.0, min(999.0, y)) / 999.0
        else:
            nx = max(0.0, min(float(self.model_w), x)) / max(1.0, float(self.model_w))
            ny = max(0.0, min(float(self.model_h), y)) / max(1.0, float(self.model_h))
        sx = int(round(self.rect.left + nx * max(1, self.rect.width - 1)))
        sy = int(round(self.rect.top + ny * max(1, self.rect.height - 1)))
        return sx, sy

    def to_local_overlay(self, x: float, y: float) -> tuple[int, int]:
        """Convert model-space (x, y) into coordinates relative to the captured region."""
        sx, sy = self.to_screen(x, y)
        return sx - self.rect.left, sy - self.rect.top


class ScreenCapturer:
    """Fast mss-based screen capturer with automatic Honkai: Star Rail window locking."""

    def __init__(self, engine_cfg: EngineConfig) -> None:
        self.cfg = engine_cfg
        self._seq = 0
        self._prev_tiny: np.ndarray | None = None
        self._last_rect: WindowRect | None = None

    def resolve_target_rect(self) -> tuple[WindowRect, bool]:
        """Locate Honkai: Star Rail window or fall back to primary monitor.

        Returns `(rect, is_game_window)`.
        """
        if self.cfg.capture_mode == "game_window":
            game = find_game_window(
                title_keywords=self.cfg.target_window_titles,
                process_names=self.cfg.target_process_names,
            )
            if game is not None and not game.is_minimized and game.width >= 320 and game.height >= 200:
                self._last_rect = game
                return game, True
        mon = get_primary_monitor_rect()
        self._last_rect = mon
        return mon, False

    def capture(self, rect: WindowRect | None = None) -> CapturedFrame:
        """Capture one frame, resize for VLM + thumbnail, and compute frame diff."""
        t0 = time.perf_counter()
        if rect is None:
            rect, _ = self.resolve_target_rect()

        with mss.mss() as sct:
            raw = sct.grab(rect.as_mss_monitor())
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        full_w, full_h = self.cfg.capture_width, self.cfg.capture_height
        if img.size != (full_w, full_h):
            full_img = img.resize((full_w, full_h), Image.Resampling.BILINEAR)
        else:
            full_img = img

        thumb_w, thumb_h = self.cfg.thumb_width, self.cfg.thumb_height
        thumb_img = full_img.resize((thumb_w, thumb_h), Image.Resampling.BILINEAR)

        # Compute fast diff on 160x90 grayscale proxy (<0.4 ms)
        tiny = np.asarray(thumb_img.resize((160, 90), Image.Resampling.BILINEAR).convert("L"), dtype=np.int16)
        if self._prev_tiny is None or self._prev_tiny.shape != tiny.shape:
            diff_score = 255.0
        else:
            diff_score = float(np.mean(np.abs(tiny - self._prev_tiny)))
        self._prev_tiny = tiny

        full_buf = io.BytesIO()
        full_img.save(full_buf, format="JPEG", quality=self.cfg.jpeg_quality, optimize=False)
        full_b64 = base64.b64encode(full_buf.getvalue()).decode("ascii")

        thumb_buf = io.BytesIO()
        thumb_img.save(thumb_buf, format="JPEG", quality=max(55, self.cfg.jpeg_quality - 12), optimize=False)
        thumb_b64 = base64.b64encode(thumb_buf.getvalue()).decode("ascii")

        self._seq += 1
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return CapturedFrame(
            seq=self._seq,
            captured_at=time.monotonic(),
            rect=rect,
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

    def reset_diff(self) -> None:
        self._prev_tiny = None
