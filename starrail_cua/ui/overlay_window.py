"""Click-through transparent visual overlay (ported from FlashCUA's Overlay.swift).

Renders real-time AI visual cues directly over the Honkai: Star Rail game window:
  - Smooth gliding AI cursor indicator
  - Animated click ripples & drag trajectories
  - FlashCUA drawing primitives: `point!`, `mark!`, `arrow!`, `note!`
  - Active running border glow & keystroke badge
Uses `WDA_EXCLUDEFROMCAPTURE` so the AI never sees its own overlay annotations.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..agent_loop import OverlayEvent
from ..win32_input import WindowRect, exclude_window_from_capture


@dataclass
class _TimedVisual:
    kind: str  # "ripple" | "drag" | "point" | "mark" | "arrow" | "note" | "key"
    created: float
    duration: float  # <= 0 means persistent until clear
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    label: str = ""


class VisualOverlayWindow(QWidget):
    """Frameless, click-through, capture-excluded visual feedback canvas."""

    def __init__(self, exclude_capture: bool = True) -> None:
        super().__init__(None)
        self._exclude_capture = exclude_capture
        self._working = False
        self._cursor_pos: QPointF | None = None
        self._cursor_target: QPointF | None = None
        self._cursor_alpha: float = 0.0
        self._visuals: list[_TimedVisual] = []
        self._bound_rect: WindowRect | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._timer = QTimer(self)
        self._timer.setInterval(20)  # 50 FPS smooth animations
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.apply_capture_exclusion(self._exclude_capture)

    def apply_capture_exclusion(self, exclude: bool) -> None:
        self._exclude_capture = exclude
        try:
            exclude_window_from_capture(int(self.winId()), exclude)
        except Exception:
            pass

    def align_to_rect(self, rect: WindowRect) -> None:
        if (
            self._bound_rect is not None
            and self._bound_rect.left == rect.left
            and self._bound_rect.top == rect.top
            and self._bound_rect.width == rect.width
            and self._bound_rect.height == rect.height
        ):
            return
        self._bound_rect = rect
        dpr = max(1.0, float(self.devicePixelRatioF()))
        self.setGeometry(
            int(round(rect.left / dpr)),
            int(round(rect.top / dpr)),
            max(100, int(round(rect.width / dpr))),
            max(100, int(round(rect.height / dpr))),
        )

    def set_working(self, working: bool) -> None:
        self._working = working
        if not working:
            self._cursor_alpha = 0.0
        self.update()

    def clear_all(self) -> None:
        self._visuals.clear()
        self._cursor_alpha = 0.0
        self.update()

    def handle_event(self, ev: OverlayEvent) -> None:
        if ev.rect is not None:
            self.align_to_rect(ev.rect)
        if not self.isVisible():
            self.show()

        now = time.monotonic()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        x1, y1 = ev.x1 / dpr, ev.y1 / dpr
        x2, y2 = ev.x2 / dpr, ev.y2 / dpr

        if ev.kind == "clear":
            self._visuals.clear()
        elif ev.kind == "click":
            self._move_cursor(x1, y1)
            self._visuals.append(_TimedVisual("ripple", now, 0.75, x1, y1, label=ev.label))
        elif ev.kind == "move":
            self._move_cursor(x1, y1)
            if ev.label:
                self._visuals.append(_TimedVisual("key", now, 1.3, label=ev.label))
        elif ev.kind == "drag":
            self._move_cursor(x2, y2)
            self._visuals.append(_TimedVisual("drag", now, 1.2, x1, y1, x2, y2))
        elif ev.kind == "point":
            self._visuals.append(_TimedVisual("point", now, 5.0, x1, y1))
        elif ev.kind == "mark":
            self._visuals.append(_TimedVisual("mark", now, 5.0, x1, y1, x2, y2))
        elif ev.kind == "arrow":
            self._visuals.append(_TimedVisual("arrow", now, 5.0, x1, y1, x2, y2))
        elif ev.kind == "note":
            self._visuals.append(_TimedVisual("note", now, 12.0, x1, y1, label=ev.label))
        elif ev.kind == "key":
            # Replace previous keystroke badge to stay crisp
            self._visuals = [v for v in self._visuals if v.kind != "key"]
            self._visuals.append(_TimedVisual("key", now, 1.5, label=ev.label))
        self.update()

    def _move_cursor(self, x: float, y: float) -> None:
        target = QPointF(x, y)
        if self._cursor_pos is None:
            self._cursor_pos = QPointF(target)
        self._cursor_target = target
        self._cursor_alpha = 1.0

    def _tick(self) -> None:
        if not self.isVisible():
            return
        now = time.monotonic()
        dirty = False

        if self._cursor_pos is not None and self._cursor_target is not None:
            dx = self._cursor_target.x() - self._cursor_pos.x()
            dy = self._cursor_target.y() - self._cursor_pos.y()
            if abs(dx) > 0.5 or abs(dy) > 0.5:
                self._cursor_pos = QPointF(
                    self._cursor_pos.x() + dx * 0.35,
                    self._cursor_pos.y() + dy * 0.35,
                )
                dirty = True

        alive: list[_TimedVisual] = []
        for v in self._visuals:
            if v.duration <= 0 or (now - v.created) < v.duration:
                alive.append(v)
                dirty = True
        if len(alive) != len(self._visuals):
            self._visuals = alive
            dirty = True

        if dirty or self._working:
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()

        # Subtle glowing Astral border while actively running
        if self._working:
            pulse = 0.45 + 0.35 * math.sin(now * 3.5)
            pen = QPen(QColor(244, 208, 120, int(130 * pulse)), 3.0)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 10, 10)

        for v in self._visuals:
            age = now - v.created
            fade = 1.0
            if v.duration > 0:
                rem = v.duration - age
                if rem < 0.35:
                    fade = max(0.0, rem / 0.35)

            if v.kind == "ripple":
                progress = min(1.0, age / max(0.01, v.duration))
                radius = 8.0 + 34.0 * progress
                alpha = int(230 * (1.0 - progress))
                p.setPen(QPen(QColor(244, 208, 120, alpha), 3.0))
                p.setBrush(QColor(56, 189, 248, int(alpha * 0.28)))
                p.drawEllipse(QPointF(v.x1, v.y1), radius, radius)
                # Center target dot
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, alpha))
                p.drawEllipse(QPointF(v.x1, v.y1), 4.0, 4.0)

            elif v.kind == "drag":
                alpha = int(220 * fade)
                p.setPen(QPen(QColor(56, 189, 248, alpha), 3.0, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(v.x1, v.y1), QPointF(v.x2, v.y2))
                p.setBrush(QColor(244, 208, 120, alpha))
                p.drawEllipse(QPointF(v.x2, v.y2), 6.0, 6.0)

            elif v.kind == "point":
                alpha = int(235 * fade)
                p.setPen(QPen(QColor(56, 189, 248, alpha), 3.0))
                p.setBrush(QColor(56, 189, 248, int(alpha * 0.16)))
                p.drawEllipse(QPointF(v.x1, v.y1), 24.0, 24.0)

            elif v.kind == "mark":
                alpha = int(235 * fade)
                rect = QRectF(
                    min(v.x1, v.x2),
                    min(v.y1, v.y2),
                    abs(v.x2 - v.x1),
                    abs(v.y2 - v.y1),
                ).adjusted(-6, -6, 6, 6)
                p.setPen(QPen(QColor(244, 208, 120, alpha), 3.0))
                p.setBrush(QColor(244, 208, 120, int(alpha * 0.12)))
                p.drawRoundedRect(rect, 10, 10)

            elif v.kind == "arrow":
                alpha = int(235 * fade)
                p.setPen(QPen(QColor(244, 208, 120, alpha), 3.5))
                p.drawLine(QPointF(v.x1, v.y1), QPointF(v.x2, v.y2))
                ang = math.atan2(v.y2 - v.y1, v.x2 - v.x1)
                head = 14.0
                for side in (-0.5, 0.5):
                    hx = v.x2 - head * math.cos(ang + side)
                    hy = v.y2 - head * math.sin(ang + side)
                    p.drawLine(QPointF(v.x2, v.y2), QPointF(hx, hy))

            elif v.kind == "note":
                alpha = int(240 * fade)
                font = QFont("Microsoft YaHei UI", 11, QFont.Weight.DemiBold)
                p.setFont(font)
                fm = p.fontMetrics()
                box_w = min(320, max(120, fm.horizontalAdvance(v.label) + 26))
                box_h = 36
                bx = min(max(12.0, v.x1), max(12.0, self.width() - box_w - 12.0))
                by = min(max(12.0, v.y1), max(12.0, self.height() - box_h - 12.0))
                box = QRectF(bx, by, box_w, box_h)
                p.setPen(QPen(QColor(244, 208, 120, alpha), 1.5))
                p.setBrush(QColor(11, 16, 32, int(215 * fade)))
                p.drawRoundedRect(box, 10, 10)
                p.setPen(QColor(255, 255, 255, alpha))
                p.drawText(box.adjusted(10, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter, v.label)

            elif v.kind == "key":
                alpha = int(240 * fade)
                font = QFont("Consolas", 12, QFont.Weight.Bold)
                p.setFont(font)
                fm = p.fontMetrics()
                text = f"⌨ {v.label}"
                bw = fm.horizontalAdvance(text) + 32
                bh = 36
                bx = (self.width() - bw) / 2.0
                by = self.height() - bh - 44.0
                box = QRectF(bx, by, bw, bh)
                p.setPen(QPen(QColor(56, 189, 248, alpha), 1.8))
                p.setBrush(QColor(11, 16, 32, int(215 * fade)))
                p.drawRoundedRect(box, 18, 18)
                p.setPen(QColor(244, 208, 120, alpha))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

        # Draw glowing AI virtual cursor when working
        if self._working and self._cursor_pos is not None and self._cursor_alpha > 0.05:
            cx, cy = self._cursor_pos.x(), self._cursor_pos.y()
            path = QPainterPath()
            path.moveTo(cx, cy)
            path.lineTo(cx, cy + 20)
            path.lineTo(cx + 6, cy + 15)
            path.lineTo(cx + 15, cy + 14)
            path.closeSubpath()
            p.setPen(QPen(QColor(255, 255, 255, 235), 1.6))
            p.setBrush(QBrush(QColor(244, 208, 120, 225)))
            p.drawPath(path)

        p.end()
