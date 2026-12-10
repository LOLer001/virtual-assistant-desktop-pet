from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from desktop_pet import desktop_interaction as interaction


class DesktopInteractionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def controller(self, host="deepseekharness"):
        return interaction.DesktopInteraction(self.home / host, host)

    def test_default_is_calculator_and_desktop_preferences_are_shared(self):
        fish = self.controller()
        self.assertEqual(fish.settings()["launch_mode"], "calculator")
        with patch.object(interaction, "_launch_guard", return_value=nullcontext(True)):
            fish.configure(launch_mode="allowlist", allowed_apps=["paint", "paint", "notepad"])
        dragon = self.controller("codex")
        self.assertEqual(dragon.settings()["launch_mode"], "allowlist")
        self.assertEqual(dragon.settings()["allowed_apps"], ["paint", "notepad"])

    def test_stable_window_leads_to_intent_then_revalidated_launch(self):
        window = SimpleNamespace(app="notepad.exe", title="桌面笔记", text="验算 24 + 39", window_id=123, text_origin="ocr")
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window) as observe,
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True) as current,
              patch.object(interaction.desktop_ufo, "available_apps", return_value={"calculator": "计算器"}),
              patch.object(interaction.desktop_ufo, "launch_allowed_app", return_value=True) as launch,
              patch.object(interaction, "_launch_guard", side_effect=lambda _path: nullcontext(True)),
              patch.object(interaction.time, "monotonic") as clock):
            clock.return_value = 100
            self.assertIsNone(fish.observe())
            clock.return_value = 105
            nudge = fish.observe()
            self.assertEqual(nudge.app_id, "calculator")
            self.assertIn("24+39", nudge.text)
            launch.assert_not_called()
            current.return_value = False
            self.assertEqual(fish.finish(nudge), "")
            launch.assert_not_called()
            current.return_value = True
            window.text = "截屏分辨率 1920x1080"
            self.assertEqual(fish.finish(nudge), "")
            launch.assert_not_called()
            window.text = "验算 24 + 39"
            self.assertEqual(fish.finish(nudge), "我打开计算器啦。")
            observe.assert_called_with(fresh=True)
            self.assertEqual(self.controller("codex").finish(nudge), "")
            launch.assert_called_once()

    def test_sensitive_title_and_date_do_not_trigger_launch(self):
        window = SimpleNamespace(app="browser.exe", title="请输入密码", text="24 + 39", window_id=123, text_origin="uia")
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True),
              patch.object(interaction.desktop_ufo, "available_apps", return_value={"calculator": "计算器"})):
            nudge = fish.observe(force=True)
            self.assertIsNone(nudge.app_id)
            self.assertNotIn("24", nudge.text)
            self.assertIsNone(fish._pick_app("下一次 2026-12-09", "notepad.exe", fish.settings()))

    def test_calculator_does_not_follow_app_mentions_dimensions_or_document_examples(self):
        fish = self.controller()
        false_positives = (
            "查看计算器插件帮助", "原图是 1920x1080", "2560×1440", "任务 2/15",
            "上午 09:30-10:15", "720p 或 1080p", "文件名 tab3-4", "文件在 24+39 MB 内",
            "计算器\n原图尺寸 2560×1440", "输入这行用来测试 24+39=？的观测效果", "进度 2/15 =",
        )
        with patch.object(interaction.desktop_ufo, "available_apps", return_value={"calculator": "计算器"}):
            for text in false_positives:
                with self.subTest(text=text):
                    self.assertIsNone(fish._pick_app(text, "notepad.exe", fish.settings()))
            self.assertIsNone(fish._pick_app("验算 24 + 39", "msedge.exe", fish.settings()))
            self.assertEqual(fish._pick_app("备忘录\n24 + 39 = ?", "notepad.exe", fish.settings()),
                             ("calculator", "计算器", "24+39"))
            self.assertEqual(fish._pick_app(interaction._usable_text("马佥算 24 + 39 = ？"), "notepad.exe", fish.settings()),
                             ("calculator", "计算器", "24+39"))

    def test_allowlisted_app_requires_a_purpose_in_an_editor(self):
        fish = self.controller()
        apps = {"paint": "画图"}
        settings = {**fish.settings(), "launch_mode": "allowlist", "allowed_apps": ["paint"]}
        with patch.object(interaction.desktop_ufo, "available_apps", return_value=apps):
            self.assertIsNone(fish._pick_app("这里列出了画图软件", "notepad.exe", settings))
            self.assertIsNone(fish._pick_app("我想用画图标注尺寸", "msedge.exe", settings))
            self.assertEqual(fish._pick_app("我想用画图标注尺寸", "notepad.exe", settings),
                             ("paint", "画图", "我想用画图标注尺寸"))

    def test_reactions_answer_from_visible_evidence_and_skip_generic_changes(self):
        fish = self.controller()
        window = SimpleNamespace(app="code.exe", title="工作台", text="项目列表\n工具栏", window_id=123, text_origin="ocr")
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True),
              patch.object(interaction.time, "monotonic") as clock):
            clock.return_value = 25
            self.assertIsNone(fish.observe())
            clock.return_value = 30
            self.assertIsNone(fish.observe())
            manual = fish.observe(force=True)
            self.assertIn("工作台", manual.text)
            self.assertNotIn("项目列表", manual.text)
            self.assertFalse(manual.retryable)
            self.assertIsNone(manual.app_id)
            window.text = "窗口试验\nValueError: invalid test item"
            self.assertIsNone(fish.observe())
            clock.return_value = 35
            seen = fish.observe()
            self.assertIn("ValueError", seen.text)
            self.assertNotIn("invalid test item", seen.text)
            self.assertIn("报错", seen.text)
            self.assertIsNone(seen.app_id)
            self.assertEqual(seen.source_window, 123)

    def test_bilibili_tab_title_and_manual_title_survive_an_empty_client(self):
        title = "手绘动画里角色怎么落脚_哔哩哔哩_bilibili - Microsoft Edge"
        window = SimpleNamespace(app="msedge.exe", title=title, text="", window_id=123, text_origin="title")
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True)):
            self.assertIn("手绘动画里角色怎么落脚", fish.observe(force=True).text)
            window.title = "桌面识屏窗口"
            self.assertIn("桌面识屏窗口", fish.observe(force=True).text)

    def test_noisy_chat_prose_is_not_mistaken_for_terminal_output(self):
        prose = "已史新你电脑上的大鱼，00\n后台仍在线。项测试通过，改动已推送到\n私有伧底。0\n薏看提交"
        for app in ("codex.exe", "code.exe", "msedge.exe"):
            self.assertIsNone(interaction._reflection(prose, "工作台", app, manual=False, text_origin="ocr"))
        for app in ("codex.exe", "msedge.exe"):
            self.assertIsNone(interaction._reflection("Ran 8 tests in 0.03s\nOK", "工作台", app,
                                                      manual=False, text_origin="ocr"))
        result = interaction._reflection("Ra n 8 tests in 0 . 03S\nOK", "Terminal", "windowsterminal.exe",
                                         manual=False, text_origin="ocr")
        self.assertIn("8 个测试", result[1])
        self.assertIn("都通过", result[1])
        self.assertNotIn("失败", result[1])

    def test_manual_wechat_observation_reacts_to_an_ocr_topic_without_echoing_fragments(self):
        window = SimpleNamespace(app="weixin.exe", title="微信", window_id=123, text_origin="ocr",
                                 text="程序的授权在本地目录\n原来的缓存文件可以先备份，换盘后再验证")
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True)):
            result = fish.observe(force=True)
        self.assertIn("软件授权", result.text)
        self.assertNotIn("程序的授权在本地目录", result.text)
        self.assertFalse(result.retryable)
        self.assertIsNone(result.app_id)

    def test_manual_accessibility_reads_a_body_line_without_requiring_punctuation(self):
        result = interaction._reflection("文件\n工具栏\n拿到资料后我们一起看剩下的几页", "微信", "weixin.exe",
                                         manual=True, text_origin="uia")
        self.assertIn("一起看剩下的几页", result[1])

    def test_short_chat_bubbles_are_context_even_without_a_long_ocr_line(self):
        lines = (
            SimpleNamespace(text="边栏假内容", lane=""),
            SimpleNamespace(text="跳水了！！！", lane="outgoing"),
            SimpleNamespace(text="一字断魂刀", lane="outgoing"),
            SimpleNamespace(text="这下完了", lane="incoming"),
        )
        window = SimpleNamespace(app="weixin.exe", title="微信", window_id=123, text_origin="ocr",
                                 text="边栏假内容\n微信\n只读到了窗口标题", visual_lines=lines)
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True)):
            result = fish.observe(force=True)
        self.assertIn("突然往下掉", result.text)
        self.assertIn("不妙", result.text)
        self.assertNotIn("边栏", result.text)
        self.assertIsNone(result.app_id)

    def test_manual_local_read_uses_layout_and_bounds_result_to_current_window(self):
        target = Mock()
        lines = (SimpleNamespace(text="明天见", lane="outgoing"), SimpleNamespace(text="几点呀", lane="incoming"))
        window = SimpleNamespace(app="weixin.exe", title="微信", window_id=123, text_origin="ocr",
                                 text="边栏", visual_lines=lines, image=b"fixture pixels")
        fish = self.controller()
        fish.reader_path.write_text("{}", encoding="utf-8")
        fish.reader = Mock()
        fish.reader.react.return_value = "对方在等你确认明天几点碰面。"
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window) as capture,
              patch.object(interaction.desktop_screensense, "target_is_current", return_value=True) as current):
            result = fish.observe(force=True, target=target)
            capture.assert_called_once_with(target, include_image=True)
            title, rows, image, guard = fish.reader.react.call_args.args
            self.assertTrue(guard())
            self.assertEqual(title, "微信")
            self.assertEqual([row["文字"] for row in rows], ["明天见", "几点呀"])
            self.assertEqual(image, b"fixture pixels")
            self.assertIn("明天几点", result.text)
            current.side_effect = [True, False]
            stale = fish.observe(force=True, target=target)
            self.assertNotIn("明天几点", stale.text)


    def test_automatic_reaction_uses_exact_window_title_and_does_not_repeat(self):
        window = SimpleNamespace(app="msedge.exe", title="角色动作参考教程 - Microsoft Edge", text="",
                                 window_id=123, text_origin="title")
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True),
              patch.object(interaction.time, "monotonic") as clock):
            clock.return_value = 20
            self.assertIsNone(fish.observe())
            clock.return_value = 25
            self.assertIn("角色动作参考教程", fish.observe().text)
            clock.return_value = 500
            self.assertIsNone(fish.observe())


if __name__ == "__main__":
    unittest.main()
