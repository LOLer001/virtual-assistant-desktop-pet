from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_pet.continuity import CompanionJournal
from desktop_pet.core import Store


class CompanionJournalTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def test_shared_events_and_settings_survive_reopening(self):
        writer = CompanionJournal(self.home)
        self.assertIsNotNone(writer.record("desktop", "mood", "刚吃了口白饭。", mood="happy"))
        link = "https://www.bilibili.com/video/BV1Demo00002/"
        event = writer.record("bilibili", "thought", "这段画面挺俏皮。", url=link, bubble=True,
                              event_key="BV1Demo00002")
        self.assertIsNone(writer.record("bilibili", "thought", "再写一遍。", bubble=True,
                                        event_key="BV1Demo00002"))
        store = Store(self.home / "state.sqlite3")
        try:
            store.set("tone", "温柔一点")
        finally:
            store.close()
        reader = CompanionJournal(self.home)
        self.assertEqual(reader.identity()["tone"], "温柔一点")
        self.assertEqual([row["channel"] for row in reader.recent()], ["desktop", "bilibili"])
        self.assertEqual(reader.next_bubble()["url"], link)
        reader.mark_bubble(event)
        self.assertIsNone(CompanionJournal(self.home).next_bubble())
        self.assertEqual(reader.recent(channel="desktop")[0]["mood"], "happy")

    def test_stale_bubbles_stay_in_memory_but_are_not_displayed(self):
        journal = CompanionJournal(self.home)
        with patch("desktop_pet.continuity.time.time", return_value=10):
            journal.record("qq", "proactive", "旧消息", bubble=True)
        with patch("desktop_pet.continuity.time.time", return_value=500):
            self.assertIsNone(journal.next_bubble())
            self.assertEqual(len(journal.recent()), 1)
            self.assertEqual(journal.recent(max_age_seconds=180), [])

    def test_publishable_urls_and_private_values_are_filtered_at_storage(self):
        journal = CompanionJournal(self.home)
        journal.record("desktop", "mood", "测试值 18001234567，密码是 fixture-secret，知道啦。",
                       url="https://example.com/settings")
        event = journal.recent()[0]
        self.assertEqual(event["url"], "")
        self.assertNotIn("18001234567", event["text"])
        self.assertNotIn("fixture-secret", event["text"])


if __name__ == "__main__":
    unittest.main()
