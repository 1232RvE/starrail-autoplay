"""Configuration management and AI provider presets for StarRail FlashCUA."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

IS_FROZEN = bool(getattr(sys, "frozen", False))


def _resolve_roots() -> tuple[Path, Path, Path]:
    """Resolve (app_root, resource_root, data_dir) for both source and frozen EXE builds.

    - Source run: all three point to the repo root (`F:\\StarRailFlashCUA`).
    - Frozen EXE (PyInstaller / Inno Setup):
        * app_root      = directory containing `StarRailFlashCUA.exe`
        * resource_root = PyInstaller `_MEIPASS` bundle directory (fallback: app_root)
        * data_dir      = `%LOCALAPPDATA%\\StarRailFlashCUA` (guaranteed writable even when
                          installed under `C:\\Program Files`), overridable via
                          `STARRAIL_CUA_DATA_DIR` or a `portable.flag` file beside the EXE.
    """
    if IS_FROZEN:
        app_root = Path(sys.executable).resolve().parent
        resource_root = Path(getattr(sys, "_MEIPASS", app_root))
        env_dir = os.environ.get("STARRAIL_CUA_DATA_DIR", "").strip()
        if env_dir:
            data_dir = Path(env_dir)
        elif (app_root / "portable.flag").exists():
            data_dir = app_root
        else:
            local_app = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            base = Path(local_app) if local_app else Path.home()
            data_dir = base / "StarRailFlashCUA"
        return app_root, resource_root, data_dir

    app_root = Path(__file__).resolve().parent.parent
    env_dir = os.environ.get("STARRAIL_CUA_DATA_DIR", "").strip()
    data_dir = Path(env_dir) if env_dir else app_root
    return app_root, app_root, data_dir


APP_ROOT, RESOURCE_ROOT, DATA_DIR = _resolve_roots()
DEFAULT_CONFIG_PATH = DATA_DIR / "config.json"
CUSTOM_PROMPTS_PATH = DATA_DIR / "user_prompts.json"
DEFAULT_PROFILE_DIR = DATA_DIR / "browser_profile"
LOG_DIR = DATA_DIR / "logs"


def get_asset_path(rel_path: str) -> Path:
    """Locate a bundled asset in frozen `_MEIPASS`, install dir, or source tree."""
    for root in (RESOURCE_ROOT, APP_ROOT):
        cand = root / rel_path
        if cand.exists():
            return cand
    return RESOURCE_ROOT / rel_path

# Ready-to-use presets for major VLM providers (OpenAI-compatible SSE streaming)
PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "deepseek_official": {
        "label": "DeepSeek 官方 API (deepseek-flash 原生视觉极速 · 推荐)",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "coord_mode": "pixels_720p",
        "reasoning_effort": "default",
        "note": "官方直连极速（实测 ~1.5-2.2s/步，像素定位误差 1-2px），原生支持前缀缓存省流；深度复杂解谜可切 deepseek-v4-pro。",
    },
    "openai_compat": {
        "label": "通用 OpenAI 兼容 / New-API 中转站",
        "base_url": "http://127.0.0.1:3000/v1",
        "model": "gpt-4o",
        "coord_mode": "pixels_720p",
        "note": "支持 New-API / One-API / 各类中转站，按需填写地址和视觉模型名。",
    },
    "dashscope_qwen": {
        "label": "通义千问 Qwen-VL (阿里云 DashScope)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen2.5-vl-72b-instruct",
        "coord_mode": "pixels_720p",
        "note": "推荐 qwen2.5-vl-72b-instruct / qwen-vl-max / qwen3-vl-plus，中文游戏 UI 识别与坐标定位极强。",
    },
    "siliconflow": {
        "label": "硅基流动 SiliconFlow (Qwen-VL / GLM-4V)",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "coord_mode": "pixels_720p",
        "note": "国内直连速度快，性价比高，适合日常挂机。",
    },
    "openrouter": {
        "label": "OpenRouter (Gemini / DeepSeek / GPT / Qwen)",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemini-2.5-flash",
        "coord_mode": "grid_1000",
        "note": "聚合多家顶尖多模态模型，gemini-2.5-flash 响应快且便宜，亦可切换 GPT / Qwen / DeepSeek。",
    },
    "openai_official": {
        "label": "OpenAI 官方 (GPT-4o / GPT-4.1)",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o",
        "coord_mode": "pixels_720p",
        "note": "OpenAI 官方接口，需自备网络环境。",
    },
    "gemini_compat": {
        "label": "Google Gemini (OpenAI 兼容端点)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-2.5-flash",
        "coord_mode": "grid_1000",
        "note": "Gemini 2.5 Flash / Pro 具备极佳视觉理解与低延迟，适合连续视觉决策。",
    },
    "local_vllm": {
        "label": "本地 vLLM / SGLang / FlashCUA 极速服务",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "Qwen/Qwen2.5-VL-7B-Instruct",
        "coord_mode": "pixels_720p",
        "note": "类似 FlashCUA 的本地 GPU 极速部署，零 API 费用、延迟最低！",
    },
    "local_ollama": {
        "label": "本地 Ollama (Qwen2.5-VL / MiniCPM-V)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5vl:7b",
        "coord_mode": "pixels_720p",
        "note": "本地 Ollama OpenAI 兼容端点，零费用隐私运行。",
    },
}


@dataclass
class ModelConfig:
    """VLM connection and inference settings."""

    provider_preset: str = "dashscope_qwen"
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: str = ""
    model: str = "qwen2.5-vl-72b-instruct"
    temperature: float = 0.25
    top_p: float = 0.9
    max_tokens: int = 1024
    timeout_s: float = 45.0
    stream: bool = True
    # FlashCUA insight: Qwen VLMs excel at 1280x720 pixel coordinates;
    # Gemini / some CUA models excel at 0..999 normalized grid ("grid_1000").
    coord_mode: str = "pixels_720p"  # "pixels_720p" | "grid_1000"
    # FlashCUA insight: disable or lower reasoning effort ("none" / "low") for real-time CUA
    # to avoid 5-15s hidden thinking delay before emitting an 8-token RIL click!
    reasoning_effort: str = "none"  # "default" | "none" | "low" | "medium"
    extra_headers_json: str = ""


@dataclass
class EngineConfig:
    """FlashCUA-inspired capture, context compaction, and safety settings."""

    # Runtime execution mode:
    # - "browser_cloud": Isolated built-in Chromium/Edge running Cloud HSR (`sr.mihoyo.com/cloud/`),
    #                    NEVER occupies local mouse/keyboard/foreground screen!
    # - "desktop_native": Local Windows `StarRail.exe` via Win32 SendInput + mss capture.
    runtime_mode: str = "browser_cloud"  # "browser_cloud" | "desktop_native"
    cloud_url: str = "https://sr.mihoyo.com/cloud/"
    browser_start_background: bool = False
    browser_mute_audio: bool = True

    # Screen & capture
    capture_width: int = 1280
    capture_height: int = 720
    thumb_width: int = 448
    thumb_height: int = 256
    jpeg_quality: int = 78
    target_window_titles: list[str] = field(
        default_factory=lambda: [
            "崩坏：星穹铁道",
            "Honkai: Star Rail",
            "Star Rail",
        ]
    )
    target_process_names: list[str] = field(
        default_factory=lambda: ["StarRail.exe"]
    )
    capture_mode: str = "game_window"  # "game_window" | "primary_monitor"

    # FlashCUA-style loop & token-saving controls
    loop_interval_ms: int = 350        # Min pause between frames in active mode
    idle_poll_ms: int = 1800           # Wait interval when model returns noop!
    static_diff_threshold: float = 0.8 # Mean abs pixel diff (0-255); below = static
    skip_static_frames: bool = True    # Save tokens during loading / auto-battle
    max_static_skips: int = 5          # Force a fresh check after N skipped frames
    keep_full_frames: int = 1          # Only newest N screenshots stay full-res
    keep_thumb_frames: int = 5         # Recent N-1..M frames kept as 448x256 thumbs
    max_history_turns: int = 16        # Trigger rolling compaction + summary beyond this window
    compact_batch_size: int = 6        # Evict & summarize N oldest turns per batch (prefix-cache friendly)
    enable_rolling_summary: bool = True  # Background LLM summarization while compacting old turns
    one_action_per_turn: bool = True   # FlashCUA lesson: 1 action per screenshot

    # Safety & human-in-the-loop
    dry_run: bool = False              # Preview AI clicks on overlay without injecting input
    show_overlay: bool = True          # Click-through visual cursor/ripple/annotations
    show_hud: bool = True              # Skydive-style floating capsule bar
    exclude_from_capture: bool = True  # WDA_EXCLUDEFROMCAPTURE so AI never sees HUD/overlay
    pause_on_mouse_move: bool = True   # Auto-pause if user grabs mouse manually
    mouse_takeover_px: int = 140       # Distance threshold for manual takeover detection
    emergency_hotkey: str = "F12"      # Global emergency stop key ("F12" or "Ctrl+Shift+X")
    save_session_logs: bool = True
    max_steps_per_task: int = 220      # Safety cap per task run

    # Optional ASR / Voice command (Skydive-style)
    asr_enabled: bool = False
    asr_base_url: str = ""
    asr_api_key: str = ""
    asr_model: str = "whisper-1"


@dataclass
class TaskPreferences:
    """User-customizable parameters injected into HSR task prompts."""

    stamina_target: str = "拟造花萼（金）或用户当前需要刷取的角色行迹/遗器副本（默认优先刷当前体力最高收益的拟造花萼/侵蚀隧洞）"
    stamina_runs: str = "清空当前全部开拓力（保留后备开拓力不动，除非明确要求）"
    allow_use_fuel: bool = False
    allow_use_reserve_stamina: bool = False
    borrow_support: bool = True
    support_preference: str = "优先借用高等级强力输出角色（如满级主C）"
    story_mode: str = "极速推进模式（优先点击右上角跳过按钮；无跳过时高频推进对话，自动选择选项）"
    universe_mode: str = "差分宇宙 · 周期演算（优先拿满每周积分奖励）"
    echo_of_war_target: str = "最新解锁的历战余响周本（打满每周3次）"
    currency_war_strategy: str = "优先使用已导入攻略码高亮推荐牌；无攻略码时走「3群攻/2银河学者过渡 → 阿格莱雅1雅1鞋(3昼之半神+3能量+反重力皮靴)」或贝洛伯格造物引擎"
    abyss_strategy: str = "先快速通关跳低层，按弱点与环境自动配队推进混沌回忆/虚构叙事/末日幻影/异相仲裁（先打骑士关削弱王棋），打完一键领星琼与干涉密钥"
    cloud_queue_policy: str = "优先点击「普通队列」（消耗免费时长，省星云币）；若普通队列未出现或无需排队则直接进入"
    event_focus: str = "优先领取签到奖励、双倍活动次数，再推进当前版本限时主活动"
    custom_global_notes: str = ""


@dataclass
class AppConfig:
    """Top-level persistent application configuration."""

    model: ModelConfig = field(default_factory=ModelConfig)
    engine: EngineConfig = field(default_factory=EngineConfig)
    hsr: TaskPreferences = field(default_factory=TaskPreferences)
    last_task_ids: list[str] = field(default_factory=lambda: ["daily_all"])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        cfg = cls()
        if isinstance(data.get("model"), dict):
            for k, v in data["model"].items():
                if hasattr(cfg.model, k):
                    setattr(cfg.model, k, v)
        if isinstance(data.get("engine"), dict):
            for k, v in data["engine"].items():
                if hasattr(cfg.engine, k):
                    setattr(cfg.engine, k, v)
        if isinstance(data.get("hsr"), dict):
            for k, v in data["hsr"].items():
                if hasattr(cfg.hsr, k):
                    setattr(cfg.hsr, k, v)
        if isinstance(data.get("last_task_ids"), list):
            cfg.last_task_ids = [str(x) for x in data["last_task_ids"]]
        return cfg

    def save(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG_PATH) -> "AppConfig":
        if not path.exists():
            cfg = cls()
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return cls.from_dict(raw)
        except Exception:
            pass
        return cls()
