"""Regression checks for foreground-only ScreenSense observation and caching."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from desktop_pet import desktop_screensense as screensense


def _frame(marker: str) -> Image.Image:
    frame = Image.new("RGB", (320, 192), "white")
    draw = ImageDraw.Draw(frame)
    draw.text((90, 90), marker, fill="black")
    return frame


class ScreenSenseTests(unittest.TestCase):
    def setUp(self):
        self.target = screensense.WindowTarget(12, 320, "demo.exe", "Fixture")
        self.platform = patch.object(screensense, "sys", SimpleNamespace(platform="win32"))
        self.cache = patch.object(screensense, "_cache", None)
        self.platform.start()
        self.cache.start()
        self.addCleanup(self.cache.stop)
        self.addCleanup(self.platform.stop)

    def test_fine_probe_rechecks_ocr_for_small_text_changes(self):
        marker_a = _frame("payload A")
        marker_b = _frame("payload B")
        hash_a = screensense._mean_hash(marker_a)
        hash_b = screensense._mean_hash(marker_b)
        self.assertLessEqual(screensense.fingerprint_distance(hash_a, hash_b), 6)
        recognize = Mock(side_effect=["payload A", "payload B"])
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", side_effect=[marker_a, marker_a, marker_b]),
              patch.object(screensense, "_recognize", recognize)):
            first = screensense.observe_window()
            self.assertEqual(first.text, "payload A")
            self.assertIs(screensense.observe_window(), first)
            self.assertEqual(screensense.observe_window().text, "payload B")
        self.assertEqual(recognize.call_count, 2)

    def test_launch_revalidation_reads_fresh_text_even_if_image_probe_matches(self):
        frame = _frame("Fixture")
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", return_value=frame),
              patch.object(screensense, "_recognize", side_effect=["first", "updated"]) as recognize):
            self.assertEqual(screensense.observe_window().text, "first")
            self.assertEqual(screensense.observe_window(fresh=True).text, "updated")
        self.assertEqual(recognize.call_count, 2)

    def test_focus_change_during_capture_skips_ocr(self):
        with (patch.object(screensense, "_active_target", side_effect=[self.target, None]),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_recognize") as recognize):
            self.assertIsNone(screensense.observe_window())
        recognize.assert_not_called()

    def test_focus_change_during_ocr_discards_result_and_cache(self):
        with (patch.object(screensense, "_active_target", side_effect=[self.target, self.target, None]),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_recognize", return_value="fixture text")):
            self.assertIsNone(screensense.observe_window())
        self.assertIsNone(screensense._cache)

    def test_focus_loss_clears_cached_window_text(self):
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_recognize", return_value="fixture text")):
            observation = screensense.observe_window()
            self.assertEqual(observation.text, "fixture text")
            self.assertNotIn("fixture text", repr(observation))
        with patch.object(screensense, "_active_target", return_value=None):
            self.assertIsNone(screensense.observe_window())
        self.assertIsNone(screensense._cache)

    def test_manual_target_can_be_read_only_while_app_or_pet_is_focused(self):
        gui = Mock()
        with (patch.object(screensense, "win32gui", gui, create=True),
              patch.object(screensense, "_on_user_desktop", return_value=True),
              patch.object(screensense, "_window_target", return_value=self.target) as resolve,
              patch.object(screensense, "_is_own_window", side_effect=lambda window: window == 25)):
            gui.GetForegroundWindow.return_value = 25
            self.assertTrue(screensense.target_is_current(self.target))
            resolve.assert_called_once_with(self.target.window)
            gui.GetForegroundWindow.return_value = 31
            self.assertFalse(screensense.target_is_current(self.target))
            self.assertEqual(resolve.call_count, 1)
            gui.GetForegroundWindow.return_value = self.target.window
            resolve.return_value = screensense.WindowTarget(12, 321, "demo.exe", "Different instance")
            self.assertFalse(screensense.target_is_current(self.target))

    def test_inaccessible_image_uses_visible_text_from_same_pinned_client(self):
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_capture_client", return_value=None) as capture,
              patch.object(screensense, "_read_window_text", return_value="This is a visible paragraph") as read):
            observed = screensense.observe_window(self.target)
        read.assert_called_once_with(self.target, pinned=True)
        capture.assert_not_called()
        self.assertEqual((observed.window_id, observed.text, observed.text_origin), (12, "This is a visible paragraph", "uia"))

    def test_short_control_labels_do_not_preempt_ocr(self):
        body = "这是窗口里显示的完整测试正文"
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_read_window_text", return_value="发送\n设置"),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_recognize", return_value=body),
              patch.object(screensense, "_capture_visible_client") as visible):
            result = screensense.observe_window(self.target)
        self.assertEqual((result.text, result.text_origin), (body, "ocr"))
        visible.assert_not_called()

    def test_visible_screen_fallback_is_manual_only_and_never_reuses_a_screenshot(self):
        body = "客户端屏幕里确实能读到测试正文"
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_read_window_text", return_value="菜单"),
              patch.object(screensense, "_capture_client", return_value=None),
              patch.object(screensense, "_capture_visible_client", return_value=_frame("Fixture")) as visible,
              patch.object(screensense, "_recognize", return_value=body)):
            self.assertEqual(screensense.observe_window().text, "菜单")
            visible.assert_not_called()
            self.assertEqual(screensense.observe_window(self.target).text, body)
            visible.assert_called_once()
        self.assertIsNone(screensense._cache)

    def test_visible_client_capture_discards_result_when_occlusion_changes(self):
        with (patch.object(screensense, "_physical_coordinates"),
              patch.object(screensense, "window_is_current", return_value=True),
              patch.object(screensense, "_visible_client_box", side_effect=[(0, 0, 100, 60), (0, 0, 70, 60)]),
              patch.object(screensense, "_render_gdi", return_value=_frame("Fixture")) as render):
            self.assertIsNone(screensense._capture_visible_client(self.target, lambda: True))
        self.assertEqual(render.call_args.args[:3], (0, 100, 60))

    def test_visible_client_trim_never_includes_the_covering_rectangle(self):
        box = screensense._trim_overlap((0, 0, 200, 120), (140, 80, 240, 170))
        self.assertEqual(box, (0, 0, 140, 120))
        self.assertIsNone(screensense._trim_overlap((0, 0, 60, 60), (10, 10, 70, 70)))

    def test_focus_change_during_accessibility_read_discards_text(self):
        with (patch.object(screensense, "target_is_current", side_effect=[True, False]),
              patch.object(screensense, "_capture_client", return_value=None),
              patch.object(screensense, "_read_window_text", return_value="other text")):
            self.assertIsNone(screensense.observe_window(self.target))

    def test_pinned_window_with_no_readable_contents_keeps_its_verified_title(self):
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_capture_client", return_value=None),
              patch.object(screensense, "_capture_visible_client", return_value=None),
              patch.object(screensense, "_read_window_text", return_value="")):
            observed = screensense.observe_window(self.target)
        self.assertEqual((observed.title, observed.text), ("Fixture", ""))

    def test_normalizes_winrt_chinese_word_separators(self):
        self.assertEqual(screensense._clean_text("白 龙 娘 ， 测 试\r\nHello  world", 30),
                         "白龙娘，测试\nHello world")


if __name__ == "__main__":
    unittest.main()
