"""Real-time Skydive/FlashCUA-inspired Star Rail agent execution engine.

Runs a tight capture -> diff-gate -> stream-VLM -> parse-RIL -> execute-input loop
on a dedicated worker thread, emitting structured events for the Floating Skydive HUD,
Click-Through Visual Overlay, and Astral Express Control Studio.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from .browser_runtime import IsolatedBrowserHost
from .config import AppConfig, LOG_DIR
from .prompts import PromptLibrary
from .ril import (
    DRAW_EVENTS,
    RilStep,
    TERMINAL_EVENTS,
    WAIT_EVENTS,
    parse_full_program,
    validate_step,
)
from .screen_capture import CapturedFrame, CoordinateMapper, ScreenCapturer
from .vlm_client import InferenceResult, VlmSessionClient
from .win32_input import WindowRect, Win32InputDriver, focus_window


class AgentState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    WAITING_USER = "waiting_user"
    ERROR = "error"


@dataclass
class OverlayEvent:
    """Visual feedback event dispatched to the transparent click-through overlay."""

    kind: str  # "click" | "move" | "drag" | "point" | "mark" | "arrow" | "note" | "clear" | "key"
    x1: int = 0
    y1: int = 0
    x2: int = 0
    y2: int = 0
    label: str = ""
    rect: WindowRect | None = None


@dataclass
class AgentCallbacks:
    """Thread-safe callback hooks consumed by PySide6 Qt signals."""

    on_state: Callable[[AgentState, str], None] = lambda s, m: None
    on_frame: Callable[[CapturedFrame, bool], None] = lambda f, is_game: None
    on_partial: Callable[[str, str], None] = lambda thought, ril: None
    on_turn: Callable[[dict[str, Any]], None] = lambda rec: None
    on_overlay: Callable[[OverlayEvent], None] = lambda ev: None
    on_ask: Callable[[str], None] = lambda q: None
    on_log: Callable[[str, str], None] = lambda level, msg: None
    on_task_progress: Callable[[int, int, str], None] = lambda idx, total, name: None
    on_memory_updated: Callable[[str, int], None] = lambda summary, count: None


class StarRailAgentEngine:
    """Orchestrates real-time Honkai: Star Rail vision-language automation."""

    def __init__(
        self,
        config: AppConfig,
        prompts: PromptLibrary,
        callbacks: AgentCallbacks | None = None,
        vlm_client: VlmSessionClient | None = None,
        capturer: ScreenCapturer | None = None,
        driver: Win32InputDriver | None = None,
        browser_host: IsolatedBrowserHost | None = None,
    ) -> None:
        self.config = config
        self.prompts = prompts
        self.cb = callbacks or AgentCallbacks()
        self.vlm = vlm_client or VlmSessionClient(config.model, config.engine)
        if hasattr(self.vlm, "memory"):
            self.vlm.memory.set_callback(self.cb.on_memory_updated)
        self.desktop_capturer = capturer or ScreenCapturer(config.engine)
        self.desktop_driver = driver or Win32InputDriver()
        self.browser_host = browser_host or IsolatedBrowserHost(config.engine)
        self._custom_desktop_injected = capturer is not None or driver is not None

        self.state: AgentState = AgentState.IDLE
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._steer_queue: queue.Queue[str] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._task_queue: list[tuple[str, str]] = []  # [(task_id, ad_hoc_text), ...]
        self._last_action_at: float = 0.0
        self._last_error_feedback: str = ""
        self._action_count: int = 0
        self._static_skips: int = 0
        self._log_file: Path | None = None

    @property
    def is_browser_mode(self) -> bool:
        return self.config.engine.runtime_mode == "browser_cloud" and not self._custom_desktop_injected

    @property
    def capturer(self) -> Any:
        return self.browser_host if self.is_browser_mode else self.desktop_capturer

    @property
    def driver(self) -> Any:
        return self.browser_host if self.is_browser_mode else self.desktop_driver

    def is_running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def start_tasks(self, tasks: list[tuple[str, str]]) -> bool:
        """Start executing one or more `(task_id, ad_hoc_instruction)` entries."""
        if not tasks:
            return False
        if self.is_running():
            self.stop("重新启动新任务队列")
            if self._worker is not None:
                self._worker.join(timeout=2.0)

        self._task_queue = list(tasks)
        self._stop_event.clear()
        self._pause_event.clear()
        self._drain_steer_queue()
        self.vlm.model_cfg = self.config.model
        self.vlm.engine_cfg = self.config.engine
        self.vlm.reset_client()
        self.desktop_capturer.cfg = self.config.engine
        self.browser_host.cfg = self.config.engine
        self.capturer.reset_diff()

        if self.config.engine.save_session_logs:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            self._log_file = LOG_DIR / f"session_{ts}.jsonl"
        else:
            self._log_file = None

        self._worker = threading.Thread(target=self._run_queue, name="StarRailCUA", daemon=True)
        self._worker.start()
        return True

    def steer(self, user_instruction: str) -> None:
        """Skydive-style live interruption: inject a user directive mid-flight."""
        text = user_instruction.strip()
        if not text:
            return
        self._steer_queue.put(text)
        self.cb.on_log("USER", f"实时指挥指令已注入：{text}")
        # If paused waiting for user answer, automatically resume with their reply!
        if self.state in (AgentState.WAITING_USER, AgentState.PAUSED):
            self.resume()

    def pause(self, reason: str = "已暂停") -> None:
        if not self.is_running():
            return
        self._pause_event.set()
        self.driver.release_all()
        self._set_state(AgentState.PAUSED, reason)

    def resume(self) -> None:
        if not self.is_running():
            return
        self._pause_event.clear()
        if hasattr(self.driver, "last_agent_pos"):
            self.driver.last_agent_pos = None
        self._set_state(AgentState.RUNNING, "继续执行中…")

    def stop(self, reason: str = "已停止") -> None:
        self._stop_event.set()
        self._pause_event.clear()
        self.driver.release_all()
        self.cb.on_overlay(OverlayEvent(kind="clear"))
        self._set_state(AgentState.IDLE, reason)

    def _set_state(self, state: AgentState, message: str) -> None:
        self.state = state
        self.cb.on_state(state, message)

    def _drain_steer_queue(self) -> list[str]:
        items: list[str] = []
        while True:
            try:
                items.append(self._steer_queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _interruptible_sleep(self, seconds: float) -> bool:
        """Sleep up to `seconds`, waking early on stop or new user steering."""
        end_t = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end_t:
            if self._stop_event.is_set():
                return False
            if not self._steer_queue.empty():
                return True
            time.sleep(min(0.05, max(0.0, end_t - time.monotonic())))
        return not self._stop_event.is_set()

    def _run_queue(self) -> None:
        total = len(self._task_queue)
        self._set_state(AgentState.RUNNING, f"准备启动任务队列（共 {total} 项）…")
        try:
            for idx, (task_id, ad_hoc) in enumerate(self._task_queue, start=1):
                if self._stop_event.is_set():
                    break
                preset = self.prompts.get_task(task_id)
                task_name = preset.name if preset else (ad_hoc[:24] or task_id)
                self.cb.on_task_progress(idx, total, task_name)
                self.cb.on_log("INFO", f"开始执行第 {idx}/{total} 项任务：{task_name}")
                ok = self._run_single_task(task_id, ad_hoc, task_name)
                if not ok or self._stop_event.is_set():
                    break
                if idx < total:
                    self._interruptible_sleep(1.0)
        except Exception as exc:
            self.driver.release_all()
            self.cb.on_log("ERROR", f"执行引擎异常：{exc}")
            self._set_state(AgentState.ERROR, f"异常中断：{exc}")
            return
        finally:
            self.driver.release_all()

        if not self._stop_event.is_set():
            self._set_state(AgentState.IDLE, "队列任务已全部完成")

    def _run_single_task(self, task_id: str, ad_hoc: str, task_name: str) -> bool:
        self.vlm.reset_history()
        self.capturer.reset_diff()
        self._action_count = 0
        self._last_action_at = 0.0
        self._last_error_feedback = ""
        self._static_skips = 0
        if hasattr(self.driver, "last_agent_pos"):
            self.driver.last_agent_pos = None

        preset = self.prompts.get_task(task_id)
        idle_wait_s = (
            (preset.recommended_idle_ms if preset else self.config.engine.idle_poll_ms) / 1000.0
        )

        # In Built-In Browser Mode, ensure the isolated browser host is running
        if self.is_browser_mode:
            if not self.browser_host.is_running:
                self.cb.on_log("INFO", f"正在自动启动内置云游戏浏览器：{self.config.engine.cloud_url}")
                ok, msg = self.browser_host.start(
                    url=self.config.engine.cloud_url,
                    background=self.config.engine.browser_start_background,
                    muted=self.config.engine.browser_mute_audio,
                )
                if not ok:
                    self.cb.on_log("ERROR", msg)
                    self._set_state(AgentState.ERROR, msg)
                    return False
                self.cb.on_log("INFO", msg)

        system_prompt = self.prompts.render_system_prompt(
            task_id=task_id,
            prefs=self.config.hsr,
            capture_w=self.config.engine.capture_width,
            capture_h=self.config.engine.capture_height,
            coord_mode=self.config.model.coord_mode,
            ad_hoc_instruction=ad_hoc,
            runtime_mode="browser_cloud" if self.is_browser_mode else "desktop_native",
        )

        # Gently focus Honkai: Star Rail ONLY in desktop_native mode (never steal focus in browser mode!)
        rect, is_game = self.capturer.resolve_target_rect()
        if not self.is_browser_mode:
            if is_game and not self.config.engine.dry_run:
                focus_window(rect.hwnd)
                self._interruptible_sleep(0.25)
            elif not is_game:
                self.cb.on_log(
                    "WARN",
                    "未检测到运行中的《崩坏：星穹铁道》窗口，当前将捕获主显示器画面（你也可以先打开游戏）。",
                )
        else:
            self.cb.on_log(
                "INFO",
                "已进入【内置浏览器隔离模式】：所有截屏与键鼠均通过 CDP 直连页面，完全不占用你的本机鼠标和键盘！",
            )

        max_steps = max(10, self.config.engine.max_steps_per_task)
        step_num = 0
        no_prog_streak = 0

        while not self._stop_event.is_set() and step_num < max_steps:
            # Handle pause / waiting for user
            while self._pause_event.is_set() and not self._stop_event.is_set():
                time.sleep(0.08)
            if self._stop_event.is_set():
                return False

            # Check manual mouse takeover ONLY in native desktop mode (in browser mode local mouse is free!)
            if (
                not self.is_browser_mode
                and not self.config.engine.dry_run
                and self.config.engine.pause_on_mouse_move
                and getattr(self.driver, "last_agent_pos", None) is not None
                and self.driver.user_took_over_mouse(self.config.engine.mouse_takeover_px)
            ):
                self.pause("检测到玩家手动接管鼠标，已自动暂停（点击继续或输入指令恢复）")
                continue

            rect, is_game = self.capturer.resolve_target_rect()
            frame = self.capturer.capture(rect)
            self.cb.on_frame(frame, is_game)

            pending_says = self._drain_steer_queue()
            user_say = "\n".join(pending_says).strip()

            # Smart static-frame gating: skip redundant VLM calls when screen is frozen
            if (
                step_num > 0
                and not user_say
                and not self._last_error_feedback
                and self.config.engine.skip_static_frames
                and frame.diff_score < self.config.engine.static_diff_threshold
                and self._static_skips < self.config.engine.max_static_skips
            ):
                self._static_skips += 1
                self._set_state(
                    AgentState.RUNNING,
                    f"{task_name} · 画面静止节流中 ({self._static_skips}/{self.config.engine.max_static_skips})",
                )
                self._interruptible_sleep(min(1.0, idle_wait_s))
                continue
            self._static_skips = 0

            # Build FlashCUA-style timing & state stamp
            stamp = self._build_stamp(frame, is_game)
            self._set_state(AgentState.RUNNING, f"{task_name} · 第 {step_num + 1} 步思考中…")

            try:
                result = self.vlm.infer_turn(
                    system_prompt=system_prompt,
                    stamp=stamp,
                    full_jpeg_b64=frame.full_jpeg_b64,
                    thumb_jpeg_b64=frame.thumb_jpeg_b64,
                    user_say=user_say,
                    on_partial=self.cb.on_partial,
                    should_abort=lambda: self._stop_event.is_set() or self._pause_event.is_set(),
                )
            except Exception as exc:
                self.cb.on_log("ERROR", f"VLM 接口调用失败：{exc}")
                self._set_state(AgentState.ERROR, f"AI 接口调用失败：{exc}")
                return False

            if self._stop_event.is_set():
                return False
            if self._pause_event.is_set():
                continue

            step_num += 1
            self._last_error_feedback = ""

            steps = parse_full_program(result.ril_program) if result.ril_program else []
            record = {
                "ts": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "task": task_name,
                "step": step_num,
                "thought": result.thought,
                "ril": result.ril_program or "(无指令)",
                "capture_ms": round(frame.capture_ms, 1),
                "ttft_ms": round(result.ttft_ms, 1),
                "total_ms": round(result.total_ms, 1),
                "diff": round(frame.diff_score, 2),
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "cum_tokens": self.vlm.total_prompt_tokens + self.vlm.total_completion_tokens,
                "user_say": user_say,
                "dry_run": self.config.engine.dry_run,
            }
            self.cb.on_turn(record)
            self._append_jsonl(record)

            if not steps:
                no_prog_streak += 1
                self._last_error_feedback = (
                    '上一次回复未包含有效的 «event!args» 指令，因此未执行任何操作。'
                    '如果任务已完成请输出 «done!"总结"»；否则请输出合法 RIL 指令。'
                )
                self.cb.on_log("WARN", f"第 {step_num} 步未解析出 RIL 指令：{result.raw_text[:120]}")
                if no_prog_streak >= 3:
                    self._set_state(AgentState.PAUSED, "模型连续多次未输出有效操作指令，已暂停")
                    self._pause_event.set()
                continue
            no_prog_streak = 0

            # Execute parsed step(s)
            mapper = CoordinateMapper(
                rect=frame.rect,
                model_w=frame.full_w,
                model_h=frame.full_h,
                coord_mode=self.config.model.coord_mode,
            )

            outcome, wait_override_s = self._execute_steps(steps, mapper, frame.rect)
            if outcome == "done":
                return True
            if outcome == "fail":
                return False
            if outcome == "ask":
                self._pause_event.set()
                continue

            # Loop pacing
            if wait_override_s is not None:
                self._interruptible_sleep(wait_override_s)
            else:
                self._interruptible_sleep(self.config.engine.loop_interval_ms / 1000.0)

        if step_num >= max_steps:
            self.cb.on_log("WARN", f"任务「{task_name}」达到最大步数上限 ({max_steps})，已安全停止。")
        return True

    def _build_stamp(self, frame: CapturedFrame, is_game: bool) -> str:
        parts: list[str] = []
        if self._action_count > 0 and self._last_action_at > 0:
            age = max(0.0, frame.captured_at - self._last_action_at)
            parts.append(f"Taken {age:.2f} s after your last action.")
        else:
            parts.append("Initial screenshot of this task.")
        if self.driver.pressed_keys:
            parts.append(f"Held down: {', '.join(self.driver.pressed_keys)}.")
        win_tag = f"Game window ({frame.rect.title})" if is_game else "Primary monitor"
        parts.append(f"Source: {win_tag} {frame.rect.width}x{frame.rect.height} -> {frame.full_w}x{frame.full_h}.")
        if self._last_error_feedback:
            parts.append(f"Error: {self._last_error_feedback}")
        return " ".join(parts)

    def _execute_steps(
        self,
        steps: list[RilStep],
        mapper: CoordinateMapper,
        rect: WindowRect,
    ) -> tuple[str, float | None]:
        """Validate and dispatch RIL step(s). Returns `(outcome, wait_override_s)`."""
        dry = self.config.engine.dry_run
        wait_override_s: float | None = None

        for step in steps:
            if self._stop_event.is_set():
                return ("fail", None)

            err = validate_step(step)
            if err:
                self._last_error_feedback = f"指令语法错误：{err}（未执行，请修正参数后重试）"
                self.cb.on_log("WARN", self._last_error_feedback)
                return ("continue", 0.3)

            if step.kind == "text":
                self.cb.on_log("ACTION", f'输入文本: "{step.text}"' + (" [干跑]" if dry else ""))
                if not dry:
                    self.driver.type_text(step.text)
                self._action_count += 1
                self._last_action_at = time.monotonic()
                continue

            name = step.name
            args = step.args
            held = step.held

            # Lifecycle / terminal events
            if name == "done":
                summary = args[0] if args else "任务已完成"
                self.driver.release_all()
                self.cb.on_log("DONE", f"任务完成：{summary}")
                self._set_state(AgentState.IDLE, f"已完成：{summary}")
                return ("done", None)

            if name == "fail":
                reason = args[0] if args else "未能完成任务"
                self.driver.release_all()
                self.cb.on_log("ERROR", f"任务中止：{reason}")
                self._set_state(AgentState.ERROR, f"任务失败：{reason}")
                return ("fail", None)

            if name == "ask":
                question = args[0] if args else "需要你的决定，请在悬浮窗回复指令。"
                self.driver.release_all()
                self.cb.on_log("ASK", f"AI 询问玩家：{question}")
                self._set_state(AgentState.WAITING_USER, f"等待玩家回复：{question}")
                self.cb.on_ask(question)
                return ("ask", None)

            if name == "answer":
                msg = args[0] if args else ""
                self.cb.on_log("INFO", f"AI 回答：{msg}")
                self._set_state(AgentState.RUNNING, msg or "已回复")
                return ("continue", 0.5)

            # Wait / Noop events
            if name in WAIT_EVENTS:
                if args:
                    ms = float(args[0])
                    wait_override_s = max(0.2, min(15.0, ms / 1000.0))
                else:
                    wait_override_s = max(0.4, self.config.engine.idle_poll_ms / 1000.0)
                return ("continue", wait_override_s)

            # Overlay-only visual drawing events (FlashCUA Overlay)
            if name in DRAW_EVENTS:
                self._dispatch_overlay_draw(name, args, mapper, rect)
                return ("continue", 0.25)

            # Mouse & keyboard actions
            self._dispatch_input_action(name, args, held, mapper, rect, dry)
            self._action_count += 1
            self._last_action_at = time.monotonic()

        return ("continue", wait_override_s)

    def _dispatch_overlay_draw(
        self,
        name: str,
        args: list[str],
        mapper: CoordinateMapper,
        rect: WindowRect,
    ) -> None:
        if name == "clear":
            self.cb.on_overlay(OverlayEvent(kind="clear", rect=rect))
        elif name == "point":
            x, y = mapper.to_local_overlay(float(args[0]), float(args[1]))
            self.cb.on_overlay(OverlayEvent(kind="point", x1=x, y1=y, rect=rect))
        elif name in ("mark", "arrow"):
            x1, y1 = mapper.to_local_overlay(float(args[0]), float(args[1]))
            x2, y2 = mapper.to_local_overlay(float(args[2]), float(args[3]))
            self.cb.on_overlay(OverlayEvent(kind=name, x1=x1, y1=y1, x2=x2, y2=y2, rect=rect))
        elif name == "note":
            x, y = mapper.to_local_overlay(float(args[0]), float(args[1]))
            self.cb.on_overlay(OverlayEvent(kind="note", x1=x, y1=y, label=args[2], rect=rect))

    def _dispatch_input_action(
        self,
        name: str,
        args: list[str],
        held: list[str],
        mapper: CoordinateMapper,
        rect: WindowRect,
        dry: bool,
    ) -> None:
        if name in ("click", "right", "middle", "double", "triple"):
            btn = "right" if name == "right" else "middle" if name == "middle" else "left"
            cnt = 2 if name == "double" else 3 if name == "triple" else 1
            if len(args) == 2:
                sx, sy = mapper.to_screen(float(args[0]), float(args[1]))
                lx, ly = mapper.to_local_overlay(float(args[0]), float(args[1]))
                self.cb.on_overlay(
                    OverlayEvent(kind="click", x1=lx, y1=ly, label=f"{name}", rect=rect)
                )
                if not dry:
                    self.driver.click(sx, sy, button=btn, clicks=cnt, held_modifiers=held)
            else:
                if not dry:
                    self.driver.click(None, None, button=btn, clicks=cnt, held_modifiers=held)

        elif name == "move":
            sx, sy = mapper.to_screen(float(args[0]), float(args[1]))
            lx, ly = mapper.to_local_overlay(float(args[0]), float(args[1]))
            self.cb.on_overlay(OverlayEvent(kind="move", x1=lx, y1=ly, rect=rect))
            if not dry:
                self.driver.move_to(sx, sy, steps=4)

        elif name == "drag":
            x1, y1 = mapper.to_screen(float(args[0]), float(args[1]))
            x2, y2 = mapper.to_screen(float(args[2]), float(args[3]))
            lx1, ly1 = mapper.to_local_overlay(float(args[0]), float(args[1]))
            lx2, ly2 = mapper.to_local_overlay(float(args[2]), float(args[3]))
            self.cb.on_overlay(OverlayEvent(kind="drag", x1=lx1, y1=ly1, x2=lx2, y2=ly2, rect=rect))
            if not dry:
                self.driver.drag(x1, y1, x2, y2)

        elif name == "scroll":
            n = int(round(float(args[0])))
            if len(args) == 3:
                sx, sy = mapper.to_screen(float(args[1]), float(args[2]))
                lx, ly = mapper.to_local_overlay(float(args[1]), float(args[2]))
                self.cb.on_overlay(
                    OverlayEvent(kind="move", x1=lx, y1=ly, label=f"scroll {n}", rect=rect)
                )
                if not dry:
                    self.driver.scroll(n, sx, sy)
            else:
                if not dry:
                    self.driver.scroll(n)

        elif name == "mousedown":
            if len(args) == 2:
                sx, sy = mapper.to_screen(float(args[0]), float(args[1]))
                if not dry:
                    self.driver.mouse_press(sx, sy)
            elif not dry:
                self.driver.mouse_press()

        elif name == "mouseup":
            if len(args) == 2:
                sx, sy = mapper.to_screen(float(args[0]), float(args[1]))
                if not dry:
                    self.driver.mouse_release(sx, sy)
            elif not dry:
                self.driver.mouse_release()

        elif name == "key":
            self.cb.on_overlay(
                OverlayEvent(kind="key", label="+".join(args).upper(), rect=rect)
            )
            if not dry:
                self.driver.tap_keys(args)

        elif name == "keydown":
            self.cb.on_overlay(
                OverlayEvent(kind="key", label=f"HOLD {'+'.join(args).upper()}", rect=rect)
            )
            if not dry:
                for k in args:
                    self.driver.key_down(k)

        elif name == "keyup":
            if not dry:
                if not args:
                    self.driver.release_all()
                else:
                    for k in args:
                        self.driver.key_up(k)

        elif name == "hold":
            keys = args[:-1]
            ms = int(round(float(args[-1])))
            self.cb.on_overlay(
                OverlayEvent(
                    kind="key",
                    label=f"HOLD {'+'.join(keys).upper()} {ms}ms",
                    rect=rect,
                )
            )
            if not dry:
                self.driver.hold_keys(keys, ms, stop_event=self._stop_event)

        elif name == "turn":
            dx = int(round(float(args[0])))
            dy = int(round(float(args[1])))
            self.cb.on_overlay(
                OverlayEvent(kind="key", label=f"CAM ({dx:+d}, {dy:+d})", rect=rect)
            )
            if not dry:
                self.driver.turn_camera(dx, dy)

    def _append_jsonl(self, record: dict[str, Any]) -> None:
        if self._log_file is None:
            return
        try:
            with self._log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass
