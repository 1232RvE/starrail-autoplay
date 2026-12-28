"""Head-to-head latency & token benchmark:
StarRail FlashCUA (RIL + SSE Early-Stop + Dual-Res Context Compaction)
vs.
Traditional Computer Use (Structured JSON / Verbose Reasoning + Full-Res History).

Reads API credentials ONLY from local `config.json` (git-ignored) or env vars
`STARRAIL_API_KEY` / `STARRAIL_BASE_URL` / `STARRAIL_MODEL` — never stores secrets.
"""

from __future__ import annotations

import base64
import io
import json
import os
import statistics
import sys
import time
from pathlib import Path

from openai import OpenAI
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from starrail_cua.config import AppConfig, DEFAULT_CONFIG_PATH
from starrail_cua.prompts import PromptLibrary
from starrail_cua.vlm_client import VlmSessionClient


def _make_hsr_frame(title: str, subtitle: str, button_text: str, bx: int, by: int, bw: int = 240, bh: int = 64) -> tuple[str, str]:
    """Generate a realistic 1280x720 HSR-like UI frame + its 448x256 thumbnail as base64 JPEGs."""
    img = Image.new("RGB", (1280, 720), (14, 21, 40))
    d = ImageDraw.Draw(img)
    # Top HUD bar
    d.rectangle([0, 0, 1280, 56], fill=(20, 30, 56))
    d.text((28, 18), f"Honkai: Star Rail  |  {title}", fill=(244, 208, 120))
    d.text((1040, 18), "Trailblaze Power: 180/240", fill=(125, 211, 252))
    # Main card
    d.rounded_rectangle([140, 110, 1140, 620], radius=18, fill=(24, 35, 64), outline=(72, 98, 156), width=2)
    d.text((180, 150), title, fill=(245, 248, 255))
    d.text((180, 200), subtitle, fill=(168, 188, 224))
    # Action button
    d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=12, fill=(232, 193, 112), outline=(255, 240, 200), width=2)
    d.text((bx + 36, by + 22), button_text, fill=(15, 20, 35))

    full_buf = io.BytesIO()
    img.save(full_buf, format="JPEG", quality=78)
    full_b64 = base64.b64encode(full_buf.getvalue()).decode("ascii")

    thumb = img.resize((448, 256), Image.Resampling.BILINEAR)
    thumb_buf = io.BytesIO()
    thumb.save(thumb_buf, format="JPEG", quality=66)
    thumb_b64 = base64.b64encode(thumb_buf.getvalue()).decode("ascii")
    return full_b64, thumb_b64


SCENARIO = [
    ("Overworld Exploration", "Press F4 to open Interastral Peace Guide", "[F4] Guide", 960, 14, 150, 32),
    ("Interastral Peace Guide - Daily Training", "Switch to Survival Index tab on left", "Survival Index", 190, 290, 220, 60),
    ("Survival Index - Calyx (Golden)", "Click Teleport to Bud of Memories", "Teleport", 840, 340, 220, 64),
    ("Calyx Preparation Screen", "Start 6-wave Calyx Challenge", "Start Challenge", 850, 520, 240, 64),
    ("Combat Turn 1 (Auto-Battle OFF)", "Press V to enable Auto-Battle", "Auto [V] OFF", 920, 140, 190, 48),
]


TRADITIONAL_SYSTEM = """You are a standard GUI Computer-Use Agent playing Honkai: Star Rail on a 1280x720 desktop.
For every screenshot, carefully analyze the screen, verify whether the previous action succeeded,
plan your next step, and return a complete JSON object matching this schema (no markdown fences):
{
  "screen_analysis": "Detailed description of visible UI elements and game state",
  "previous_action_check": "Whether the previous action took effect",
  "reasoning": "Step-by-step explanation of why this action is chosen",
  "action": {
    "type": "click | key | wait | done",
    "x": 640,
    "y": 360,
    "key": "f4",
    "description": "Human-readable action label"
  }
}
"""


def run_flashcua_bench(cfg: AppConfig, frames: list[tuple[str, str]]) -> list[dict]:
    prompts = PromptLibrary()
    sys_prompt = prompts.render_system_prompt(
        task_id="daily_stamina",
        prefs=cfg.hsr,
        capture_w=1280,
        capture_h=720,
        coord_mode="pixels_720p",
        runtime_mode="browser_cloud",
    )
    # Keep 2 thumbnails + collapse older frames to measure FlashCUA compaction clearly over 5 turns
    cfg.engine.keep_thumb_frames = 2
    cfg.model.stream = True
    client = VlmSessionClient(cfg.model, cfg.engine)

    results = []
    for i, ((title, _, _, _, _, _, _), (full_b64, thumb_b64)) in enumerate(zip(SCENARIO, frames), start=1):
        stamp = (
            "Initial screenshot of this task. Source: Cloud Browser 1280x720."
            if i == 1
            else f"Taken 1.25 s after your last action. Source: Cloud Browser 1280x720."
        )
        r = client.infer_turn(
            system_prompt=sys_prompt,
            stamp=stamp,
            full_jpeg_b64=full_b64,
            thumb_jpeg_b64=thumb_b64,
        )
        results.append(
            {
                "turn": i,
                "scene": title,
                "ttft_ms": round(r.ttft_ms, 1),
                "action_ms": round(r.total_ms, 1),
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "output": r.ril_program or r.raw_text[:60],
                "early_stopped": r.early_stopped,
            }
        )
    return results


