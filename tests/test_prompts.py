"""Unit tests for Honkai: Star Rail prompt library and variable rendering."""

from pathlib import Path

from starrail_cua.config import TaskPreferences
from starrail_cua.prompts import DEFAULT_TASKS, PromptLibrary, TaskPreset


def test_all_builtin_categories_present(tmp_path: Path):
    lib = PromptLibrary(custom_path=tmp_path / "prompts.json")
    cats = {t.category for t in lib.list_tasks()}
    assert {"日常", "周常", "剧情", "活动", "自由"}.issubset(cats)
    assert len(lib.list_tasks()) == len(DEFAULT_TASKS)


def test_render_system_prompt_variables_and_guardrails(tmp_path: Path):
    lib = PromptLibrary(custom_path=tmp_path / "prompts.json")
    prefs = TaskPreferences(
        stamina_target="侵蚀隧洞·睿治之径",
        allow_use_fuel=False,
        allow_use_reserve_stamina=False,
        custom_global_notes="主力为黄泉队，优先秘技清小怪",
    )
    rendered = lib.render_system_prompt(
        task_id="daily_all",
        prefs=prefs,
        capture_w=1280,
        capture_h=720,
        coord_mode="pixels_720p",
        ad_hoc_instruction="顺便看一下邮箱",
    )
    assert "1280×720" in rendered
    assert "侵蚀隧洞·睿治之径" in rendered
    assert "严禁使用燃料" in rendered
    assert "主力为黄泉队" in rendered
    assert "顺便看一下邮箱" in rendered
    assert "F3" in rendered and "严禁抽卡" in rendered


def test_hsr_48_currency_war_abyss_and_quests_rendered(tmp_path: Path):
    lib = PromptLibrary(custom_path=tmp_path / "p48.json")
    prefs = TaskPreferences()

    cw = lib.render_system_prompt("weekly_currency_war", prefs)
    assert "货币战争" in cw and "阿格莱雅" in cw and "反重力皮靴" in cw and "攻略码" in cw

    abyss = lib.render_system_prompt("weekly_endgame_check", prefs)
    assert "异相仲裁" in abyss and "骑士" in abyss and "王棋" in abyss and "干涉密钥" in abyss
    assert "混沌回忆" in abyss and "虚构叙事" in abyss and "末日幻影" in abyss

    quest = lib.render_system_prompt("story_main_quest", prefs, runtime_mode="browser_cloud")
    assert "4.8" in quest and "终末视界" in quest and "跳过" in quest and "来自胶卷的旅客" in quest
    assert "自动进游状态机" in quest and "用户协议和隐私政策提示" in quest and "点击进入" in quest
    assert "普通队列" in quest and "下一步 (1/3)" in quest

    enter = lib.render_system_prompt("auto_enter_game", prefs, runtime_mode="browser_cloud")
    assert "进入游戏" in enter and "我知道了 (3/3)" in enter


def test_custom_prompt_persistence_and_reset(tmp_path: Path):
    store = tmp_path / "user_prompts.json"
    lib = PromptLibrary(custom_path=store)
    custom = TaskPreset(
        id="custom_test_1",
        category="自定义",
        name="模拟宇宙刷位面饰品",
        short_desc="自定义测试",
        recommended_idle_ms=1500,
        prompt="刷饰品 {custom_notes}",
        is_custom=True,
    )
    lib.upsert_task(custom)

    reloaded = PromptLibrary(custom_path=store)
    assert reloaded.get_task("custom_test_1") is not None
    assert reloaded.get_task("custom_test_1").name == "模拟宇宙刷位面饰品"
    assert reloaded.delete_custom_task("custom_test_1") is True
    assert reloaded.get_task("custom_test_1") is None
