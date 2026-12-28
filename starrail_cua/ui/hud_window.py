"""Skydive / FlashCUA-style floating glassmorphic HUD capsule window.

Always floats cleanly above Honkai: Star Rail while excluded from screen capture
via `WDA_EXCLUDEFROMCAPTURE`. Lets the player:
  - See live AI status, current thought, RIL command, and latency at a glance.
  - Type real-time natural-language steering commands mid-run (press Enter to inject!).
  - Answer AI `«ask!"..."»` questions immediately.
  - Pause/Resume, Emergency Stop (F12), or toggle the full Control Studio.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..agent_loop import AgentState
from ..win32_input import exclude_window_from_capture


class SkydiveHudWindow(QWidget):
    """Floating Skydive-style live control capsule."""

    steer_submitted = Signal(str)
    pause_toggled = Signal()
    stop_requested = Signal()
    studio_toggled = Signal()

    def __init__(self, exclude_capture: bool = True) -> None:
        super().__init__(None)
        self._exclude_capture = exclude_capture
        self._drag_offset: QPoint | None = None
        self._state = AgentState.IDLE

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(700)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(6)

        # Main dark-glass capsule
        self.capsule = QFrame()
        self.capsule.setObjectName("HudCapsule")
        self.capsule.setStyleSheet(
            """
            QFrame#HudCapsule {
                background-color: rgba(11, 16, 32, 228);
                border: 1px solid rgba(244, 208, 120, 0.55);
                border-radius: 22px;
            }
            QLabel {
                background: transparent;
                color: #E8EFFC;
                font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
            }
            QLineEdit {
                background-color: rgba(21, 31, 58, 220);
                color: #F4F7FF;
                border: 1px solid rgba(90, 122, 186, 0.45);
                border-radius: 14px;
                padding: 5px 12px;
                font-size: 12px;
            }
            QLineEdit:focus {
                border-color: #F4D078;
            }
            QPushButton {
                background-color: rgba(30, 44, 79, 220);
                color: #E6EDF7;
                border: 1px solid rgba(92, 120, 178, 0.5);
                border-radius: 13px;
                padding: 4px 10px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(45, 66, 118, 240);
                border-color: #F4D078;
            }
            QPushButton#StopBtn {
                background-color: rgba(225, 29, 72, 0.35);
                border-color: rgba(251, 113, 133, 0.65);
                color: #FFE4E6;
            }
            QPushButton#StopBtn:hover {
                background-color: rgba(225, 29, 72, 0.6);
            }
            """
        )

        shadow = QGraphicsDropShadowEffect(self.capsule)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.capsule.setGraphicsEffect(shadow)

        cap_layout = QVBoxLayout(self.capsule)
        cap_layout.setContentsMargins(14, 9, 14, 9)
        cap_layout.setSpacing(6)

        # Row 1: Orb + Live Status + Controls
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.orb = QLabel("●")
        self.orb.setStyleSheet("color: #38BDF8; font-size: 14px;")
        top_row.addWidget(self.orb)

        self.title_lbl = QLabel("星穹瞬行")
        self.title_lbl.setStyleSheet("color: #F4D078; font-weight: 700; font-size: 13px;")
        top_row.addWidget(self.title_lbl)

        self.status_lbl = QLabel("待命中 · 输入指令或从控制台启动任务")
        self.status_lbl.setStyleSheet("color: #C7D7F2; font-size: 12px;")
        top_row.addWidget(self.status_lbl, 1)

        self.latency_lbl = QLabel("")
        self.latency_lbl.setStyleSheet("color: #7DD3FC; font-family: Consolas; font-size: 11px;")
        top_row.addWidget(self.latency_lbl)

        self.pause_btn = QPushButton("⏸ 暂停")
        self.pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_btn.clicked.connect(self.pause_toggled.emit)
        top_row.addWidget(self.pause_btn)

        self.stop_btn = QPushButton("⏹ 急停")
        self.stop_btn.setObjectName("StopBtn")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setToolTip("全局急停热键：F12 或 Ctrl+Shift+X")
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        top_row.addWidget(self.stop_btn)

        self.studio_btn = QPushButton("⚙ 面板")
        self.studio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.studio_btn.clicked.connect(self.studio_toggled.emit)
        top_row.addWidget(self.studio_btn)

        cap_layout.addLayout(top_row)

        # Row 2: Skydive live steering bar
        bot_row = QHBoxLayout()
        bot_row.setSpacing(8)

        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText(
            "✦ Skydive 实时指挥：输入指令按回车（如「帮我清完日常」「别打这只怪绕过去」「跳过这段对话」）"
        )
        self.input_box.returnPressed.connect(self._on_submit)
        bot_row.addWidget(self.input_box, 1)

        self.send_btn = QPushButton("发送 ↵")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self._on_submit)
        bot_row.addWidget(self.send_btn)

        cap_layout.addLayout(bot_row)
        root.addWidget(self.capsule)

        # Secondary chip for live RIL / AI Question (hidden when empty)
        self.chip = QLabel("")
        self.chip.setWordWrap(True)
        self.chip.setVisible(False)
        self.chip.setStyleSheet(
            """
            QLabel {
                background-color: rgba(15, 23, 45, 230);
                border: 1px solid rgba(56, 189, 248, 0.5);
                border-radius: 12px;
                color: #E0F2FE;
                padding: 7px 14px;
                font-size: 12px;
            }
            """
        )
        root.addWidget(self.chip)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.apply_capture_exclusion(self._exclude_capture)

    def apply_capture_exclusion(self, exclude: bool) -> None:
        self._exclude_capture = exclude
        try:
            exclude_window_from_capture(int(self.winId()), exclude)
        except Exception:
            pass

    def position_top_center(self) -> None:
        screen = self.screen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.left() + (geo.width() - self.width()) // 2
        y = geo.top() + 14
        self.move(x, y)

    def _on_submit(self) -> None:
        text = self.input_box.text().strip()
        if not text:
            return
        self.input_box.clear()
        self.steer_submitted.emit(text)

    def update_state(self, state: AgentState, message: str) -> None:
        self._state = state
        colors = {
            AgentState.IDLE: "#38BDF8",
            AgentState.RUNNING: "#34D399",
            AgentState.PAUSED: "#FBBF24",
            AgentState.WAITING_USER: "#F59E0B",
            AgentState.ERROR: "#FB7185",
        }
        self.orb.setStyleSheet(f"color: {colors.get(state, '#38BDF8')}; font-size: 14px;")
        self.status_lbl.setText(message[:68] + ("…" if len(message) > 68 else ""))
        self.pause_btn.setText("▶ 继续" if state in (AgentState.PAUSED, AgentState.WAITING_USER) else "⏸ 暂停")
        self.pause_btn.setEnabled(state != AgentState.IDLE)
        if state == AgentState.IDLE:
            self.chip.setVisible(False)
            self.latency_lbl.setText("")

    def update_live_stream(self, thought: str, ril: str, ttft_ms: float = 0.0) -> None:
        if ttft_ms > 0:
            self.latency_lbl.setText(f"{ttft_ms:.0f}ms")
        parts = []
        if thought:
            parts.append(thought.replace("\n", " ")[:60])
        if ril:
            parts.append(ril)
        if parts:
            self.chip.setStyleSheet(
                """
                QLabel {
                    background-color: rgba(15, 23, 45, 225);
                    border: 1px solid rgba(56, 189, 248, 0.45);
                    border-radius: 12px;
                    color: #E0F2FE;
                    padding: 6px 14px;
                    font-size: 12px;
                }
                """
            )
            self.chip.setText("  ·  ".join(parts))
            self.chip.setVisible(True)
            self.adjustSize()

    def show_question(self, question: str) -> None:
        self.chip.setStyleSheet(
            """
            QLabel {
                background-color: rgba(69, 26, 3, 238);
                border: 1px solid #FBBF24;
                border-radius: 12px;
                color: #FEF3C7;
                padding: 8px 14px;
                font-size: 13px;
                font-weight: 600;
            }
            """
        )
        self.chip.setText(f"❓ AI 请求决策：{question}（请直接在上方输入框回复后按回车继续）")
        self.chip.setVisible(True)
        self.adjustSize()
        self.input_box.setFocus()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)
