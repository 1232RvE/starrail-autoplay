"""Integration tests for Isolated Built-In Cloud Browser mode (zero local mouse/keyboard usage)."""

from __future__ import annotations

from pathlib import Path

from starrail_cua.browser_runtime import IsolatedBrowserHost, to_playwright_key
from starrail_cua.config import EngineConfig, TaskPreferences
from starrail_cua.prompts import PromptLibrary
from starrail_cua.win32_input import get_cursor_pos


def test_playwright_key_mapping():
    assert to_playwright_key("f4") == "F4"
    assert to_playwright_key("esc") == "Escape"
    assert to_playwright_key("space") == "Space"
    assert to_playwright_key("shift") == "Shift"
    assert to_playwright_key("w") == "w"


def test_cloud_browser_prompt_addendum_rendered(tmp_path: Path):
    lib = PromptLibrary(custom_path=tmp_path / "p.json")
    rendered = lib.render_system_prompt(
        task_id="daily_all",
        prefs=TaskPreferences(),
        runtime_mode="browser_cloud",
    )
    assert "云·星穹铁道" in rendered
    assert "自动进游状态机" in rendered
    assert "选择排队队列" in rendered
    assert "用户协议和隐私政策提示" in rendered


def test_isolated_browser_cdp_capture_and_non_intrusive_input(tmp_path: Path):
    """Launch real headless/isolated Chromium, click & type via CDP, verify local mouse untouched."""
    cfg = EngineConfig(
        runtime_mode="browser_cloud",
        capture_width=1280,
        capture_height=720,
        thumb_width=448,
        thumb_height=256,
    )
    host = IsolatedBrowserHost(cfg, profile_dir=tmp_path / "profile")
    html = (
        "data:text/html;charset=utf-8,"
        "<html><body style='margin:0;background:%230b1020;color:white;font-family:sans-serif'>"
        "<button id='btn' style='position:fixed;left:540px;top:310px;width:200px;height:100px;font-size:24px' "
        "onclick=\"document.title='CLICKED'\">START</button>"
        "<script>window.addEventListener('keydown', e => { if(e.key==='F4') document.title='KEY_F4'; });</script>"
        "</body></html>"
    )

    before_cursor = get_cursor_pos()
    ok, msg = host.start(url=html, background=True, muted=True, headless=True)
    assert ok, msg
    try:
        frame = host.capture()
        assert frame.full_w == 1280 and frame.full_h == 720
        assert len(frame.full_jpeg_b64) > 200
        assert len(frame.preview_rgb) == 448 * 256 * 3

        # Virtual CDP click right on the button at (640, 360)
        host.click(640, 360)
        title_after_click = host._call(lambda: host._page.title())
        assert title_after_click == "CLICKED"

        # Virtual CDP key tap F4
        host.tap_keys(["f4"])
        title_after_key = host._call(lambda: host._page.title())
        assert title_after_key == "KEY_F4"

        # Virtual CDP 3D camera drag & timed key hold must work without error
        host.turn_camera(160, 0)
        host.hold_keys(["w"], 120)

        # Verify our host never moved the physical OS cursor to the clicked viewport point (640, 360)
        after_cursor = get_cursor_pos()
        if before_cursor != (640, 360):
            assert after_cursor != (640, 360)
    finally:
        host.stop()
        assert not host.is_running
