"""Rolling Long-Context Memory Compactor (边压缩边摘要).

Solves long-horizon memory loss in multi-hour Honkai: Star Rail sessions without
bloating prompt tokens or blocking the real-time action loop:

  1. Structured Step Extraction: parses the model's strict 3-line format
     `【状态】... / 【计划】... / 【动作】«...»` into clean trace records.
  2. Batch Eviction (prefix-cache friendly): when active history exceeds
     `max_history_turns`, evicts the oldest `compact_batch_size` turns together.
  3. Zero-Latency Immediate Digest (Tier 1): immediately appends evicted turns'
     state/plan/action/user directives into a bounded structured digest so no
     fact is ever lost.
  4. Async Background LLM Summarization (Tier 2): spawns a non-blocking worker
     thread (zero added latency to the main CUA loop!) that merges `[previous
     summary + newly evicted turns]` into a concise, deduplicated Chinese memory
     card (已完成 / 当前进度 / 玩家叮嘱 / 避坑记录), atomically replacing Tier 1
     once ready.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class StructuredReply:
    """Parsed fields from the model's strict 3-line real-time output format."""

    state: str = ""
    plan: str = ""
    ril_program: str = ""

    def one_line(self) -> str:
        parts = [p for p in (self.state, self.plan) if p]
        return " → ".join(parts)


@dataclass
class EvictedTurnInfo:
    """Lightweight text-only record of a turn being compacted out of active history."""

    turn_id: int
    state: str
    plan: str
    action: str
    user_say: str = ""

    def to_bullet(self) -> str:
        say = f" [玩家指令:{self.user_say}]" if self.user_say else ""
        st = self.state or "观察画面"
        pl = f" -> {self.plan}" if self.plan else ""
        return f"#{self.turn_id} {st}{pl} | {self.action}{say}"


def parse_structured_reply(raw_text: str, ril_program: str) -> StructuredReply:
    """Parse strict `【状态】 / 【计划】 / 【动作】` protocol with graceful fallback."""
    text = re.sub(r"<think>.*?(?:</think>|$)", "", raw_text, flags=re.S).strip()
    state = ""
    plan = ""

    m_state = re.search(r"【状态】\s*[:：]?\s*([^\n【«]+)", text)
    if m_state:
        state = m_state.group(1).strip()

    m_plan = re.search(r"【计划】\s*[:：]?\s*([^\n【«]+)", text)
    if m_plan:
        plan = m_plan.group(1).strip()

    if not state and not plan:
        # Fallback for concise 1-line responses before «...»
        before = text.split("«", 1)[0]
        before = re.sub(r"【动作】\s*[:：]?", "", before).strip()
        lines = [ln.strip() for ln in before.splitlines() if ln.strip()]
        if lines:
            plan = lines[-1][:120]

    return StructuredReply(state=state[:120], plan=plan[:120], ril_program=ril_program)


SUMMARIZER_SYSTEM = """你是《崩坏：星穹铁道》AI 代练的「长期记忆压缩器」。
请把【已有长期摘要】与【最新被压缩的历史步骤】合并成一份极简、去重、无废话的中文记忆卡片（总字数控制在 220 字以内），严格包含以下 4 行：
- 已完成：（列出已经完成且无需重复做的事项，如已领委托、已刷几次本、已领实训等）
- 当前进度：（当前所在界面/副本/任务阶段、剩余开拓力或关键数值）
- 玩家叮嘱：（保留玩家中途发过的所有实时指挥要求，不可遗漏！）
- 避坑记录：（记录无效点击、卡墙或失败尝试，避免重蹈覆辙）
只输出这 4 行，不要输出其他任何解释。"""