def run_traditional_bench(cfg: AppConfig, frames: list[tuple[str, str]]) -> list[dict]:
    client = OpenAI(base_url=cfg.model.base_url, api_key=cfg.model.api_key, timeout=45.0)
    messages: list[dict] = [{"role": "system", "content": TRADITIONAL_SYSTEM}]
    results = []

    for i, ((title, _, _, _, _, _, _), (full_b64, _)) in enumerate(zip(SCENARIO, frames), start=1):
        # Traditional CUA keeps full-resolution screenshots in history and waits for full JSON response
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{full_b64}", "detail": "high"},
                    },
                    {
                        "type": "text",
                        "text": f"Step {i}/5. Task: Clear daily stamina in Honkai: Star Rail (Calyx Golden). Return JSON action.",
                    },
                ],
            }
        )

        t0 = time.perf_counter()
        ttft_ms = 0.0
        chunks: list[str] = []
        p_tok = 0
        c_tok = 0

        stream = client.chat.completions.create(
            model=cfg.model.model,
            messages=messages,
            temperature=0.25,
            max_tokens=512,
            stream=True,
            stream_options={"include_usage": True},
        )
        for ch in stream:
            usage = getattr(ch, "usage", None)
            if usage is not None:
                p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
            choices = getattr(ch, "choices", None) or []
            if not choices:
                continue
            piece = getattr(choices[0].delta, "content", None) or ""
            if piece:
                if ttft_ms == 0.0:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                chunks.append(piece)
        total_ms = (time.perf_counter() - t0) * 1000.0
        text = "".join(chunks).strip()
        if c_tok == 0:
            c_tok = max(1, len(text) // 3)
        messages.append({"role": "assistant", "content": text})

        short_act = text.replace("\n", " ")[:72]
        results.append(
            {
                "turn": i,
                "scene": title,
                "ttft_ms": round(ttft_ms, 1),
                "action_ms": round(total_ms, 1),
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "output": short_act,
            }
        )
    return results


def main() -> None:
    cfg = AppConfig.load(DEFAULT_CONFIG_PATH)
    if os.getenv("STARRAIL_BASE_URL"):
        cfg.model.base_url = os.environ["STARRAIL_BASE_URL"]
    if os.getenv("STARRAIL_API_KEY"):
        cfg.model.api_key = os.environ["STARRAIL_API_KEY"]
    if os.getenv("STARRAIL_MODEL"):
        cfg.model.model = os.environ["STARRAIL_MODEL"]

    if not cfg.model.api_key:
        print("ERROR: Missing API key in config.json or STARRAIL_API_KEY")
        sys.exit(1)

    print(f"Benchmarking model={cfg.model.model} endpoint={cfg.model.base_url}")
    frames = [_make_hsr_frame(*row) for row in SCENARIO]

    # Warm-up 1 minimal request so TCP/TLS connection is warm for both modes equally
    OpenAI(base_url=cfg.model.base_url, api_key=cfg.model.api_key).chat.completions.create(
        model=cfg.model.model, messages=[{"role": "user", "content": "hi"}], max_tokens=5
    )

    print("\n--- [A] Running StarRail FlashCUA (RIL + SSE Early-Stop + Dual-Res Compaction) ---")
    fc = run_flashcua_bench(cfg, frames)
    for r in fc:
        print(
            f"  Turn {r['turn']}: TTFT={r['ttft_ms']:6.1f}ms | Action={r['action_ms']:6.1f}ms | "
            f"PromptTok={r['prompt_tokens']:5d} | OutTok={r['completion_tokens']:3d} | {r['output']}"
        )

    print("\n--- [B] Running Traditional Computer Use (JSON CoT + Full-Res History) ---")
    tr = run_traditional_bench(cfg, frames)
    for r in tr:
        print(
            f"  Turn {r['turn']}: TTFT={r['ttft_ms']:6.1f}ms | Action={r['action_ms']:6.1f}ms | "
            f"PromptTok={r['prompt_tokens']:5d} | OutTok={r['completion_tokens']:3d} | {r['output']}"
        )

    fc_act_avg = statistics.mean(r["action_ms"] for r in fc)
    tr_act_avg = statistics.mean(r["action_ms"] for r in tr)
    fc_ttft_avg = statistics.mean(r["ttft_ms"] for r in fc)
    tr_ttft_avg = statistics.mean(r["ttft_ms"] for r in tr)
    fc_out_avg = statistics.mean(r["completion_tokens"] for r in fc)
    tr_out_avg = statistics.mean(r["completion_tokens"] for r in tr)
    fc_ptok_sum = sum(r["prompt_tokens"] for r in fc)
    tr_ptok_sum = sum(r["prompt_tokens"] for r in tr)

    speedup = tr_act_avg / max(1.0, fc_act_avg)
    latency_saved_pct = (1.0 - fc_act_avg / max(1.0, tr_act_avg)) * 100.0
    out_saved_pct = (1.0 - fc_out_avg / max(1.0, tr_out_avg)) * 100.0

    print("\n==================== SUMMARY ====================")
    print(f"FlashCUA    avg TTFT: {fc_ttft_avg:7.1f} ms | avg Action Ready: {fc_act_avg:7.1f} ms | avg OutTok: {fc_out_avg:5.1f} | 5-turn PromptTok: {fc_ptok_sum}")
    print(f"Traditional avg TTFT: {tr_ttft_avg:7.1f} ms | avg Action Ready: {tr_act_avg:7.1f} ms | avg OutTok: {tr_out_avg:5.1f} | 5-turn PromptTok: {tr_ptok_sum}")
    print(f"Speedup: {speedup:.2f}x faster ({latency_saved_pct:.1f}% lower action latency, {out_saved_pct:.1f}% fewer output tokens)")


if __name__ == "__main__":
    main()
