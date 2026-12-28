"""Streaming multimodal VLM client with FlashCUA-style context compaction.

Key FlashCUA engineering techniques ported to standard OpenAI-compatible VLM APIs:
  1. Dual-resolution history compaction: only the newest screenshot is sent at full
     `1280x720`; recent history frames shrink to `448x256`; older turns collapse to
     `"This screenshot has been collapsed."` so vision token bills stay minimal.
  2. Streaming SSE decoding with online RIL extraction: emits partial thoughts &
     early-stops as soon as a complete `«action!args»` arrives.
  3. Accurate latency & token telemetry (TTFT ms, decode ms, prompt/completion tokens).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
from openai import OpenAI

from .config import EngineConfig, ModelConfig
from .ril import extract_program, extract_thought

COLLAPSED_TEXT = "This screenshot has been collapsed."


@dataclass
class TurnRecord:
    """One turn in the rolling multimodal CUA conversation."""

    turn_id: int
    stamp: str
    user_say: str
    full_jpeg_b64: str | None
    thumb_jpeg_b64: str | None
    assistant_reply: str = ""


@dataclass
class InferenceResult:
    """Result and latency breakdown of one VLM turn."""

    raw_text: str
    thought: str
    ril_program: str
    ttft_ms: float
    total_ms: float
    prompt_tokens: int
    completion_tokens: int
    early_stopped: bool = False


class VlmSessionClient:
    """OpenAI-compatible streaming VLM client with FlashCUA history compaction."""

    def __init__(self, model_cfg: ModelConfig, engine_cfg: EngineConfig) -> None:
        self.model_cfg = model_cfg
        self.engine_cfg = engine_cfg
        self.history: list[TurnRecord] = []
        self.total_prompt_tokens: int = 0
        self.total_completion_tokens: int = 0
        self.turn_counter: int = 0
        self._client: OpenAI | None = None

    def _get_client(self) -> OpenAI:
        if self._client is None:
            extra_headers: dict[str, str] = {}
            if self.model_cfg.extra_headers_json.strip():
                try:
                    parsed = json.loads(self.model_cfg.extra_headers_json)
                    if isinstance(parsed, dict):
                        extra_headers = {str(k): str(v) for k, v in parsed.items()}
                except Exception:
                    pass
            api_key = self.model_cfg.api_key.strip() or "EMPTY_LOCAL_KEY"
            self._client = OpenAI(
                base_url=self.model_cfg.base_url.strip(),
                api_key=api_key,
                timeout=float(self.model_cfg.timeout_s),
                default_headers=extra_headers or None,
            )
        return self._client

    def reset_client(self) -> None:
        self._client = None

    def reset_history(self) -> None:
        self.history.clear()
        self.turn_counter = 0

    def _compact_history(self) -> None:
        """Trim old turns beyond `max_history_turns`, preserving user steering turns."""
        max_turns = max(4, self.engine_cfg.max_history_turns)
        while len(self.history) > max_turns:
            # Drop the oldest turn that does NOT carry an explicit user directive
            drop_idx = next(
                (i for i, t in enumerate(self.history[:-4]) if not t.user_say),
                0,
            )
            self.history.pop(drop_idx)

    def build_messages(
        self,
        system_prompt: str,
        current_stamp: str,
        current_full_b64: str,
        user_say: str = "",
    ) -> list[dict[str, Any]]:
        """Assemble OpenAI multimodal messages with FlashCUA resolution tiering."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

        n_hist = len(self.history)
        keep_thumbs = max(0, self.engine_cfg.keep_thumb_frames)
        # Keep only the newest `keep_thumbs` historical turns as thumbnails; collapse older ones
        thumb_cutoff = max(0, n_hist - keep_thumbs)

        for idx, turn in enumerate(self.history):
            parts: list[dict[str, Any]] = []
            if idx >= thumb_cutoff and turn.thumb_jpeg_b64:
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{turn.thumb_jpeg_b64}",
                            "detail": "low",
                        },
                    }
                )
            else:
                parts.append({"type": "text", "text": COLLAPSED_TEXT})

            meta = turn.stamp
            if turn.user_say:
                meta = f"{meta}\n【玩家实时指令】: {turn.user_say}".strip()
            if meta:
                parts.append({"type": "text", "text": meta})

            messages.append({"role": "user", "content": parts})
            if turn.assistant_reply:
                messages.append({"role": "assistant", "content": turn.assistant_reply})

        # Current turn: full-resolution screenshot
        cur_parts: list[dict[str, Any]] = [
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{current_full_b64}",
                    "detail": "high",
                },
            }
        ]
        cur_text = current_stamp
        if user_say:
            cur_text = f"{cur_text}\n【玩家实时指令】: {user_say}".strip()
        if cur_text:
            cur_parts.append({"type": "text", "text": cur_text})
        messages.append({"role": "user", "content": cur_parts})
        return messages

    def infer_turn(
        self,
        system_prompt: str,
        stamp: str,
        full_jpeg_b64: str,
        thumb_jpeg_b64: str,
        user_say: str = "",
        on_partial: Callable[[str, str], None] | None = None,
        should_abort: Callable[[], bool] | None = None,
    ) -> InferenceResult:
        """Send current screenshot + compacted history and stream back a RIL action."""
        self._compact_history()
        messages = self.build_messages(system_prompt, stamp, full_jpeg_b64, user_say)
        client = self._get_client()

        t_start = time.perf_counter()
        ttft_ms = 0.0
        raw_chunks: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0
        early_stopped = False
        one_event = self.engine_cfg.one_action_per_turn

        kwargs: dict[str, Any] = {
            "model": self.model_cfg.model.strip(),
            "messages": messages,
            "temperature": self.model_cfg.temperature,
            "top_p": self.model_cfg.top_p,
            "max_tokens": self.model_cfg.max_tokens,
        }
        effort = (self.model_cfg.reasoning_effort or "").strip().lower()
        if effort and effort != "default":
            kwargs["reasoning_effort"] = effort

        def _create_completion(call_kwargs: dict[str, Any]):
            try:
                return client.chat.completions.create(**call_kwargs)
            except Exception as exc:
                # Auto-fallback if gateway/model rejects `reasoning_effort` or `stream_options`
                msg = str(exc).lower()
                retry_kw = dict(call_kwargs)
                changed = False
                if "reasoning_effort" in retry_kw and ("reasoning" in msg or "effort" in msg or "400" in msg):
                    retry_kw.pop("reasoning_effort", None)
                    changed = True
                if "stream_options" in retry_kw and ("stream_options" in msg or "400" in msg):
                    retry_kw.pop("stream_options", None)
                    changed = True
                if changed:
                    return client.chat.completions.create(**retry_kw)
                raise

        if self.model_cfg.stream:
            kwargs["stream"] = True
            stream_kw = {**kwargs, "stream_options": {"include_usage": True}}
            stream = _create_completion(stream_kw)

            try:
                for chunk in stream:
                    if should_abort and should_abort():
                        early_stopped = True
                        break
                    usage = getattr(chunk, "usage", None)
                    if usage is not None:
                        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)

                    choices = getattr(chunk, "choices", None) or []
                    if not choices:
                        continue
                    delta = getattr(choices[0], "delta", None)
                    piece = getattr(delta, "content", None) or ""
                    if not piece:
                        # Some reasoning models emit reasoning_content before content
                        reasoning = getattr(delta, "reasoning_content", None) or ""
                        if reasoning:
                            if ttft_ms == 0.0:
                                ttft_ms = (time.perf_counter() - t_start) * 1000.0
                            if on_partial:
                                on_partial(reasoning, "")
                        continue

                    if ttft_ms == 0.0:
                        ttft_ms = (time.perf_counter() - t_start) * 1000.0
                    raw_chunks.append(piece)
                    joined = "".join(raw_chunks)
                    prog, ended = extract_program(joined, over=False, one=one_event)
                    if on_partial:
                        on_partial(joined, prog)
                    if ended:
                        early_stopped = True
                        break
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
        else:
            resp = _create_completion(kwargs)
            ttft_ms = (time.perf_counter() - t_start) * 1000.0
            content = resp.choices[0].message.content or ""
            raw_chunks.append(content)
            if resp.usage:
                prompt_tokens = int(resp.usage.prompt_tokens or 0)
                completion_tokens = int(resp.usage.completion_tokens or 0)

        total_ms = (time.perf_counter() - t_start) * 1000.0
        if ttft_ms == 0.0:
            ttft_ms = total_ms

        raw_text = "".join(raw_chunks).strip()
        ril_program, _ = extract_program(raw_text, over=True, one=one_event)
        thought = extract_thought(raw_text)

        # Estimate tokens if provider didn't return usage on early-stopped stream
        if completion_tokens == 0 and raw_text:
            completion_tokens = max(1, len(raw_text) // 3)
        if prompt_tokens == 0:
            # Rough estimate: ~1000 tokens for 720p + ~220 per kept thumb + text
            n_thumbs = min(len(self.history), self.engine_cfg.keep_thumb_frames)
            prompt_tokens = 1200 + n_thumbs * 240 + len(system_prompt) // 2

        self.total_prompt_tokens += prompt_tokens
        self.total_completion_tokens += completion_tokens

        # Keep clean canonical form in history (FlashCUA insight: bad syntax breeds itself!)
        canonical_reply = f"{thought}\n{ril_program}".strip() if thought else ril_program
        if not canonical_reply:
            canonical_reply = raw_text

        self.turn_counter += 1
        self.history.append(
            TurnRecord(
                turn_id=self.turn_counter,
                stamp=stamp,
                user_say=user_say,
                full_jpeg_b64=None,  # Release full-res bytes immediately to save RAM
                thumb_jpeg_b64=thumb_jpeg_b64,
                assistant_reply=canonical_reply,
            )
        )

        return InferenceResult(
            raw_text=raw_text,
            thought=thought,
            ril_program=ril_program,
            ttft_ms=ttft_ms,
            total_ms=total_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            early_stopped=early_stopped,
        )

    def test_connection(self) -> tuple[bool, str]:
        """Verify API connectivity and model availability with a minimal prompt."""
        t0 = time.perf_counter()
        try:
            self.reset_client()
            client = self._get_client()
            resp = client.chat.completions.create(
                model=self.model_cfg.model.strip(),
                messages=[
                    {"role": "user", "content": '请仅回复：«noop!»'},
                ],
                max_tokens=20,
                temperature=0.0,
            )
            ms = (time.perf_counter() - t0) * 1000.0
            txt = (resp.choices[0].message.content or "").strip()
            return True, f"连接成功！响应耗时 {ms:.0f} ms，模型回复：{txt}"
        except Exception as exc:
            return False, f"连接失败：{exc}"