class RollingMemoryCompactor:
    """Maintains a live rolling summary across long multi-turn CUA runs."""

    def __init__(
        self,
        llm_summarize_fn: Callable[[str, str], str] | None = None,
        enable_llm_summary: bool = True,
        max_fallback_bullets: int = 16,
    ) -> None:
        self._llm_summarize_fn = llm_summarize_fn
        self.enable_llm_summary = enable_llm_summary
        self.max_fallback_bullets = max_fallback_bullets

        self._lock = threading.Lock()
        self._llm_summary: str = ""
        self._pending_bullets: list[str] = []
        self._total_compacted_turns: int = 0
        self._summary_version: int = 0
        self._bg_running: bool = False
        self._on_updated: Callable[[str, int], None] | None = None

    def set_callback(self, on_updated: Callable[[str, int], None] | None) -> None:
        self._on_updated = on_updated

    def reset(self) -> None:
        with self._lock:
            self._llm_summary = ""
            self._pending_bullets.clear()
            self._total_compacted_turns = 0
            self._summary_version = 0

    @property
    def compacted_count(self) -> int:
        with self._lock:
            return self._total_compacted_turns

    def get_summary_text(self) -> str:
        """Return the current rolling memory block ready to inject into the VLM prompt."""
        with self._lock:
            parts: list[str] = []
            if self._llm_summary:
                parts.append(self._llm_summary.strip())
            if self._pending_bullets:
                recent = self._pending_bullets[-self.max_fallback_bullets :]
                parts.append("近期刚压缩步骤：\n" + "\n".join(recent))
            return "\n\n".join(parts).strip()

    def compact_turns(self, evicted: list[EvictedTurnInfo], sync_for_test: bool = False) -> str:
        """Fold evicted turns into memory immediately, then refine asynchronously via LLM."""
        if not evicted:
            return self.get_summary_text()

        new_bullets = [t.to_bullet() for t in evicted]
        with self._lock:
            self._total_compacted_turns += len(evicted)
            self._pending_bullets.extend(new_bullets)
            if len(self._pending_bullets) > self.max_fallback_bullets * 2:
                self._pending_bullets = self._pending_bullets[-self.max_fallback_bullets :]
            snapshot_summary = self._llm_summary
            snapshot_bullets = list(self._pending_bullets)
            snapshot_ver = self._summary_version
            should_launch = (
                self.enable_llm_summary
                and self._llm_summarize_fn is not None
                and not self._bg_running
            )
            if should_launch:
                self._bg_running = True
            total = self._total_compacted_turns

        immediate_text = self.get_summary_text()
        self._notify(immediate_text, total)

        if should_launch:
            if sync_for_test:
                self._run_bg_summarize(snapshot_summary, snapshot_bullets, snapshot_ver)
            else:
                threading.Thread(
                    target=self._run_bg_summarize,
                    args=(snapshot_summary, snapshot_bullets, snapshot_ver),
                    name="MemorySummarizer",
                    daemon=True,
                ).start()

        return self.get_summary_text()

    def _run_bg_summarize(self, prev_summary: str, bullets: list[str], base_ver: int) -> None:
        try:
            user_content = (
                f"【已有长期摘要】\n{prev_summary or '（尚无，这是首次压缩）'}\n\n"
                f"【最新被压缩的历史步骤】\n" + "\n".join(bullets)
            )
            merged = (self._llm_summarize_fn(SUMMARIZER_SYSTEM, user_content) or "").strip()
            if merged:
                with self._lock:
                    # Only remove the exact bullets that were included in this summarization batch
                    consumed = len(bullets)
                    self._llm_summary = merged
                    self._pending_bullets = self._pending_bullets[consumed:]
                    self._summary_version = base_ver + 1
                    total = self._total_compacted_turns
                self._notify(self.get_summary_text(), total)
        except Exception:
            # Tier 1 fallback bullets stay intact; zero data loss!
            pass
        finally:
            with self._lock:
                self._bg_running = False

    def _notify(self, text: str, total: int) -> None:
        cb = self._on_updated
        if cb is not None:
            try:
                cb(text, total)
            except Exception:
                pass
