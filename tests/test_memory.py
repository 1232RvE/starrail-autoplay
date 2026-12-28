"""Unit tests for strict structured output parsing and Rolling Memory Compactor (边压缩边摘要)."""

from __future__ import annotations

from starrail_cua.config import AppConfig
from starrail_cua.memory import (
    EvictedTurnInfo,
    RollingMemoryCompactor,
    parse_structured_reply,
)
from starrail_cua.vlm_client import TurnRecord, VlmSessionClient


def test_parse_strict_three_line_format():
    raw = (
        "【状态】当前在星际和平指南-每日实训，开拓力180/240\n"
        "【计划】点击左侧生存索引切换副本列表\n"
        "【动作】«click!300,320»"
    )
    parsed = parse_structured_reply(raw, "«click!300,320»")
    assert "每日实训" in parsed.state
    assert "生存索引" in parsed.plan
    assert parsed.ril_program == "«click!300,320»"
    assert "→" in parsed.one_line()


def test_parse_graceful_fallback_without_labels():
    raw = "打开星际和平指南 «key!f4»"
    parsed = parse_structured_reply(raw, "«key!f4»")
    assert parsed.state == ""
    assert "星际和平指南" in parsed.plan


def test_rolling_memory_tier1_and_tier2_summary():
    calls: list[tuple[str, str]] = []

    def fake_llm(sys_p: str, user_p: str) -> str:
        calls.append((sys_p, user_p))
        return (
            "- 已完成：已领取4个委托并重新派遣；已刷2次拟造花萼\n"
            "- 当前进度：剩余开拓力60，位于生存索引页\n"
            "- 玩家叮嘱：严禁吃燃料，优先刷流萤行迹\n"
            "- 避坑记录：无"
        )

    updates: list[tuple[str, int]] = []
    compactor = RollingMemoryCompactor(llm_summarize_fn=fake_llm, enable_llm_summary=True)
    compactor.set_callback(lambda txt, cnt: updates.append((txt, cnt)))

    batch = [
        EvictedTurnInfo(1, "大世界", "打开手机菜单", "«key!esc»"),
        EvictedTurnInfo(2, "委托页", "一键领取并重派", "«click!980,620»", user_say="严禁吃燃料"),
        EvictedTurnInfo(3, "生存索引", "传送花萼", "«click!950,372»"),
    ]
    summary = compactor.compact_turns(batch, sync_for_test=True)
    assert compactor.compacted_count == 3
    assert len(calls) == 1
    assert "严禁吃燃料" in calls[0][1]
    assert "已完成：已领取4个委托" in summary
    assert len(updates) == 2  # Tier 1 immediate + Tier 2 merged summary


def test_vlm_client_compacts_and_injects_summary_in_long_session():
    cfg = AppConfig()
    cfg.engine.max_history_turns = 8
    cfg.engine.compact_batch_size = 4
    cfg.engine.keep_thumb_frames = 2
    cfg.engine.enable_rolling_summary = False  # Test deterministic Tier 1 compaction cleanly

    client = VlmSessionClient(cfg.model, cfg.engine)
    for i in range(1, 13):
        client.history.append(
            TurnRecord(
                turn_id=i,
                stamp=f"turn {i}",
                user_say="优先刷花萼" if i == 2 else "",
                full_jpeg_b64=None,
                thumb_jpeg_b64=f"THUMB_{i}",
                assistant_reply=f"【状态】第{i}步\n【计划】推进\n【动作】«noop!»",
                state_note=f"第{i}步画面",
                plan_note=f"推进阶段{i}",
                ril_action="«noop!»",
            )
        )
        client._compact_history()

    # Active history stays bounded well below 12 turns!
    assert len(client.history) <= cfg.engine.max_history_turns
    assert client.memory.compacted_count >= 4

    msgs = client.build_messages("BASE_SYS", "NOW", "FULL_B64")
    sys_content = msgs[0]["content"]
    assert "长期滚动记忆摘要" in sys_content
    assert "优先刷花萼" in sys_content
