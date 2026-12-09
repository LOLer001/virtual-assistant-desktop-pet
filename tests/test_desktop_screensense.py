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
        self.target = screensense._Target(12, 320, "demo.exe", "Fixture")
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

    def test_normalizes_winrt_chinese_word_separators(self):
        self.assertEqual(screensense._clean_text("白 龙 娘 ， 测 试\r\nHello  world", 30),
                         "白龙娘，测试\nHello world")


if __name__ == "__main__":
    unittest.main()
