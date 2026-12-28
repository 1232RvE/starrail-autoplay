"""Embedded Interactive Cloud Browser Panel for StarRail FlashCUA.

Provides a zero-intrusion UI around `IsolatedBrowserHost`:
  - Launch/close persistent Edge/Chrome instance pointing to 《云·星穹铁道》 (`sr.mihoyo.com/cloud/`).
  - One-click switch between Foreground (for one-time MiHoYo login / manual takeover)
    and Off-Screen Background (zero screen footprint, zero local mouse/keyboard interference).
  - Live embedded game canvas with FlashCUA click ripples / annotations + optional direct
    mouse/wheel pass-through into the background browser!
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..agent_loop import OverlayEvent
from ..browser_runtime import DEFAULT_CLOUD_URL, IsolatedBrowserHost
from ..screen_capture import CapturedFrame


@dataclass
class _CanvasVisual:
    kind: str
    created: float
    duration: float
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    label: str = ""


class InteractiveBrowserCanvas(QWidget):
    """Live 16:9 embedded cloud-game viewport with full mouse/drag/keyboard pass-through."""

    clicked_norm = Signal(float, float, str)     # (nx 0..1, ny 0..1, button)
    dragged_norm = Signal(float, float, float, float)  # (nx1, ny1, nx2, ny2)
    scrolled_norm = Signal(int, float, float)    # (steps, nx, ny)
    key_pressed = Signal(str, str)               # (special_key, text)

    def __init__(self) -> None:
        super().__init__()
        self._pixmap: QPixmap | None = None
        self._frame_w: int = 1280
        self._frame_h: int = 720
        self._visuals: list[_CanvasVisual] = []
        self._direct_control: bool = True
        self._drag_start: tuple[float, float] | None = None
        self._placeholder_text = (
            "点击上方「▶ 启动应用内云游戏」即可在软件内直接运行《云·星穹铁道》\n\n"
            "✦ 不弹外部浏览器窗口 · 不占本机鼠标键盘 · 支持直接在画面内点击/拖拽/打字 ✦"
        )
        self.setMinimumSize(640, 360)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self._anim = QTimer(self)
        self._anim.setInterval(33)
        self._anim.timeout.connect(self._tick)
        self._anim.start()

    def set_direct_control(self, enabled: bool) -> None:
        self._direct_control = enabled
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)

    def set_frame(self, frame: CapturedFrame) -> None:
        self._frame_w = max(1, frame.full_w)
        self._frame_h = max(1, frame.full_h)
        qimg = QImage(
            frame.preview_rgb,
            frame.preview_w,
            frame.preview_h,
            frame.preview_w * 3,
            QImage.Format.Format_RGB888,
        ).copy()
        self._pixmap = QPixmap.fromImage(qimg)
        self.update()

    def clear_frame(self) -> None:
        self._pixmap = None
        self._visuals.clear()
        self.update()

    def add_overlay_event(self, ev: OverlayEvent) -> None:
        now = time.monotonic()
        fw = float(self._frame_w)
        fh = float(self._frame_h)
        if ev.kind == "clear":
            self._visuals.clear()
        elif ev.kind == "click":
            self._visuals.append(
                _CanvasVisual("ripple", now, 0.9, ev.x1 / fw, ev.y1 / fh, label=ev.label)
            )
        elif ev.kind == "drag":
            self._visuals.append(
                _CanvasVisual("drag", now, 1.3, ev.x1 / fw, ev.y1 / fh, ev.x2 / fw, ev.y2 / fh)
            )
        elif ev.kind in ("point", "mark", "arrow"):
            self._visuals.append(
                _CanvasVisual(ev.kind, now, 5.0, ev.x1 / fw, ev.y1 / fh, ev.x2 / fw, ev.y2 / fh)
            )
        elif ev.kind == "note":
            self._visuals.append(
                _CanvasVisual("note", now, 10.0, ev.x1 / fw, ev.y1 / fh, label=ev.label)
            )
        elif ev.kind == "key":
            self._visuals = [v for v in self._visuals if v.kind != "key"]
            self._visuals.append(_CanvasVisual("key", now, 1.6, label=ev.label))
        self.update()

    def _draw_rect(self) -> QRect:
        """Compute aspect-preserving 16:9 target rectangle inside widget."""
        w, h = self.width(), self.height()
        aspect = self._frame_w / max(1, self._frame_h)
        if w / max(1, h) > aspect:
            dh = h
            dw = int(round(dh * aspect))
        else:
            dw = w
            dh = int(round(dw / aspect))
        dx = (w - dw) // 2
        dy = (h - dh) // 2
        return QRect(dx, dy, dw, dh)

    def _tick(self) -> None:
        if not self._visuals:
            return
        now = time.monotonic()
        self._visuals = [v for v in self._visuals if (now - v.created) < v.duration]
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Background frame
        p.fillRect(self.rect(), QColor("#070B16"))
        p.setPen(QPen(QColor("#233256"), 1.0))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)

        if self._pixmap is None:
            p.setPen(QColor("#8CA0C4"))
            p.setFont(QFont("Microsoft YaHei UI", 12))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder_text)
            p.end()
            return

        target = self._draw_rect()
        p.drawPixmap(target, self._pixmap)

        now = time.monotonic()
        for v in self._visuals:
            age = now - v.created
            fade = max(0.0, min(1.0, (v.duration - age) / 0.35))
            px1 = target.left() + v.x1 * target.width()
            py1 = target.top() + v.y1 * target.height()
            px2 = target.left() + v.x2 * target.width()
            py2 = target.top() + v.y2 * target.height()

            if v.kind == "ripple":
                prog = min(1.0, age / max(0.01, v.duration))
                rad = 6.0 + 26.0 * prog
                alpha = int(235 * (1.0 - prog))
                p.setPen(QPen(QColor(244, 208, 120, alpha), 2.5))
                p.setBrush(QColor(56, 189, 248, int(alpha * 0.25)))
                p.drawEllipse(QPointF(px1, py1), rad, rad)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, alpha))
                p.drawEllipse(QPointF(px1, py1), 3.5, 3.5)
            elif v.kind == "drag":
                alpha = int(230 * fade)
                p.setPen(QPen(QColor(56, 189, 248, alpha), 2.5, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(px1, py1), QPointF(px2, py2))
            elif v.kind == "point":
                alpha = int(235 * fade)
                p.setPen(QPen(QColor(56, 189, 248, alpha), 2.5))
                p.setBrush(QColor(56, 189, 248, int(alpha * 0.16)))
                p.drawEllipse(QPointF(px1, py1), 18.0, 18.0)
            elif v.kind == "mark":
                alpha = int(235 * fade)
                r = QRectF(min(px1, px2), min(py1, py2), abs(px2 - px1), abs(py2 - py1))
                p.setPen(QPen(QColor(244, 208, 120, alpha), 2.5))
                p.setBrush(QColor(244, 208, 120, int(alpha * 0.12)))
                p.drawRoundedRect(r, 8, 8)
            elif v.kind == "arrow":
                alpha = int(235 * fade)
                p.setPen(QPen(QColor(244, 208, 120, alpha), 3.0))
                p.drawLine(QPointF(px1, py1), QPointF(px2, py2))
                ang = math.atan2(py2 - py1, px2 - px1)
                for s in (-0.5, 0.5):
                    p.drawLine(
                        QPointF(px2, py2),
                        QPointF(px2 - 12 * math.cos(ang + s), py2 - 12 * math.sin(ang + s)),
                    )
            elif v.kind == "note":
                alpha = int(240 * fade)
                p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
                box = QRectF(
                    min(px1, target.right() - 220),
                    min(py1, target.bottom() - 36),
                    210,
                    32,
                )
                p.setPen(QPen(QColor(244, 208, 120, alpha), 1.5))
                p.setBrush(QColor(11, 16, 32, int(220 * fade)))
                p.drawRoundedRect(box, 8, 8)
                p.setPen(QColor(255, 255, 255, alpha))
                p.drawText(box.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, v.label)
            elif v.kind == "key":
                alpha = int(240 * fade)
                p.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
                txt = f"⌨ {v.label}"
                bw = p.fontMetrics().horizontalAdvance(txt) + 28
                box = QRectF(
                    target.center().x() - bw / 2,
                    target.bottom() - 44,
                    bw,
                    30,
                )
                p.setPen(QPen(QColor(56, 189, 248, alpha), 1.5))
                p.setBrush(QColor(11, 16, 32, int(220 * fade)))
                p.drawRoundedRect(box, 14, 14)
                p.setPen(QColor(244, 208, 120, alpha))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, txt)

        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus()
        if not self._direct_control or self._pixmap is None:
            return
        target = self._draw_rect()
        pos = event.position()
        if not target.contains(int(pos.x()), int(pos.y())):
            return
        nx = (pos.x() - target.left()) / max(1, target.width())
        ny = (pos.y() - target.top()) / max(1, target.height())
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = (nx, ny)
        else:
            self.clicked_norm.emit(nx, ny, "right")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._direct_control or self._pixmap is None or self._drag_start is None:
            self._drag_start = None
            return
        sx, sy = self._drag_start
        self._drag_start = None
        target = self._draw_rect()
        pos = event.position()
        nx = max(0.0, min(1.0, (pos.x() - target.left()) / max(1, target.width())))
        ny = max(0.0, min(1.0, (pos.y() - target.top()) / max(1, target.height())))
        dist = math.hypot((nx - sx) * self._frame_w, (ny - sy) * self._frame_h)
        if dist >= 16.0:
            self.dragged_norm.emit(sx, sy, nx, ny)
        else:
            self.clicked_norm.emit(nx, ny, "left")

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if not self._direct_control or self._pixmap is None:
            return
        qt_map = {
            Qt.Key.Key_Return: "return",
            Qt.Key.Key_Enter: "return",
            Qt.Key.Key_Backspace: "backspace",
            Qt.Key.Key_Delete: "delete",
            Qt.Key.Key_Tab: "tab",
            Qt.Key.Key_Escape: "esc",
            Qt.Key.Key_Space: "space",
            Qt.Key.Key_Left: "left",
            Qt.Key.Key_Right: "right",
            Qt.Key.Key_Up: "up",
            Qt.Key.Key_Down: "down",
            Qt.Key.Key_F1: "f1",
            Qt.Key.Key_F2: "f2",
            Qt.Key.Key_F3: "f3",
            Qt.Key.Key_F4: "f4",
        }
        special = qt_map.get(event.key(), "")
        txt = event.text() or ""
        if special:
            self.key_pressed.emit(special, "")
            event.accept()
        elif txt and txt.isprintable():
            self.key_pressed.emit("", txt)
            event.accept()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if not self._direct_control or self._pixmap is None:
            return
        target = self._draw_rect()
        pos = event.position()
        if not target.contains(int(pos.x()), int(pos.y())):
            return
        nx = (pos.x() - target.left()) / max(1, target.width())
        ny = (pos.y() - target.top()) / max(1, target.height())
        steps = 1 if event.angleDelta().y() > 0 else -1
        self.scrolled_norm.emit(steps, nx, ny)


class CloudBrowserPanel(QWidget):
    """Built-in Cloud Star Rail browser management & live preview tab."""

    status_changed = Signal(bool, str)  # (running, summary)
    _launch_finished = Signal(bool, str)
    _preview_ready = Signal(object)

    def __init__(self, browser_host: IsolatedBrowserHost, default_url: str = DEFAULT_CLOUD_URL) -> None:
        super().__init__()
        self.browser = browser_host
        self._busy_preview = False

        self._launch_finished.connect(self._on_launch_done)
        self._preview_ready.connect(self._on_preview_ready)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Row 1: URL & Launch Bar
        bar1 = QFrame()
        bar1.setObjectName("Card")
        b1 = QHBoxLayout(bar1)
        b1.setContentsMargins(10, 8, 10, 8)
        b1.setSpacing(8)

        b1.addWidget(QLabel("云游戏网址："))
        self.url_edit = QLineEdit(default_url)
        self.url_edit.returnPressed.connect(self._navigate_now)
        b1.addWidget(self.url_edit, 1)

        btn_hsr_cloud = QPushButton("《云·星穹铁道》官网")
        btn_hsr_cloud.clicked.connect(self._preset_cloud_hsr)
        b1.addWidget(btn_hsr_cloud)

        btn_go = QPushButton("前往")
        btn_go.clicked.connect(self._navigate_now)
        b1.addWidget(btn_go)

        btn_reload = QPushButton("刷新")
        btn_reload.clicked.connect(self._reload_now)
        b1.addWidget(btn_reload)
        root.addWidget(bar1)

        # Row 2: Background Isolation & Controls
        bar2 = QHBoxLayout()
        bar2.setSpacing(8)

        self.start_btn = QPushButton("▶ 启动应用内云游戏")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.clicked.connect(lambda: self.launch_browser(headless=True))
        bar2.addWidget(self.start_btn)

        self.stop_btn = QPushButton("⏹ 关闭引擎")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.close_browser)
        bar2.addWidget(self.stop_btn)

        self.mute_chk = QCheckBox("静音运行")
        self.mute_chk.setChecked(self.browser.cfg.browser_mute_audio)
        bar2.addWidget(self.mute_chk)

        self.direct_chk = QCheckBox("应用内画面直控（点击/拖拽/打字）")
        self.direct_chk.setChecked(True)
        self.direct_chk.setToolTip("直接在下方内嵌画面中点击、拖拽和键盘输入控制《云·星穹铁道》，绝不弹出外部浏览器")
        self.direct_chk.toggled.connect(lambda v: self.canvas.set_direct_control(v))
        bar2.addWidget(self.direct_chk)

        bar2.addStretch(1)

        self.state_pill = QLabel("○ 内置云游戏引擎未启动")
        self.state_pill.setObjectName("BadgeWarn")
        bar2.addWidget(self.state_pill)
        root.addLayout(bar2)

        # Live Canvas
        self.canvas = InteractiveBrowserCanvas()
        self.canvas.clicked_norm.connect(self._on_canvas_click)
        self.canvas.dragged_norm.connect(self._on_canvas_drag)
        self.canvas.scrolled_norm.connect(self._on_canvas_scroll)
        self.canvas.key_pressed.connect(self._on_canvas_key)
        root.addWidget(self.canvas, 1)

        # Onboarding tip strip
        tip = QLabel(
            "💡 纯应用内模式：① 点击「▶ 启动应用内云游戏」无弹窗启动内置内核加载《云·星穹铁道》 "
            "→ ② 直接在上方内嵌画面中点击/打字完成首次米哈游登录（登录态持久保存在 browser_profile/） "
            "→ ③ 切到任务中心启动日常/周常/4.8过任务/深渊/货币战争，全程不弹外部浏览器、不占本机键鼠！"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet(
            "background-color: #111A30; border: 1px solid #243357; border-radius: 8px; "
            "padding: 8px 12px; color: #9BB4DC; font-size: 12px;"
        )
        root.addWidget(tip)

        # Live embedded viewport refresh (~6 FPS when viewing this tab)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(160)
        self._poll_timer.timeout.connect(self._poll_preview_frame)
        self._poll_timer.start()

    def _preset_cloud_hsr(self) -> None:
        self.url_edit.setText(DEFAULT_CLOUD_URL)
        if self.browser.is_running:
            self._navigate_now()

    def launch_browser(self, headless: bool = True) -> None:
        if self.browser.is_running:
            return
        self.start_btn.setEnabled(False)
        self.state_pill.setText("⏳ 正在无弹窗启动内置云游戏引擎…")
        url = self.url_edit.text().strip() or DEFAULT_CLOUD_URL
        muted = self.mute_chk.isChecked()

        def _worker() -> None:
            ok, msg = self.browser.start(url=url, background=True, muted=muted, headless=headless)
            self._launch_finished.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_launch_done(self, ok: bool, msg: str) -> None:
        self.start_btn.setEnabled(not ok)
        self.stop_btn.setEnabled(ok)
        self._refresh_pill(ok, msg)
        self.status_changed.emit(ok, msg)

    def close_browser(self) -> None:
        self.stop_btn.setEnabled(False)

        def _worker() -> None:
            self.browser.stop()
            self._launch_finished.emit(False, "内置云游戏引擎已关闭")

        threading.Thread(target=_worker, daemon=True).start()
        self.canvas.clear_frame()

    def _navigate_now(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            return
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
            self.url_edit.setText(url)
        if not self.browser.is_running:
            self.launch_browser()
            return
        threading.Thread(target=lambda: self._safe_run(lambda: self.browser.navigate(url)), daemon=True).start()

    def _reload_now(self) -> None:
        if self.browser.is_running:
            threading.Thread(target=lambda: self._safe_run(self.browser.reload), daemon=True).start()

    def _set_background(self, background: bool) -> None:
        if not self.browser.is_running:
            return

        def _worker() -> None:
            self._safe_run(lambda: self.browser.set_background_mode(background))

        threading.Thread(target=_worker, daemon=True).start()
        mode_txt = (
            f"● 后台隐身挂机中 ({self.browser.channel_label}) · 不占键鼠"
            if background
            else f"● 前台显示中 ({self.browser.channel_label}) · 可手动登录"
        )
        self._refresh_pill(True, mode_txt)

    def _refresh_pill(self, ok: bool, text: str) -> None:
        self.state_pill.setText(text)
        self.state_pill.setObjectName("BadgeOk" if ok else "BadgeWarn")
        self.state_pill.style().unpolish(self.state_pill)
        self.state_pill.style().polish(self.state_pill)

    def _poll_preview_frame(self) -> None:
        if not self.isVisible() or not self.browser.is_running or self._busy_preview:
            return
        self._busy_preview = True

        def _worker() -> None:
            try:
                frame = self.browser.capture()
                self._preview_ready.emit(frame)
            except Exception:
                self._busy_preview = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_preview_ready(self, frame: CapturedFrame) -> None:
        self._busy_preview = False
        self.canvas.set_frame(frame)

    def push_agent_frame(self, frame: CapturedFrame) -> None:
        self.canvas.set_frame(frame)

    def push_overlay_event(self, ev: OverlayEvent) -> None:
        self.canvas.add_overlay_event(ev)

    def _on_canvas_click(self, nx: float, ny: float, button: str) -> None:
        if not self.browser.is_running:
            return
        x = int(round(nx * self.browser.cfg.capture_width))
        y = int(round(ny * self.browser.cfg.capture_height))
        self.canvas.add_overlay_event(OverlayEvent(kind="click", x1=x, y1=y, label=button))
        threading.Thread(
            target=lambda: self._safe_run(lambda: self.browser.click(x, y, button=button)),
            daemon=True,
        ).start()

    def _on_canvas_drag(self, nx1: float, ny1: float, nx2: float, ny2: float) -> None:
        if not self.browser.is_running:
            return
        w, h = self.browser.cfg.capture_width, self.browser.cfg.capture_height
        x1, y1, x2, y2 = int(round(nx1 * w)), int(round(ny1 * h)), int(round(nx2 * w)), int(round(ny2 * h))
        self.canvas.add_overlay_event(OverlayEvent(kind="drag", x1=x1, y1=y1, x2=x2, y2=y2))
        threading.Thread(
            target=lambda: self._safe_run(lambda: self.browser.drag(x1, y1, x2, y2)),
            daemon=True,
        ).start()

    def _on_canvas_key(self, special: str, text: str) -> None:
        if not self.browser.is_running:
            return
        if special:
            threading.Thread(
                target=lambda: self._safe_run(lambda: self.browser.tap_keys([special])),
                daemon=True,
            ).start()
        elif text:
            threading.Thread(
                target=lambda: self._safe_run(lambda: self.browser.type_text(text)),
                daemon=True,
            ).start()

    def _on_canvas_scroll(self, steps: int, nx: float, ny: float) -> None:
        if not self.browser.is_running:
            return
        x = int(round(nx * self.browser.cfg.capture_width))
        y = int(round(ny * self.browser.cfg.capture_height))
        threading.Thread(
            target=lambda: self._safe_run(lambda: self.browser.scroll(steps, x, y)),
            daemon=True,
        ).start()

    @staticmethod
    def _safe_run(fn) -> None:
        try:
            fn()
        except Exception:
            pass
