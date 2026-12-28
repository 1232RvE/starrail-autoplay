"""Astral Express Control Studio — Main desktop window for StarRail FlashCUA.

4 integrated tabs:
  1. 任务中心 (Mission Control): One-click Daily/Weekly/Story/Event/Skydive cards,
     HSR parameter panel, and multi-task queue runner.
  2. 提示词工坊 (Prompt Studio): View, edit, preview, create, and reset the Core System
     Prompt and every Honkai: Star Rail task prompt.
  3. 实时监视器 (Live Monitor): Live game vision preview, FlashCUA latency breakdown
     (capture ms / TTFT ms / total ms / tokens), streaming RIL action log, and live steering.
  4. AI 与引擎设置 (AI & Engine): Multi-provider VLM presets, connection test, coordinate
     system selector, FlashCUA context compaction & static-frame token saver settings.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from ..agent_loop import AgentCallbacks, AgentState, OverlayEvent, StarRailAgentEngine
from ..config import AppConfig, PROVIDER_PRESETS
from ..prompts import PromptLibrary, TaskPreset
from ..screen_capture import CapturedFrame
from ..win32_input import (
    EmergencyHotkeyWatcher,
    find_game_window,
    is_admin,
    relaunch_as_admin,
)
from .browser_panel import CloudBrowserPanel
from .hud_window import SkydiveHudWindow
from .overlay_window import VisualOverlayWindow
from .styles import STUDIO_QSS


class _AgentSignalBridge(QObject):
    """Marshals background engine callbacks safely onto the Qt main thread."""

    state_changed = Signal(object, str)
    frame_captured = Signal(object, bool)
    partial_stream = Signal(str, str)
    turn_completed = Signal(dict)
    overlay_event = Signal(object)
    user_asked = Signal(str)
    log_message = Signal(str, str)
    task_progress = Signal(int, int, str)
    memory_updated = Signal(str, int)
    conn_test_done = Signal(bool, str)
    emergency_triggered = Signal(str)


class StudioWindow(QMainWindow):
    """Main control window coordinating the Engine, Skydive HUD, and Overlay."""

    CORE_PROMPT_KEY = "__CORE_SYSTEM__"

    def __init__(self, config: AppConfig, prompts: PromptLibrary) -> None:
        super().__init__()
        self.config = config
        self.prompts = prompts
        self._current_prompt_key: str = self.CORE_PROMPT_KEY
        self._selected_category: str = "全部"

        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(1240, 820)
        self.setStyleSheet(STUDIO_QSS)

        # Cross-thread signal bridge
        self.bridge = _AgentSignalBridge()
        self.bridge.state_changed.connect(self._on_agent_state)
        self.bridge.frame_captured.connect(self._on_frame_captured)
        self.bridge.partial_stream.connect(self._on_partial_stream)
        self.bridge.turn_completed.connect(self._on_turn_completed)
        self.bridge.overlay_event.connect(self._on_overlay_event)
        self.bridge.user_asked.connect(self._on_user_asked)
        self.bridge.log_message.connect(self._on_log_message)
        self.bridge.task_progress.connect(self._on_task_progress)
        self.bridge.memory_updated.connect(self._on_memory_updated)
        self.bridge.conn_test_done.connect(self._on_conn_test_done)
        self.bridge.emergency_triggered.connect(self._on_emergency_stop)

        # Companion Skydive HUD + Click-Through Visual Overlay
        self.overlay = VisualOverlayWindow(exclude_capture=self.config.engine.exclude_from_capture)
        self.hud = SkydiveHudWindow(exclude_capture=self.config.engine.exclude_from_capture)
        self.hud.steer_submitted.connect(self._on_steer_submitted)
        self.hud.pause_toggled.connect(self._toggle_pause)
        self.hud.stop_requested.connect(self._stop_agent)
        self.hud.studio_toggled.connect(self._toggle_studio_visibility)

        # Agent execution engine
        callbacks = AgentCallbacks(
            on_state=self.bridge.state_changed.emit,
            on_frame=self.bridge.frame_captured.emit,
            on_partial=self.bridge.partial_stream.emit,
            on_turn=self.bridge.turn_completed.emit,
            on_overlay=self.bridge.overlay_event.emit,
            on_ask=self.bridge.user_asked.emit,
            on_log=self.bridge.log_message.emit,
            on_task_progress=self.bridge.task_progress.emit,
            on_memory_updated=self.bridge.memory_updated.emit,
        )
        self.engine = StarRailAgentEngine(self.config, self.prompts, callbacks=callbacks)

        # Global emergency hotkey watcher (F12 / Ctrl+Shift+X)
        self.hotkey_watcher = EmergencyHotkeyWatcher(
            on_trigger=lambda hk: self.bridge.emergency_triggered.emit(hk),
            hotkey=self.config.engine.emergency_hotkey,
        )
        self.hotkey_watcher.start()

        # Build UI
        self._build_ui()
        self._load_config_into_ui()
        self._refresh_task_cards()
        self._refresh_prompt_list()
        self._refresh_game_window_status()

        # Restore default queue
        for tid in self.config.last_task_ids:
            if self.prompts.get_task(tid):
                self._add_to_queue(tid)

        # Show Skydive HUD if enabled
        if self.config.engine.show_hud:
            self.hud.position_top_center()
            self.hud.show()

        # Periodic game-window presence check (every 3s)
        self._win_timer = QTimer(self)
        self._win_timer.setInterval(3000)
        self._win_timer.timeout.connect(self._refresh_game_window_status)
        self._win_timer.start()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Header Bar
        header = QFrame()
        header.setObjectName("HeaderBar")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(18, 12, 18, 12)
        h_layout.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel("✦ 星穹瞬行 · StarRail FlashCUA")
        title_lbl.setObjectName("AppTitle")
        sub_lbl = QLabel("FlashCUA RIL 实时视觉引擎 × Skydive 悬浮操控 · 《崩坏：星穹铁道》全自动 AI 助手")
        sub_lbl.setObjectName("AppSub")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        h_layout.addLayout(title_col)
        h_layout.addStretch(1)

        self.mode_combo = QComboBox()
        self.mode_combo.setMinimumWidth(235)
        self.mode_combo.addItem("🌐 内置云浏览器（不占键鼠）", "browser_cloud")
        self.mode_combo.addItem("🖥 本地客户端 (StarRail.exe)", "desktop_native")
        self.mode_combo.currentIndexChanged.connect(self._on_runtime_mode_changed)
        h_layout.addWidget(self.mode_combo)

        self.game_badge = QLabel("○ 检测运行环境…")
        self.game_badge.setObjectName("BadgeWarn")
        h_layout.addWidget(self.game_badge)

        self.admin_badge = QLabel("🛡 管理员已就绪" if is_admin() else "⚠ 非管理员模式")
        self.admin_badge.setObjectName("BadgeOk" if is_admin() else "BadgeWarn")
        h_layout.addWidget(self.admin_badge)

        self.admin_btn = QPushButton("以管理员重启")
        self.admin_btn.setObjectName("AccentBtn")
        self.admin_btn.setToolTip("仅「本地 PC 客户端模式」需管理员提权；「内置云游戏浏览器模式」无需管理员权限！")
        self.admin_btn.clicked.connect(self._request_admin_restart)
        self.admin_btn.setVisible(not is_admin())
        h_layout.addWidget(self.admin_btn)

        self.dry_run_chk = QCheckBox("干跑演练")
        self.dry_run_chk.setToolTip("开启后仅在透明覆盖层高亮 AI 准备点击的位置，不发送真实键鼠输入，适合安全测试提示词")
        self.dry_run_chk.toggled.connect(self._on_dry_run_toggled)
        h_layout.addWidget(self.dry_run_chk)

        self.hud_toggle_btn = QPushButton("悬浮胶囊")
        self.hud_toggle_btn.setCheckable(True)
        self.hud_toggle_btn.setChecked(self.config.engine.show_hud)
        self.hud_toggle_btn.clicked.connect(self._toggle_hud)
        h_layout.addWidget(self.hud_toggle_btn)

        main_layout.addWidget(header)

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        main_layout.addWidget(self.tabs, 1)

        self.browser_panel = CloudBrowserPanel(
            self.engine.browser_host,
            default_url=self.config.engine.cloud_url,
        )
        self.browser_panel.status_changed.connect(self._on_browser_status_changed)

        self.tabs.addTab(self._build_mission_tab(), "🚀 任务中心")
        self.tabs.addTab(self.browser_panel, "🌐 内置云游戏浏览器")
        self.tabs.addTab(self._build_prompt_tab(), "📝 提示词工坊")
        self.tabs.addTab(self._build_monitor_tab(), "👁 实时监视器")
        self.tabs.addTab(self._build_settings_tab(), "⚙ AI 与引擎配置")

        # Bottom Status Bar
        footer = QFrame()
        footer.setStyleSheet("background-color: #0F1629; border-top: 1px solid #1F2C4C;")
        f_layout = QHBoxLayout(footer)
        f_layout.setContentsMargins(16, 6, 16, 6)
        self.footer_status = QLabel("状态：待命中 · 按 F12 或 Ctrl+Shift+X 可随时全局急停")
        self.footer_status.setObjectName("MutedLabel")
        f_layout.addWidget(self.footer_status, 1)

        self.footer_tokens = QLabel("累计消耗：0 Tokens")
        self.footer_tokens.setStyleSheet("color: #7DD3FC; font-family: Consolas; font-size: 12px;")
        f_layout.addWidget(self.footer_tokens)
        main_layout.addWidget(footer)

    # ---------------- Tab 1: Mission Control ----------------
    def _build_mission_tab(self) -> QWidget:
        page = QWidget()
        root = QHBoxLayout(page)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        # Left column: Category filter + Task cards
        left = QVBoxLayout()
        left.setSpacing(10)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(8)
        self.cat_group = QButtonGroup(self)
        self.cat_group.setExclusive(True)
        for cat in ("全部", "日常", "周常", "剧情", "活动", "自由", "自定义"):
            btn = QPushButton(cat)
            btn.setObjectName("CatPill")
            btn.setCheckable(True)
            if cat == "全部":
                btn.setChecked(True)
            btn.clicked.connect(lambda _c, c=cat: self._select_category(c))
            self.cat_group.addButton(btn)
            cat_row.addWidget(btn)
        cat_row.addStretch(1)
        left.addLayout(cat_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards_container = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(2, 2, 8, 2)
        self.cards_layout.setSpacing(10)
        scroll.setWidget(self.cards_container)
        left.addWidget(scroll, 1)

        root.addLayout(left, 3)

        # Right column: Quick HSR Preferences + Task Queue + Launch buttons
        right = QVBoxLayout()
        right.setSpacing(10)

        pref_box = QGroupBox("崩铁任务参数（自动注入提示词）")
        pf = QFormLayout(pref_box)
        pf.setSpacing(8)

        self.pref_stamina_target = QLineEdit()
        self.pref_stamina_target.setPlaceholderText("例：侵蚀隧洞·睿治之径 / 拟造花萼（赤）毁灭之蕾")
        pf.addRow("清体力副本：", self.pref_stamina_target)

        self.pref_stamina_runs = QLineEdit()
        self.pref_stamina_runs.setPlaceholderText("例：清空当前开拓力 / 刷 3 次")
        pf.addRow("刷取范围：", self.pref_stamina_runs)

        self.pref_story_mode = QComboBox()
        self.pref_story_mode.setEditable(True)
        self.pref_story_mode.addItems(
            [
                "极速推进模式（优先点击右上角跳过按钮；无跳过时高频推进对话，自动选择选项）",
                "沉浸协助模式（自动推进常规对话，遇到关键分支选项时弹窗询问玩家）",
            ]
        )
        pf.addRow("剧情模式：", self.pref_story_mode)

        self.pref_universe_mode = QComboBox()
        self.pref_universe_mode.setEditable(True)
        self.pref_universe_mode.addItems(
            [
                "差分宇宙 · 周期演算（优先拿满每周积分奖励）",
                "差分宇宙 · 常规演算（刷取周常积分与图鉴）",
                "模拟宇宙 · 常规世界刷取",
            ]
        )
        pf.addRow("宇宙模式：", self.pref_universe_mode)

        self.pref_echo_target = QLineEdit()
        pf.addRow("历战余响：", self.pref_echo_target)

        self.pref_currency_war = QLineEdit()
        pf.addRow("货币战争：", self.pref_currency_war)

        self.pref_abyss_strategy = QLineEdit()
        pf.addRow("深渊攻坚：", self.pref_abyss_strategy)

        self.pref_cloud_queue = QComboBox()
        self.pref_cloud_queue.setEditable(True)
        self.pref_cloud_queue.addItems(
            [
                "优先点击「普通队列」（消耗免费时长，省星云币）；若普通队列未出现或无需排队则直接进入",
                "优先点击「星云币时长快速通道队列」（<15秒极速进游，消耗星云币时长）",
            ]
        )
        pf.addRow("云游排队：", self.pref_cloud_queue)

        self.pref_event_focus = QLineEdit()
        pf.addRow("活动策略：", self.pref_event_focus)

        chk_row = QHBoxLayout()
        self.pref_borrow_support = QCheckBox("优先借支援")
        self.pref_allow_fuel = QCheckBox("允许吃燃料")
        self.pref_allow_reserve = QCheckBox("允许用后备体力")
        chk_row.addWidget(self.pref_borrow_support)
        chk_row.addWidget(self.pref_allow_fuel)
        chk_row.addWidget(self.pref_allow_reserve)
        pf.addRow("体力/支援：", chk_row)

        self.adhoc_input = QLineEdit()
        self.adhoc_input.setPlaceholderText("可选：本次附加指令（如「先领邮箱再刷流萤遗器本」）")
        pf.addRow("本次附言：", self.adhoc_input)

        save_pref_btn = QPushButton("保存任务参数")
        save_pref_btn.clicked.connect(self._save_hsr_prefs)
        pf.addRow("", save_pref_btn)
        right.addWidget(pref_box)

        # Queue Panel
        q_box = QGroupBox("一条龙任务队列")
        ql = QVBoxLayout(q_box)
        ql.setSpacing(8)

        self.queue_list = QListWidget()
        self.queue_list.setMinimumHeight(130)
        ql.addWidget(self.queue_list, 1)

        q_tools = QHBoxLayout()
        btn_up = QPushButton("上移")
        btn_up.clicked.connect(lambda: self._move_queue_item(-1))
        btn_dn = QPushButton("下移")
        btn_dn.clicked.connect(lambda: self._move_queue_item(1))
        btn_rm = QPushButton("移除")
        btn_rm.clicked.connect(self._remove_queue_item)
        btn_clr = QPushButton("清空")
        btn_clr.clicked.connect(self.queue_list.clear)
        for b in (btn_up, btn_dn, btn_rm, btn_clr):
            q_tools.addWidget(b)
        ql.addLayout(q_tools)

        act_row = QHBoxLayout()
        self.run_queue_btn = QPushButton("✦ 启动任务队列")
        self.run_queue_btn.setObjectName("PrimaryBtn")
        self.run_queue_btn.clicked.connect(self._run_queue)
        act_row.addWidget(self.run_queue_btn, 2)

        self.pause_btn = QPushButton("⏸ 暂停")
        self.pause_btn.clicked.connect(self._toggle_pause)
        self.pause_btn.setEnabled(False)
        act_row.addWidget(self.pause_btn, 1)

        self.stop_btn = QPushButton("⏹ 急停 (F12)")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.clicked.connect(self._stop_agent)
        act_row.addWidget(self.stop_btn, 1)
        ql.addLayout(act_row)

        right.addWidget(q_box, 1)
        root.addLayout(right, 2)
        return page

    # ---------------- Tab 2: Prompt Studio ----------------
    def _build_prompt_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left list of prompts
        left_w = QWidget()
        ll = QVBoxLayout(left_w)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(8)

        lbl = QLabel("提示词列表（可直接编辑每一项）")
        lbl.setObjectName("SectionTitle")
        ll.addWidget(lbl)

        self.prompt_list = QListWidget()
        self.prompt_list.setWordWrap(True)
        self.prompt_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.prompt_list.currentItemChanged.connect(self._on_prompt_selected)
        ll.addWidget(self.prompt_list, 1)

        btn_new = QPushButton("+ 新建自定义崩铁任务提示词")
        btn_new.setObjectName("AccentBtn")
        btn_new.clicked.connect(self._create_custom_prompt)
        ll.addWidget(btn_new)

        splitter.addWidget(left_w)

        # Right editor
        right_w = QWidget()
        rl = QVBoxLayout(right_w)
        rl.setContentsMargins(8, 0, 0, 0)
        rl.setSpacing(8)

        meta_grid = QGridLayout()
        meta_grid.setSpacing(8)

        self.pe_name = QLineEdit()
        self.pe_category = QComboBox()
        self.pe_category.addItems(["日常", "周常", "剧情", "活动", "自由", "自定义"])
        self.pe_idle_ms = QSpinBox()
        self.pe_idle_ms.setRange(300, 10000)
        self.pe_idle_ms.setSingleStep(100)
        self.pe_idle_ms.setSuffix(" ms")
        self.pe_desc = QLineEdit()

        meta_grid.addWidget(QLabel("名称："), 0, 0)
        meta_grid.addWidget(self.pe_name, 0, 1)
        meta_grid.addWidget(QLabel("分类："), 0, 2)
        meta_grid.addWidget(self.pe_category, 0, 3)
        meta_grid.addWidget(QLabel("空闲轮询："), 0, 4)
        meta_grid.addWidget(self.pe_idle_ms, 0, 5)
        meta_grid.addWidget(QLabel("简介："), 1, 0)
        meta_grid.addWidget(self.pe_desc, 1, 1, 1, 5)
        rl.addLayout(meta_grid)

        hint = QLabel(
            "可用动态变量：{stamina_target}  {stamina_runs}  {support_policy}  {fuel_policy}  "
            "{story_mode}  {universe_mode}  {echo_of_war_target}  {currency_war_strategy}  "
            "{abyss_strategy}  {cloud_queue_policy}  {event_focus}  {custom_notes}"
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        rl.addWidget(hint)

        self.pe_editor = QPlainTextEdit()
        self.pe_editor.setObjectName("PromptEditor")
        rl.addWidget(self.pe_editor, 1)

        pe_btns = QHBoxLayout()
        btn_save = QPushButton("💾 保存提示词")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_current_prompt)
        pe_btns.addWidget(btn_save)

        btn_preview = QPushButton("👁 预览最终发给 AI 的完整提示词")
        btn_preview.setObjectName("AccentBtn")
        btn_preview.clicked.connect(self._preview_rendered_prompt)
        pe_btns.addWidget(btn_preview)

        btn_reset = QPushButton("↺ 恢复此项默认")
        btn_reset.clicked.connect(self._reset_current_prompt)
        pe_btns.addWidget(btn_reset)

        self.pe_delete_btn = QPushButton("🗑 删除自定义")
        self.pe_delete_btn.setObjectName("DangerBtn")
        self.pe_delete_btn.clicked.connect(self._delete_current_prompt)
        pe_btns.addWidget(self.pe_delete_btn)
        pe_btns.addStretch(1)

        rl.addLayout(pe_btns)
        splitter.addWidget(right_w)
        splitter.setSizes([310, 880])
        layout.addWidget(splitter, 1)
        return page

    # ---------------- Tab 3: Live Monitor ----------------
    def _build_monitor_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        # Telemetry metrics row
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.m_cap = self._make_metric_card("截屏耗时", "-- ms")
        self.m_ttft = self._make_metric_card("AI 首字延迟 (TTFT)", "-- ms")
        self.m_total = self._make_metric_card("单步总耗时", "-- ms")
        self.m_diff = self._make_metric_card("帧间像素变化", "--")
        self.m_tok = self._make_metric_card("累计 Tokens", "0")
        for card in (self.m_cap, self.m_ttft, self.m_total, self.m_diff, self.m_tok):
            metrics_row.addWidget(card)
        layout.addLayout(metrics_row)

        # Middle split: Live Vision Preview + Action Log
        mid = QSplitter(Qt.Orientation.Horizontal)

        prev_frame = QFrame()
        prev_frame.setObjectName("Card")
        pl = QVBoxLayout(prev_frame)
        pl.setContentsMargins(10, 10, 10, 10)
        pl_title = QLabel("AI 视觉输入实时画面（已自动隐藏悬浮窗与覆盖层）")
        pl_title.setObjectName("SectionTitle")
        pl.addWidget(pl_title)

        self.preview_label = QLabel("启动任务后将实时显示发给视觉模型的游戏帧")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(460, 270)
        self.preview_label.setStyleSheet(
            "background-color: #070B16; border: 1px solid #1E2B4A; border-radius: 8px; color: #6E82A8;"
        )
        pl.addWidget(self.preview_label, 1)

        self.live_stream_lbl = QLabel("实时流式思考：等待任务启动…")
        self.live_stream_lbl.setWordWrap(True)
        self.live_stream_lbl.setStyleSheet(
            "background-color: #0D1426; border: 1px solid #243357; border-radius: 6px; padding: 8px; color: #7DD3FC;"
        )
        pl.addWidget(self.live_stream_lbl)

        self.mem_title_lbl = QLabel("🧠 长期滚动记忆摘要（边压缩边摘要 · 已压缩 0 轮）")
        self.mem_title_lbl.setObjectName("SectionTitle")
        pl.addWidget(self.mem_title_lbl)

        self.memory_view = QPlainTextEdit()
        self.memory_view.setReadOnly(True)
        self.memory_view.setMaximumHeight(115)
        self.memory_view.setPlaceholderText(
            "当对话超过历史窗口上限时，系统会自动将较早轮次边压缩边提炼为结构化摘要（已完成/当前进度/玩家叮嘱/避坑记录），后台异步执行零延迟。"
        )
        pl.addWidget(self.memory_view)
        mid.addWidget(prev_frame)

        log_frame = QFrame()
        log_frame.setObjectName("Card")
        ll = QVBoxLayout(log_frame)
        ll.setContentsMargins(10, 10, 10, 10)
        lh = QHBoxLayout()
        l_title = QLabel("RIL 动作时间线与运行日志")
        l_title.setObjectName("SectionTitle")
        lh.addWidget(l_title)
        lh.addStretch(1)
        clr_log_btn = QPushButton("清空日志")
        clr_log_btn.clicked.connect(lambda: self.log_view.clear())
        lh.addWidget(clr_log_btn)
        ll.addLayout(lh)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet("font-family: 'Microsoft YaHei UI', Consolas; font-size: 12px;")
        ll.addWidget(self.log_view, 1)
        mid.addWidget(log_frame)
        mid.setSizes([520, 660])
        layout.addWidget(mid, 1)

        # Quick live steering bar inside Monitor tab too
        steer_row = QHBoxLayout()
        self.monitor_steer_box = QLineEdit()
        self.monitor_steer_box.setPlaceholderText(
            "✦ 实时插话指挥（类似 Skydive）：直接输入文字按回车，AI 会在下一帧立刻调整操作…"
        )
        self.monitor_steer_box.returnPressed.connect(self._submit_monitor_steer)
        steer_row.addWidget(self.monitor_steer_box, 1)
        steer_btn = QPushButton("立即发送指令")
        steer_btn.setObjectName("PrimaryBtn")
        steer_btn.clicked.connect(self._submit_monitor_steer)
        steer_row.addWidget(steer_btn)
        layout.addLayout(steer_row)
        return page

    def _make_metric_card(self, label: str, value: str) -> QFrame:
        box = QFrame()
        box.setObjectName("Card")
        vl = QVBoxLayout(box)
        vl.setContentsMargins(12, 8, 12, 8)
        vl.setSpacing(2)
        t = QLabel(label)
        t.setObjectName("MutedLabel")
        v = QLabel(value)
        v.setObjectName("MetricVal")
        v.setStyleSheet("font-size: 18px; font-weight: 700; color: #F4D078; font-family: Consolas;")
        vl.addWidget(t)
        vl.addWidget(v)
        return box

    def _set_metric(self, card: QFrame, val: str) -> None:
        lbl = card.findChild(QLabel, "MetricVal")
        if lbl is not None:
            lbl.setText(val)

    # ---------------- Tab 4: AI & Engine Settings ----------------
    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        # Group 1: AI Model API
        m_box = QGroupBox("视觉大模型接入配置（支持 OpenAI 兼容 / 通义千问 VL / Gemini / DeepSeek / 本地 vLLM / Ollama）")
        mf = QFormLayout(m_box)
        mf.setSpacing(10)

        self.cfg_preset = QComboBox()
        for pid, info in PROVIDER_PRESETS.items():
            self.cfg_preset.addItem(info["label"], pid)
        self.cfg_preset.currentIndexChanged.connect(self._on_preset_changed)
        mf.addRow("服务商预设：", self.cfg_preset)

        self.cfg_preset_note = QLabel("")
        self.cfg_preset_note.setObjectName("MutedLabel")
        self.cfg_preset_note.setWordWrap(True)
        mf.addRow("", self.cfg_preset_note)

        self.cfg_base_url = QLineEdit()
        mf.addRow("API Base URL：", self.cfg_base_url)

        key_row = QHBoxLayout()
        self.cfg_api_key = QLineEdit()
        self.cfg_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.cfg_api_key.setPlaceholderText("粘贴你的 API Key（本地 Ollama/vLLM 可留空）")
        key_row.addWidget(self.cfg_api_key, 1)
        toggle_key_btn = QPushButton("显示/隐藏")
        toggle_key_btn.clicked.connect(
            lambda: self.cfg_api_key.setEchoMode(
                QLineEdit.EchoMode.Normal
                if self.cfg_api_key.echoMode() == QLineEdit.EchoMode.Password
                else QLineEdit.EchoMode.Password
            )
        )
        key_row.addWidget(toggle_key_btn)
        mf.addRow("API Key：", key_row)

        self.cfg_model = QLineEdit()
        mf.addRow("视觉模型名：", self.cfg_model)

        self.cfg_coord_mode = QComboBox()
        self.cfg_coord_mode.addItem("1280×720 像素坐标（FlashCUA 实测 Qwen-VL / GPT 最佳）", "pixels_720p")
        self.cfg_coord_mode.addItem("0..999 归一化网格（Gemini / 通用视觉定位推荐）", "grid_1000")
        mf.addRow("坐标映射模式：", self.cfg_coord_mode)

        self.cfg_reasoning_effort = QComboBox()
        self.cfg_reasoning_effort.addItem("none（关闭深度思考 · 实时操控延迟最低，推荐！）", "none")
        self.cfg_reasoning_effort.addItem("low（轻量思考 · 速度与复杂解谜平衡）", "low")
        self.cfg_reasoning_effort.addItem("medium（中等思考 · 复杂剧情/解谜）", "medium")
        self.cfg_reasoning_effort.addItem("default（不传参数 · 使用模型默认行为）", "default")
        mf.addRow("推理思考强度：", self.cfg_reasoning_effort)

        params_row = QHBoxLayout()
        self.cfg_temp = QDoubleSpinBox()
        self.cfg_temp.setRange(0.0, 1.5)
        self.cfg_temp.setSingleStep(0.05)
        self.cfg_max_tok = QSpinBox()
        self.cfg_max_tok.setRange(64, 4096)
        self.cfg_max_tok.setSingleStep(64)
        self.cfg_stream = QCheckBox("开启 SSE 流式解析与提前截断（降低延迟）")
        params_row.addWidget(QLabel("Temperature:"))
        params_row.addWidget(self.cfg_temp)
        params_row.addWidget(QLabel("Max Tokens:"))
        params_row.addWidget(self.cfg_max_tok)
        params_row.addWidget(self.cfg_stream)
        params_row.addStretch(1)
        mf.addRow("采样与流式：", params_row)

        test_row = QHBoxLayout()
        self.test_conn_btn = QPushButton("🔌 测试 AI 连接")
        self.test_conn_btn.setObjectName("AccentBtn")
        self.test_conn_btn.clicked.connect(self._test_ai_connection)
        self.test_conn_lbl = QLabel("")
        self.test_conn_lbl.setObjectName("MutedLabel")
        test_row.addWidget(self.test_conn_btn)
        test_row.addWidget(self.test_conn_lbl, 1)
        mf.addRow("连通性验证：", test_row)

        layout.addWidget(m_box)

        # Group 2: FlashCUA Engine & Token Saving
        e_box = QGroupBox("FlashCUA 极速视觉循环、省 Token 优化与安全设置")
        ef = QFormLayout(e_box)
        ef.setSpacing(10)

        self.cfg_capture_mode = QComboBox()
        self.cfg_capture_mode.addItem("自动锁定《崩坏：星穹铁道》游戏窗口客户区（推荐）", "game_window")
        self.cfg_capture_mode.addItem("捕获主显示器全屏", "primary_monitor")
        ef.addRow("截屏目标：", self.cfg_capture_mode)

        timing_row = QHBoxLayout()
        self.cfg_loop_ms = QSpinBox()
        self.cfg_loop_ms.setRange(100, 3000)
        self.cfg_loop_ms.setSingleStep(50)
        self.cfg_loop_ms.setSuffix(" ms")
        self.cfg_idle_ms = QSpinBox()
        self.cfg_idle_ms.setRange(400, 8000)
        self.cfg_idle_ms.setSingleStep(100)
        self.cfg_idle_ms.setSuffix(" ms")
        self.cfg_max_steps = QSpinBox()
        self.cfg_max_steps.setRange(20, 2000)
        self.cfg_max_steps.setSingleStep(20)
        timing_row.addWidget(QLabel("操作间隔:"))
        timing_row.addWidget(self.cfg_loop_ms)
        timing_row.addWidget(QLabel("默认等待:"))
        timing_row.addWidget(self.cfg_idle_ms)
        timing_row.addWidget(QLabel("单任务步数上限:"))
        timing_row.addWidget(self.cfg_max_steps)
        timing_row.addStretch(1)
        ef.addRow("节拍控制：", timing_row)

        ctx_row = QHBoxLayout()
        self.cfg_thumbs = QSpinBox()
        self.cfg_thumbs.setRange(0, 16)
        self.cfg_hist_turns = QSpinBox()
        self.cfg_hist_turns.setRange(4, 50)
        self.cfg_jpeg_q = QSpinBox()
        self.cfg_jpeg_q.setRange(45, 95)
        self.cfg_rolling_summary = QCheckBox("开启边压缩边摘要（后台异步提炼长记忆）")
        ctx_row.addWidget(QLabel("历史缩略图帧数(448×256):"))
        ctx_row.addWidget(self.cfg_thumbs)
        ctx_row.addWidget(QLabel("历史窗口上限:"))
        ctx_row.addWidget(self.cfg_hist_turns)
        ctx_row.addWidget(QLabel("JPEG 质量:"))
        ctx_row.addWidget(self.cfg_jpeg_q)
        ctx_row.addWidget(self.cfg_rolling_summary)
        ctx_row.addStretch(1)
        ef.addRow("FlashCUA 上下文与长记忆：", ctx_row)

        diff_row = QHBoxLayout()
        self.cfg_skip_static = QCheckBox("开启静止帧节流（黑屏加载/界面无变化时跳过重复调用，大幅省 Token）")
        self.cfg_static_thresh = QDoubleSpinBox()
        self.cfg_static_thresh.setRange(0.1, 15.0)
        self.cfg_static_thresh.setSingleStep(0.2)
        diff_row.addWidget(self.cfg_skip_static)
        diff_row.addWidget(QLabel("变化阈值:"))
        diff_row.addWidget(self.cfg_static_thresh)
        diff_row.addStretch(1)
        ef.addRow("智能省流：", diff_row)

        safe_row = QHBoxLayout()
        self.cfg_pause_mouse = QCheckBox("手动抢鼠标自动暂停")
        self.cfg_exclude_cap = QCheckBox("对 AI 隐身悬浮窗与覆盖层 (WDA_EXCLUDEFROMCAPTURE)")
        self.cfg_show_overlay = QCheckBox("开启点击波纹与标注覆盖层")
        self.cfg_save_logs = QCheckBox("保存 JSONL 会话轨迹日志")
        for c in (self.cfg_pause_mouse, self.cfg_exclude_cap, self.cfg_show_overlay, self.cfg_save_logs):
            safe_row.addWidget(c)
        safe_row.addStretch(1)
        ef.addRow("安全与视觉：", safe_row)

        self.cfg_global_notes = QPlainTextEdit()
        self.cfg_global_notes.setMaximumHeight(85)
        self.cfg_global_notes.setPlaceholderText(
            "可选：填写长期附加给 AI 的个人习惯，例如「主力配队是 1 号位黄泉，遇普通小怪优先按 E 斩杀」「每天只清到剩 40 体力」"
        )
        ef.addRow("全局个人规则：", self.cfg_global_notes)

        layout.addWidget(e_box)

        save_row = QHBoxLayout()
        btn_save_cfg = QPushButton("💾 保存全部设置")
        btn_save_cfg.setObjectName("PrimaryBtn")
        btn_save_cfg.clicked.connect(self._save_settings_from_ui)
        save_row.addWidget(btn_save_cfg)
        save_row.addStretch(1)
        layout.addLayout(save_row)
        layout.addStretch(1)

        scroll.setWidget(inner)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        return page

    # ------------------------------------------------------------------
    # Data Binding & Actions
    # ------------------------------------------------------------------
    def _load_config_into_ui(self) -> None:
        m = self.config.model
        e = self.config.engine
        h = self.config.hsr

        idx = self.cfg_preset.findData(m.provider_preset)
        if idx >= 0:
            self.cfg_preset.blockSignals(True)
            self.cfg_preset.setCurrentIndex(idx)
            self.cfg_preset.blockSignals(False)
            self.cfg_preset_note.setText(PROVIDER_PRESETS[m.provider_preset]["note"])

        self.cfg_base_url.setText(m.base_url)
        self.cfg_api_key.setText(m.api_key)
        self.cfg_model.setText(m.model)
        cm_idx = self.cfg_coord_mode.findData(m.coord_mode)
        if cm_idx >= 0:
            self.cfg_coord_mode.setCurrentIndex(cm_idx)
        re_idx = self.cfg_reasoning_effort.findData(m.reasoning_effort)
        if re_idx >= 0:
            self.cfg_reasoning_effort.setCurrentIndex(re_idx)
        self.cfg_temp.setValue(m.temperature)
        self.cfg_max_tok.setValue(m.max_tokens)
        self.cfg_stream.setChecked(m.stream)

        cap_idx = self.cfg_capture_mode.findData(e.capture_mode)
        if cap_idx >= 0:
            self.cfg_capture_mode.setCurrentIndex(cap_idx)
        rm_idx = self.mode_combo.findData(e.runtime_mode)
        if rm_idx >= 0:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(rm_idx)
            self.mode_combo.blockSignals(False)
        self.browser_panel.url_edit.setText(e.cloud_url)
        self.browser_panel.mute_chk.setChecked(e.browser_mute_audio)
        self._update_mode_badges()
        self.cfg_loop_ms.setValue(e.loop_interval_ms)
        self.cfg_idle_ms.setValue(e.idle_poll_ms)
        self.cfg_max_steps.setValue(e.max_steps_per_task)
        self.cfg_thumbs.setValue(e.keep_thumb_frames)
        self.cfg_hist_turns.setValue(e.max_history_turns)
        self.cfg_jpeg_q.setValue(e.jpeg_quality)
        self.cfg_rolling_summary.setChecked(e.enable_rolling_summary)
        self.cfg_skip_static.setChecked(e.skip_static_frames)
        self.cfg_static_thresh.setValue(e.static_diff_threshold)
        self.cfg_pause_mouse.setChecked(e.pause_on_mouse_move)
        self.cfg_exclude_cap.setChecked(e.exclude_from_capture)
        self.cfg_show_overlay.setChecked(e.show_overlay)
        self.cfg_save_logs.setChecked(e.save_session_logs)
        self.dry_run_chk.setChecked(e.dry_run)

        self.pref_stamina_target.setText(h.stamina_target)
        self.pref_stamina_target.setCursorPosition(0)
        self.pref_stamina_runs.setText(h.stamina_runs)
        self.pref_stamina_runs.setCursorPosition(0)
        self.pref_story_mode.setCurrentText(h.story_mode)
        if self.pref_story_mode.lineEdit():
            self.pref_story_mode.lineEdit().setCursorPosition(0)
        self.pref_universe_mode.setCurrentText(h.universe_mode)
        if self.pref_universe_mode.lineEdit():
            self.pref_universe_mode.lineEdit().setCursorPosition(0)
        self.pref_echo_target.setText(h.echo_of_war_target)
        self.pref_echo_target.setCursorPosition(0)
        self.pref_currency_war.setText(h.currency_war_strategy)
        self.pref_currency_war.setCursorPosition(0)
        self.pref_abyss_strategy.setText(h.abyss_strategy)
        self.pref_abyss_strategy.setCursorPosition(0)
        self.pref_cloud_queue.setCurrentText(h.cloud_queue_policy)
        if self.pref_cloud_queue.lineEdit():
            self.pref_cloud_queue.lineEdit().setCursorPosition(0)
        self.pref_event_focus.setText(h.event_focus)
        self.pref_event_focus.setCursorPosition(0)
        self.pref_borrow_support.setChecked(h.borrow_support)
        self.pref_allow_fuel.setChecked(h.allow_use_fuel)
        self.pref_allow_reserve.setChecked(h.allow_use_reserve_stamina)
        self.cfg_global_notes.setPlainText(h.custom_global_notes)

    def _sync_ui_to_config(self) -> None:
        m = self.config.model
        e = self.config.engine
        h = self.config.hsr

        m.provider_preset = str(self.cfg_preset.currentData() or "openai_compat")
        m.base_url = self.cfg_base_url.text().strip()
        m.api_key = self.cfg_api_key.text().strip()
        m.model = self.cfg_model.text().strip()
        m.coord_mode = str(self.cfg_coord_mode.currentData() or "pixels_720p")
        m.reasoning_effort = str(self.cfg_reasoning_effort.currentData() or "none")
        m.temperature = float(self.cfg_temp.value())
        m.max_tokens = int(self.cfg_max_tok.value())
        m.stream = self.cfg_stream.isChecked()

        e.runtime_mode = str(self.mode_combo.currentData() or "browser_cloud")
        e.cloud_url = self.browser_panel.url_edit.text().strip() or "https://sr.mihoyo.com/cloud/"
        e.browser_mute_audio = self.browser_panel.mute_chk.isChecked()
        e.capture_mode = str(self.cfg_capture_mode.currentData() or "game_window")
        e.loop_interval_ms = int(self.cfg_loop_ms.value())
        e.idle_poll_ms = int(self.cfg_idle_ms.value())
        e.max_steps_per_task = int(self.cfg_max_steps.value())
        e.keep_thumb_frames = int(self.cfg_thumbs.value())
        e.max_history_turns = int(self.cfg_hist_turns.value())
        e.jpeg_quality = int(self.cfg_jpeg_q.value())
        e.enable_rolling_summary = self.cfg_rolling_summary.isChecked()
        e.skip_static_frames = self.cfg_skip_static.isChecked()
        e.static_diff_threshold = float(self.cfg_static_thresh.value())
        e.pause_on_mouse_move = self.cfg_pause_mouse.isChecked()
        e.exclude_from_capture = self.cfg_exclude_cap.isChecked()
        e.show_overlay = self.cfg_show_overlay.isChecked()
        e.save_session_logs = self.cfg_save_logs.isChecked()
        e.dry_run = self.dry_run_chk.isChecked()

        h.stamina_target = self.pref_stamina_target.text().strip()
        h.stamina_runs = self.pref_stamina_runs.text().strip()
        h.story_mode = self.pref_story_mode.currentText().strip()
        h.universe_mode = self.pref_universe_mode.currentText().strip()
        h.echo_of_war_target = self.pref_echo_target.text().strip()
        h.currency_war_strategy = self.pref_currency_war.text().strip()
        h.abyss_strategy = self.pref_abyss_strategy.text().strip()
        h.cloud_queue_policy = self.pref_cloud_queue.currentText().strip()
        h.event_focus = self.pref_event_focus.text().strip()
        h.borrow_support = self.pref_borrow_support.isChecked()
        h.allow_use_fuel = self.pref_allow_fuel.isChecked()
        h.allow_use_reserve_stamina = self.pref_allow_reserve.isChecked()
        h.custom_global_notes = self.cfg_global_notes.toPlainText().strip()

        self.hud.apply_capture_exclusion(e.exclude_from_capture)
        self.overlay.apply_capture_exclusion(e.exclude_from_capture)

    def _save_settings_from_ui(self) -> None:
        self._sync_ui_to_config()
        self.config.save()
        self._append_log("INFO", "已保存 AI 模型与引擎配置。")
        QMessageBox.information(self, "保存成功", "AI 模型与引擎配置已保存到 config.json。")

    def _save_hsr_prefs(self) -> None:
        self._sync_ui_to_config()
        self.config.save()
        self._append_log("INFO", "已保存崩铁任务参数（将在下次运行或预览提示词时生效）。")

    def _on_preset_changed(self) -> None:
        pid = str(self.cfg_preset.currentData() or "")
        info = PROVIDER_PRESETS.get(pid)
        if not info:
            return
        self.cfg_base_url.setText(info["base_url"])
        self.cfg_model.setText(info["model"])
        cm_idx = self.cfg_coord_mode.findData(info["coord_mode"])
        if cm_idx >= 0:
            self.cfg_coord_mode.setCurrentIndex(cm_idx)
        if "reasoning_effort" in info:
            re_idx = self.cfg_reasoning_effort.findData(info["reasoning_effort"])
            if re_idx >= 0:
                self.cfg_reasoning_effort.setCurrentIndex(re_idx)
        self.cfg_preset_note.setText(info["note"])

    def _test_ai_connection(self) -> None:
        self._sync_ui_to_config()
        self.test_conn_btn.setEnabled(False)
        self.test_conn_lbl.setText("正在向模型端点发送探测请求…")

        def _worker() -> None:
            self.engine.vlm.model_cfg = self.config.model
            ok, msg = self.engine.vlm.test_connection()
            self.bridge.conn_test_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_conn_test_done(self, ok: bool, msg: str) -> None:
        self.test_conn_btn.setEnabled(True)
        self.test_conn_lbl.setStyleSheet(
            "color: #6EE7B7; font-weight: 600;" if ok else "color: #FDA4AF; font-weight: 600;"
        )
        self.test_conn_lbl.setText(msg)

    # ---------------- Task Cards & Queue ----------------
    def _select_category(self, category: str) -> None:
        self._selected_category = category
        self._refresh_task_cards()

    def _refresh_task_cards(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        cat_colors = {
            "日常": "#34D399",
            "周常": "#A78BFA",
            "剧情": "#F4D078",
            "活动": "#FB7185",
            "自由": "#38BDF8",
            "自定义": "#FBBF24",
        }

        tasks = self.prompts.list_tasks(self._selected_category)
        for task in tasks:
            card = QFrame()
            card.setObjectName("TaskCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 11, 14, 11)
            cl.setSpacing(6)

            top = QHBoxLayout()
            top.setSpacing(8)
            tag = QLabel(task.category)
            c_hex = cat_colors.get(task.category, "#7DD3FC")
            tag.setStyleSheet(
                f"background-color: rgba(255,255,255,0.06); border: 1px solid {c_hex}; "
                f"color: {c_hex}; border-radius: 9px; padding: 1px 8px; font-size: 11px; font-weight: 700;"
            )
            tag.setFixedHeight(22)
            top.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)

            name_lbl = QLabel(task.name)
            name_lbl.setWordWrap(True)
            name_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #F1F5FD;")
            top.addWidget(name_lbl, 1)
            cl.addLayout(top)

            desc = QLabel(task.short_desc)
            desc.setObjectName("MutedLabel")
            desc.setWordWrap(True)
            cl.addWidget(desc)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(8)
            btn_row.addStretch(1)

            btn_edit = QPushButton("查看 / 编辑提示词")
            btn_edit.clicked.connect(lambda _c, tid=task.id: self._jump_to_prompt(tid))
            btn_row.addWidget(btn_edit)

            btn_add = QPushButton("+ 加入队列")
            btn_add.clicked.connect(lambda _c, tid=task.id: self._add_to_queue(tid))
            btn_row.addWidget(btn_add)

            btn_run = QPushButton("▶ 立即运行")
            btn_run.setObjectName("PrimaryBtn")
            btn_run.clicked.connect(lambda _c, tid=task.id: self._run_single_now(tid))
            btn_row.addWidget(btn_run)

            cl.addLayout(btn_row)

            self.cards_layout.addWidget(card)

        self.cards_layout.addStretch(1)

    def _add_to_queue(self, task_id: str) -> None:
        task = self.prompts.get_task(task_id)
        if task is None:
            return
        item = QListWidgetItem(f"[{task.category}] {task.name}")
        item.setData(Qt.ItemDataRole.UserRole, task.id)
        self.queue_list.addItem(item)

    def _move_queue_item(self, delta: int) -> None:
        row = self.queue_list.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if 0 <= new_row < self.queue_list.count():
            item = self.queue_list.takeItem(row)
            self.queue_list.insertItem(new_row, item)
            self.queue_list.setCurrentRow(new_row)

    def _remove_queue_item(self) -> None:
        row = self.queue_list.currentRow()
        if row >= 0:
            self.queue_list.takeItem(row)

    def _validate_before_run(self) -> bool:
        self._sync_ui_to_config()
        if not self.config.model.base_url.strip() or not self.config.model.model.strip():
            QMessageBox.warning(
                self,
                "请先配置 AI 模型",
                "请先在「⚙ AI 与引擎配置」中填写 API Base URL 和视觉模型名称！",
            )
            self.tabs.setCurrentIndex(4)
            return False
        is_local = any(
            h in self.config.model.base_url.lower()
            for h in ("127.0.0.1", "localhost", "0.0.0.0")
        )
        if not is_local and not self.config.model.api_key.strip():
            QMessageBox.warning(
                self,
                "未填写 API Key",
                "你选择了云端模型接口但尚未填写 API Key。请在「⚙ AI 与引擎配置」中填写 API Key 后再启动。",
            )
            self.tabs.setCurrentIndex(4)
            return False
        return True

    def _run_single_now(self, task_id: str) -> None:
        if not self._validate_before_run():
            return
        ad_hoc = self.adhoc_input.text().strip()
        self.config.save()
        if self.config.engine.show_hud and not self.hud.isVisible():
            self.hud.position_top_center()
            self.hud.show()
        self.tabs.setCurrentIndex(3)  # Switch to Live Monitor
        self.engine.start_tasks([(task_id, ad_hoc)])

    def _run_queue(self) -> None:
        if not self._validate_before_run():
            return
        tasks: list[tuple[str, str]] = []
        ad_hoc = self.adhoc_input.text().strip()
        ids: list[str] = []
        for i in range(self.queue_list.count()):
            tid = str(self.queue_list.item(i).data(Qt.ItemDataRole.UserRole))
            tasks.append((tid, ad_hoc))
            ids.append(tid)
        if not tasks:
            QMessageBox.information(self, "队列为空", "请先点击左侧任务卡片的「+ 队列」或直接点击「▶ 立即运行」。")
            return
        self.config.last_task_ids = ids
        self.config.save()
        if self.config.engine.show_hud and not self.hud.isVisible():
            self.hud.position_top_center()
            self.hud.show()
        self.tabs.setCurrentIndex(3)
        self.engine.start_tasks(tasks)

    def _toggle_pause(self) -> None:
        if not self.engine.is_running():
            return
        if self.engine.state in (AgentState.PAUSED, AgentState.WAITING_USER):
            self.engine.resume()
        else:
            self.engine.pause("用户点击暂停")

    def _stop_agent(self) -> None:
        self.engine.stop("用户已停止任务")

    def _on_emergency_stop(self, hotkey: str) -> None:
        if self.engine.is_running():
            self.engine.stop(f"全局热键 {hotkey} 急停触发！")
            self._append_log("WARN", f"已通过全局急停热键 [{hotkey}] 立即中止操作并释放全部按键。")

    def _on_steer_submitted(self, text: str) -> None:
        if self.engine.is_running():
            self.engine.steer(text)
            return
        # If idle, Skydive capsule directly launches Free Skydive Mode with this directive!
        if not self._validate_before_run():
            return
        self.tabs.setCurrentIndex(3)
        self.engine.start_tasks([("free_skydive", text)])

    def _submit_monitor_steer(self) -> None:
        text = self.monitor_steer_box.text().strip()
        if not text:
            return
        self.monitor_steer_box.clear()
        self._on_steer_submitted(text)

    # ---------------- Prompt Studio ----------------
    def _refresh_prompt_list(self, select_key: str | None = None) -> None:
        self.prompt_list.blockSignals(True)
        self.prompt_list.clear()

        core_item = QListWidgetItem("★ [核心系统] RIL 指令 + 崩铁快捷键 + 安全红线")
        core_item.setData(Qt.ItemDataRole.UserRole, self.CORE_PROMPT_KEY)
        self.prompt_list.addItem(core_item)

        target_row = 0
        for idx, task in enumerate(self.prompts.list_tasks(), start=1):
            item = QListWidgetItem(f"[{task.category}] {task.name}")
            item.setData(Qt.ItemDataRole.UserRole, task.id)
            self.prompt_list.addItem(item)
            if select_key == task.id:
                target_row = idx

        self.prompt_list.setCurrentRow(target_row)
        self.prompt_list.blockSignals(False)
        self._load_prompt_into_editor(
            str(self.prompt_list.currentItem().data(Qt.ItemDataRole.UserRole))
        )

    def _on_prompt_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        key = str(current.data(Qt.ItemDataRole.UserRole))
        self._load_prompt_into_editor(key)

    def _load_prompt_into_editor(self, key: str) -> None:
        self._current_prompt_key = key
        if key == self.CORE_PROMPT_KEY:
            self.pe_name.setText("核心系统提示词（所有任务共享）")
            self.pe_name.setEnabled(False)
            self.pe_category.setEnabled(False)
            self.pe_idle_ms.setEnabled(False)
            self.pe_desc.setText("包含 FlashCUA RIL 语法、时序纪律、崩铁 PC 快捷键与资产安全红线")
            self.pe_desc.setEnabled(False)
            self.pe_editor.setPlainText(self.prompts.core_system_prompt)
            self.pe_delete_btn.setEnabled(False)
            return

        task = self.prompts.get_task(key)
        if task is None:
            return
        self.pe_name.setEnabled(True)
        self.pe_category.setEnabled(True)
        self.pe_idle_ms.setEnabled(True)
        self.pe_desc.setEnabled(True)
        self.pe_name.setText(task.name)
        c_idx = self.pe_category.findText(task.category)
        if c_idx >= 0:
            self.pe_category.setCurrentIndex(c_idx)
        self.pe_idle_ms.setValue(task.recommended_idle_ms)
        self.pe_desc.setText(task.short_desc)
        self.pe_editor.setPlainText(task.prompt)
        self.pe_delete_btn.setEnabled(task.is_custom)

    def _save_current_prompt(self) -> None:
        text = self.pe_editor.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, "提示词为空", "提示词内容不能为空。")
            return
        if self._current_prompt_key == self.CORE_PROMPT_KEY:
            self.prompts.core_system_prompt = text
            self.prompts.save()
        else:
            old = self.prompts.get_task(self._current_prompt_key)
            if old is None:
                return
            updated = TaskPreset(
                id=old.id,
                category=self.pe_category.currentText(),
                name=self.pe_name.text().strip() or old.name,
                short_desc=self.pe_desc.text().strip(),
                recommended_idle_ms=int(self.pe_idle_ms.value()),
                prompt=text,
                is_custom=old.is_custom,
            )
            self.prompts.upsert_task(updated)
            self._refresh_task_cards()
            self._refresh_prompt_list(select_key=old.id)
        self._append_log("INFO", f"已保存提示词：{self.pe_name.text()}")
        QMessageBox.information(self, "已保存", "提示词修改已保存到 user_prompts.json。")

    def _create_custom_prompt(self) -> None:
        name, ok = QInputDialog.getText(self, "新建自定义崩铁任务", "请输入新任务名称（例如：自动刷模拟宇宙饰品）：")
        if not ok or not name.strip():
            return
        tid = f"custom_{int(time.time())}"
        preset = TaskPreset(
            id=tid,
            category="自定义",
            name=name.strip(),
            short_desc="玩家自定义崩铁自动化任务提示词。",
            recommended_idle_ms=1600,
            prompt=(
                f"【当前任务：{name.strip()}】\n\n"
                "请按照以下步骤操作《崩坏：星穹铁道》：\n"
                "1. 先观察当前界面并定位目标入口。\n"
                "2. 按需进入界面执行操作；遇到战斗开启自动战斗(`key!v`)与二倍速(`key!b`)并用 `«wait!4500»` 等待。\n"
                "3. 全部完成后输出 `«done!\"任务完成\"»`。\n"
                "{custom_notes}"
            ),
            is_custom=True,
        )
        self.prompts.upsert_task(preset)
        self._refresh_task_cards()
        self._refresh_prompt_list(select_key=tid)

    def _reset_current_prompt(self) -> None:
        if self._current_prompt_key == self.CORE_PROMPT_KEY:
            self.prompts.reset_core_prompt()
            self._load_prompt_into_editor(self.CORE_PROMPT_KEY)
        else:
            if self.prompts.reset_task_prompt(self._current_prompt_key):
                self._refresh_task_cards()
                self._refresh_prompt_list(select_key=self._current_prompt_key)
        self._append_log("INFO", "已将该提示词恢复为内置默认版本。")

    def _delete_current_prompt(self) -> None:
        if self.prompts.delete_custom_task(self._current_prompt_key):
            self._refresh_task_cards()
            self._refresh_prompt_list()

    def _jump_to_prompt(self, task_id: str) -> None:
        self.tabs.setCurrentIndex(2)
        self._refresh_prompt_list(select_key=task_id)

    def _preview_rendered_prompt(self) -> None:
        self._sync_ui_to_config()
        tid = "daily_all" if self._current_prompt_key == self.CORE_PROMPT_KEY else self._current_prompt_key
        rendered = self.prompts.render_system_prompt(
            task_id=tid,
            prefs=self.config.hsr,
            capture_w=self.config.engine.capture_width,
            capture_h=self.config.engine.capture_height,
            coord_mode=self.config.model.coord_mode,
            ad_hoc_instruction=self.adhoc_input.text().strip(),
            runtime_mode=self.config.engine.runtime_mode,
        )
        dlg = QDialog(self)
        dlg.setWindowTitle(f"最终发送给 AI 的完整 System Prompt（约 {len(rendered)} 字）")
        dlg.resize(860, 620)
        dlg.setStyleSheet(STUDIO_QSS)
        vl = QVBoxLayout(dlg)
        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(rendered)
        vl.addWidget(txt)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dlg.accept)
        vl.addWidget(close_btn)
        dlg.exec()

    # ---------------- Live Callbacks ----------------
    def _on_agent_state(self, state: AgentState, message: str) -> None:
        self.hud.update_state(state, message)
        # Only paint full-screen desktop overlay in native PC mode (keep desktop clean in browser mode!)
        self.overlay.set_working(state == AgentState.RUNNING and not self.engine.is_browser_mode)
        if state == AgentState.IDLE:
            self.overlay.clear_all()
        self.footer_status.setText(f"状态：{message}  ｜  全局急停热键：F12 / Ctrl+Shift+X")
        self.pause_btn.setEnabled(state != AgentState.IDLE)
        self.pause_btn.setText("▶ 继续" if state in (AgentState.PAUSED, AgentState.WAITING_USER) else "⏸ 暂停")

    def _on_frame_captured(self, frame: CapturedFrame, is_game: bool) -> None:
        self._set_metric(self.m_cap, f"{frame.capture_ms:.1f} ms")
        self._set_metric(self.m_diff, f"{frame.diff_score:.2f}")
        if self.engine.is_browser_mode:
            self.browser_panel.push_agent_frame(frame)
        elif self.config.engine.show_overlay:
            self.overlay.align_to_rect(frame.rect)
        # Render fast preview thumbnail
        qimg = QImage(
            frame.preview_rgb,
            frame.preview_w,
            frame.preview_h,
            frame.preview_w * 3,
            QImage.Format.Format_RGB888,
        ).copy()
        pix = QPixmap.fromImage(qimg).scaled(
            self.preview_label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview_label.setPixmap(pix)

    def _on_partial_stream(self, thought: str, ril: str) -> None:
        short = thought.replace("\n", " ")[:120]
        self.live_stream_lbl.setText(f"⚡ 流式输出：{short}  {ril}")
        self.hud.update_live_stream(short, ril)

    def _on_turn_completed(self, rec: dict[str, Any]) -> None:
        self._set_metric(self.m_ttft, f"{rec['ttft_ms']:.0f} ms")
        self._set_metric(self.m_total, f"{rec['total_ms']:.0f} ms")
        self._set_metric(self.m_tok, f"{rec['cum_tokens']:,}")
        self.footer_tokens.setText(f"累计消耗：{rec['cum_tokens']:,} Tokens")
        self.hud.update_live_stream(rec["thought"], rec["ril"], rec["ttft_ms"])

        dry_tag = " [干跑]" if rec.get("dry_run") else ""
        say_tag = f" | 玩家指令: {rec['user_say']}" if rec.get("user_say") else ""
        self._append_log(
            "STEP",
            f"#{rec['step']:02d} ({rec['ttft_ms']:.0f}/{rec['total_ms']:.0f}ms){dry_tag} "
            f"{rec['thought']}  ➜  {rec['ril']}{say_tag}",
        )

    def _on_overlay_event(self, ev: OverlayEvent) -> None:
        if self.engine.is_browser_mode:
            self.browser_panel.push_overlay_event(ev)
        elif self.config.engine.show_overlay:
            self.overlay.handle_event(ev)

    def _on_user_asked(self, question: str) -> None:
        self.hud.show_question(question)
        if not self.hud.isVisible():
            self.hud.position_top_center()
            self.hud.show()

    def _on_log_message(self, level: str, msg: str) -> None:
        self._append_log(level, msg)

    def _on_task_progress(self, idx: int, total: int, name: str) -> None:
        self.footer_status.setText(f"正在执行 ({idx}/{total})：{name}")
        self.memory_view.clear()
        self.mem_title_lbl.setText("🧠 长期滚动记忆摘要（边压缩边摘要 · 已压缩 0 轮）")

    def _on_memory_updated(self, summary_text: str, compacted_count: int) -> None:
        self.mem_title_lbl.setText(f"🧠 长期滚动记忆摘要（边压缩边摘要 · 已压缩 {compacted_count} 轮）")
        self.memory_view.setPlainText(summary_text)

    def _append_log(self, level: str, msg: str) -> None:
        colors = {
            "INFO": "#93C5FD",
            "STEP": "#E6EDF7",
            "ACTION": "#F4D078",
            "USER": "#38BDF8",
            "DONE": "#34D399",
            "ASK": "#FBBF24",
            "WARN": "#FBBF24",
            "ERROR": "#FB7185",
        }
        color = colors.get(level, "#DCE6F7")
        ts = time.strftime("%H:%M:%S")
        safe = (
            msg.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        self.log_view.append(
            f'<span style="color:#64748B;">[{ts}]</span> '
            f'<span style="color:{color}; font-weight:700;">[{level}]</span> '
            f'<span style="color:{color};">{safe}</span>'
        )

    # ---------------- Window Helpers ----------------
    def _on_runtime_mode_changed(self) -> None:
        mode = str(self.mode_combo.currentData() or "browser_cloud")
        self.config.engine.runtime_mode = mode
        self._update_mode_badges()
        self._refresh_game_window_status()
        if mode == "browser_cloud":
            self._append_log("INFO", "已切换至【内置云游戏浏览器模式】：不占本机鼠标、键盘和屏幕，无需管理员权限！")
        else:
            self._append_log("INFO", "已切换至【本地 PC 客户端模式】：将锁定本机 StarRail.exe 游戏窗口。")

    def _on_browser_status_changed(self, running: bool, summary: str) -> None:
        self._append_log("INFO" if running else "WARN", summary)
        self._refresh_game_window_status()

    def _update_mode_badges(self) -> None:
        is_browser = self.config.engine.runtime_mode == "browser_cloud"
        if is_browser:
            self.admin_badge.setText("🌐 免提权 · 不占本机键鼠")
            self.admin_badge.setObjectName("BadgeInfo")
            self.admin_btn.setVisible(False)
        else:
            self.admin_badge.setText("🛡 管理员已就绪" if is_admin() else "⚠ 非管理员模式")
            self.admin_badge.setObjectName("BadgeOk" if is_admin() else "BadgeWarn")
            self.admin_btn.setVisible(not is_admin())
        self.admin_badge.style().unpolish(self.admin_badge)
        self.admin_badge.style().polish(self.admin_badge)

    def _refresh_game_window_status(self) -> None:
        if self.config.engine.runtime_mode == "browser_cloud":
            if self.engine.browser_host.is_running:
                bg = "后台挂机" if self.engine.browser_host.is_background else "前台窗口"
                self.game_badge.setText(f"● 云浏览器已就绪 ({bg})")
                self.game_badge.setObjectName("BadgeOk")
            else:
                self.game_badge.setText("○ 云浏览器待启动（点标签页启动）")
                self.game_badge.setObjectName("BadgeWarn")
        else:
            rect = find_game_window(
                self.config.engine.target_window_titles,
                self.config.engine.target_process_names,
            )
            if rect is not None:
                status = "最小化" if rect.is_minimized else f"{rect.width}×{rect.height}"
                self.game_badge.setText(f"● 已锁定：{rect.title} ({status})")
                self.game_badge.setObjectName("BadgeOk")
            else:
                self.game_badge.setText("○ 未检测到《崩坏：星穹铁道》窗口")
                self.game_badge.setObjectName("BadgeWarn")
        self.game_badge.style().unpolish(self.game_badge)
        self.game_badge.style().polish(self.game_badge)

    def _on_dry_run_toggled(self, checked: bool) -> None:
        self.config.engine.dry_run = checked
        self._append_log(
            "INFO",
            "已切换为【干跑演练模式】：仅预览 AI 点击标注，不注入真实键鼠。"
            if checked
            else "已切换为【真实操控模式】：将向游戏窗口发送真实键鼠输入。",
        )

    def _toggle_hud(self) -> None:
        show = self.hud_toggle_btn.isChecked()
        self.config.engine.show_hud = show
        if show:
            self.hud.position_top_center()
            self.hud.show()
        else:
            self.hud.hide()

    def _toggle_studio_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _request_admin_restart(self) -> None:
        self._sync_ui_to_config()
        self.config.save()
        if relaunch_as_admin():
            QApplication.quit()
        else:
            QMessageBox.warning(self, "提权失败", "无法请求 UAC 管理员权限，请右键使用「启动_管理员模式.bat」。")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._sync_ui_to_config()
        self.config.save()
        self.engine.stop("应用关闭")
        self.engine.browser_host.stop()
        self.hotkey_watcher.stop()
        self.hud.close()
        self.overlay.close()
        super().closeEvent(event)
