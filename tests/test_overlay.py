import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_pet.overlay import read_status


class OverlayStatusTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def write_status(self, **fields):
        (self.home / "status.json").write_text(json.dumps(fields), encoding="utf-8")

    def test_blank_and_incomplete_status_initially_shows_waiting(self):
        self.assertEqual(read_status(self.home).activity, "offline")
        (self.home / "status.json").write_text("{", encoding="utf-8")
        self.assertEqual(read_status(self.home).activity, "offline")

    def test_watching_state_exposes_title_and_work_link(self):
        self.write_status(
            host="deepseekharness", activity="watching", detail="正在看一部原创短片",
            url="https://www.bilibili.com/video/BV1234567890",
            updated_at="2026-12-09T10:30:00+08:00",
        )
        status = read_status(self.home)
        self.assertEqual(status.pet, "dafeiyu")
        self.assertEqual(status.name, "大肥鱼")
        self.assertEqual(status.caption, "正在看视频")
        self.assertEqual(status.detail, "正在看一部原创短片")
        self.assertEqual(status.url, "https://www.bilibili.com/video/BV1234567890")
        self.assertTrue(status.updated)

    def test_previous_activity_is_removed_when_service_stops(self):
        self.write_status(
            host="codex", pet="bailong", name="小白", service_pid=1234,
            activity="watching", detail="旧视频", url="https://www.bilibili.com/",
        )
        with patch("desktop_pet.overlay._process_alive", return_value=False):
            status = read_status(self.home)
        self.assertEqual(status.activity, "stopped")
        self.assertEqual(status.name, "小白")
        self.assertNotIn("旧视频", status.detail)
        self.assertEqual(status.url, "")

    def test_unknown_state_keeps_real_caption_and_rejects_non_web_link(self):
        self.write_status(activity="整理工作", detail="一个状态", url="file:///private")
        status = read_status(self.home)
        self.assertEqual(status.caption, "整理工作")
        self.assertEqual(status.url, "")


if __name__ == "__main__":
    unittest.main()
