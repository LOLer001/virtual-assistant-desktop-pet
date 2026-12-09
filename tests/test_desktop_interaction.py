from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
        window = SimpleNamespace(app="notepad.exe", title="桌面笔记", text="验算 24 + 39", window_id=123)
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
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
            self.assertIn("核算", nudge.text)
            launch.assert_not_called()
            current.return_value = False
            self.assertEqual(fish.finish(nudge), "")
            launch.assert_not_called()
            current.return_value = True
            self.assertEqual(fish.finish(nudge), "我打开计算器啦。")
            self.assertEqual(self.controller("codex").finish(nudge), "")
            launch.assert_called_once()

    def test_sensitive_title_and_date_do_not_trigger_launch(self):
        window = SimpleNamespace(app="browser.exe", title="请输入密码", text="24 + 39", window_id=123)
        fish = self.controller()
        with (patch.object(interaction.desktop_screensense, "observe_window", return_value=window),
              patch.object(interaction.desktop_screensense, "window_is_current", return_value=True),
              patch.object(interaction.desktop_ufo, "available_apps", return_value={"calculator": "计算器"})):
            nudge = fish.observe(force=True)
            self.assertIsNone(nudge.app_id)
            self.assertNotIn("24", nudge.text)
            self.assertIsNone(fish._pick_app("下一次 2026-12-09", "notepad.exe", fish.settings()))


if __name__ == "__main__":
    unittest.main()
