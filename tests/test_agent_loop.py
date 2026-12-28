"""End-to-end mocked tests for StarRailAgentEngine, context compaction, and coordinate mapping."""

from __future__ import annotations

import time
from pathlib import Path

from starrail_cua.agent_loop import AgentCallbacks, AgentState, OverlayEvent, StarRailAgentEngine
from starrail_cua.config import AppConfig
from starrail_cua.prompts import PromptLibrary
from starrail_cua.screen_capture import CapturedFrame, CoordinateMapper
from starrail_cua.vlm_client import COLLAPSED_TEXT, InferenceResult, TurnRecord, VlmSessionClient
from starrail_cua.win32_input import WindowRect


class _FakeCapturer:
    def __init__(self) -> None:
        self.cfg = None
        self.seq = 0

    def reset_diff(self) -> None:
        pass

    def resolve_target_rect(self) -> tuple[WindowRect, bool]:
        return WindowRect(1234, "崩坏：星穹铁道", 999, "StarRail.exe", 100, 50, 1920, 1080, True, False), True

    def capture(self, rect: WindowRect | None = None) -> CapturedFrame:
        self.seq += 1
        r = rect or self.resolve_target_rect()[0]
        return CapturedFrame(
            seq=self.seq,
            captured_at=time.monotonic(),
            rect=r,
            full_w=1280,
            full_h=720,
            full_jpeg_b64="AAAA",
            thumb_jpeg_b64="BBBB",
            preview_rgb=bytes(448 * 256 * 3),
            preview_w=448,
            preview_h=256,
            diff_score=12.5,
            capture_ms=4.2,
        )


class _FakeVlm:
    def __init__(self, script: list[str]) -> None:
        self.script = list(script)
        self.model_cfg = None
        self.engine_cfg = None
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.received_says: list[str] = []

    def reset_client(self) -> None:
        pass

    def reset_history(self) -> None:
        pass

    def infer_turn(self, system_prompt, stamp, full_jpeg_b64, thumb_jpeg_b64, user_say="", on_partial=None, should_abort=None):
        self.received_says.append(user_say)
        program = self.script.pop(0) if self.script else '«done!"结束"»'
        if on_partial:
            on_partial("执行测试动作", program)
        self.total_prompt_tokens += 500
        self.total_completion_tokens += 20
        return InferenceResult(
            raw_text=f"执行测试动作 {program}",
            thought="执行测试动作",
            ril_program=program,
            ttft_ms=85.0,
            total_ms=110.0,
            prompt_tokens=500,
            completion_tokens=20,
            early_stopped=True,
        )


def test_coordinate_mapper_pixels_and_grid():
    rect = WindowRect(1, "崩坏：星穹铁道", 1, "StarRail.exe", 100, 50, 1920, 1080)
    m_px = CoordinateMapper(rect, 1280, 720, "pixels_720p")
    sx, sy = m_px.to_screen(640, 360)
    assert abs(sx - (100 + 960)) <= 1
    assert abs(sy - (50 + 540)) <= 1

    m_grid = CoordinateMapper(rect, 1280, 720, "grid_1000")
    gx, gy = m_grid.to_screen(999, 999)
    assert gx == 100 + 1919
    assert gy == 50 + 1079


def test_vlm_context_compaction_keeps_thumbs_and_collapses_old():
    cfg = AppConfig()
    cfg.engine.keep_thumb_frames = 2
    client = VlmSessionClient(cfg.model, cfg.engine)
    for i in range(5):
        client.history.append(
            TurnRecord(
                turn_id=i + 1,
                stamp=f"turn {i+1}",
                user_say="",
                full_jpeg_b64=None,
                thumb_jpeg_b64=f"THUMB_{i}",
                assistant_reply=f"«noop!»",
            )
        )
    msgs = client.build_messages("SYS", "NOW", "FULL_NOW")
    # 1 system + 5*2 history + 1 current user = 12 messages
    assert len(msgs) == 12
    # First 3 historical user turns should be collapsed
    for hist_i in range(3):
        user_msg = msgs[1 + hist_i * 2]
        assert any(p.get("text") == COLLAPSED_TEXT for p in user_msg["content"])
    # Last 2 historical user turns should retain low-detail thumbnails
    for hist_i in (3, 4):
        user_msg = msgs[1 + hist_i * 2]
        assert any(p.get("type") == "image_url" and p["image_url"]["detail"] == "low" for p in user_msg["content"])
    # Current turn must be high-detail full frame
    assert msgs[-1]["content"][0]["image_url"]["detail"] == "high"


def test_agent_loop_dry_run_and_live_steering(tmp_path: Path):
    cfg = AppConfig()
    cfg.engine.dry_run = True
    cfg.engine.loop_interval_ms = 20
    cfg.engine.save_session_logs = False
    lib = PromptLibrary(custom_path=tmp_path / "p.json")

    fake_vlm = _FakeVlm(
        [
            "«key!f4»",
            "«click!640,360»",
            '«done!"日常测试全部完成"»',
        ]
    )
    turns: list[dict] = []
    overlays: list[OverlayEvent] = []
    states: list[AgentState] = []

    cb = AgentCallbacks(
        on_state=lambda s, _m: states.append(s),
        on_turn=lambda r: turns.append(r),
        on_overlay=lambda ev: overlays.append(ev),
    )
    engine = StarRailAgentEngine(
        cfg,
        lib,
        callbacks=cb,
        vlm_client=fake_vlm,  # type: ignore[arg-type]
        capturer=_FakeCapturer(),  # type: ignore[arg-type]
    )
    engine.steer("先打开星际和平指南")
    engine.start_tasks([("daily_all", "")])
    # Inject a steering directive right after start
    engine.steer("跳过委托直接清体力")
    assert engine._worker is not None
    engine._worker.join(timeout=5.0)
    assert not engine.is_running()
    assert len(turns) == 3
    assert turns[-1]["ril"] == '«done!"日常测试全部完成"»'
    assert any(ev.kind == "click" for ev in overlays)
    assert any("跳过委托直接清体力" in s for s in fake_vlm.received_says)
    assert states[-1] == AgentState.IDLE
