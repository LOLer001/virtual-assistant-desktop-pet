import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from desktop_pet import comment_checks as checks
from desktop_pet.continuity import CompanionJournal


_BVID = "BV1Demo00001"
_URL = "https://www.bilibili.com/video/" + _BVID
_META = {"code": 0, "data": {"bvid": _BVID, "aid": 812, "title": "雪地里的拉面铺"}}


def _root(**fields):
    return {"code": 0, "data": {"root": {
        "rpid": 63, "type": 1, "parent": 0, "oid": 812, "ctime": 122,
        "content": {"message": "这碗面很暖。 @好友 ", "at_name_to_mid": {"好友": 24}},
        **fields,
    }}}


class PublicCheckTests(unittest.TestCase):
    def inspect(self, payload, recipient=24):
        with (patch.object(checks, "_http", return_value=_META) as video,
              patch.object(checks, "build_opener") as build):
            response = build.return_value.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps(payload).encode()
            result = checks._check_public(_BVID, 63, recipient)
        video.assert_called_once_with(checks._API, checks._VIDEO, params={"bvid": _BVID})
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, "https://api.bilibili.com/x/v2/reply/detail?type=1&oid=812&root=63&ps=1")
        self.assertIsNone(request.get_header("Cookie"))
        self.assertIsNone(build.call_args.args[0].redirect_request(None, None, 302, None, None, "https://test.invalid"))
        return result

    def test_visible_tag_must_also_resolve_to_intended_uid(self):
        result = self.inspect(_root())
        self.assertEqual(result, checks._Result("visible", "雪地里的拉面铺", 122, True))
        for content in (
            {"message": "@好友 ", "at_name_to_mid": {"好友": "25"}},
            {"message": "@好友 "},
            {"message": "@好友甲 ", "at_name_to_mid": {"好友": 24}},
            {"message": "一碗拉面", "at_name_to_mid": {"好友": 24}},
        ):
            with self.subTest(content=content):
                result = self.inspect(_root(content=content))
                self.assertEqual(result.status, "visible")
                self.assertFalse(result.mention_verified)
        encoded = {"message": "真暖啊 @好友 ", "at_name_to_mid": json.dumps({"好友": "24"})}
        self.assertTrue(self.inspect(_root(content=encoded)).mention_verified)

    def test_guest_detail_requires_the_exact_video_and_root(self):
        self.assertEqual(self.inspect({"code": 12006}).status, "missing")
        for payload in (_root(rpid=65), _root(oid=813), _root(parent=8), {"code": 0, "data": {}}):
            with self.subTest(payload=payload):
                result = self.inspect(payload)
                self.assertEqual(result.status, "unavailable")
                self.assertFalse(result.mention_verified)


class CommentCheckTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "state.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("CREATE TABLE comment_receipt (target TEXT PRIMARY KEY, rpid INTEGER, mention_requested INTEGER)")
            self.db.execute("INSERT INTO comment_receipt VALUES (?, ?, ?)", (_BVID, 63, 1))
        self.tracker = checks.CommentChecks(self.db, "24")

    async def test_incomplete_tag_rechecked_once_due_after_restart(self):
        journal = CompanionJournal(self.path.parent)
        journal.record("bilibili", "comment", "在《雪地里的拉面铺》留言：这碗面很暖。", url=_URL)
        report = self.tracker.recent()[0]
        self.assertEqual((report["title"], report["status"], report["body"]),
                         ("雪地里的拉面铺", "pending", "这碗面很暖。"))
        self.assertTrue(report["created_at"])
        with (patch.object(checks, "_check_public", side_effect=[
            checks._Result("visible", "雪地里的拉面铺", 122),
            checks._Result("visible", "雪地里的拉面铺", 122, True),
        ]) as check, patch("desktop_pet.comment_checks.time.time", return_value=130) as now):
            self.assertTrue(await self.tracker.check_due())
            self.assertIn("提及未核实", self.tracker.recent()[0]["label"])
            self.assertFalse(await self.tracker.check_due())
            self.db.close()
            self.db = sqlite3.connect(self.path)
            self.addCleanup(self.db.close)
            tracker = checks.CommentChecks(self.db, 24)
            now.return_value = 250
            self.assertTrue(await tracker.check_due())
            item = tracker.recent()[0]
            self.assertEqual(item["created_at"], 122)
            self.assertTrue(item["mention_verified"])
            self.assertNotIn("好友", str(item))
            self.assertEqual(item["checked_at"], 250)
            now.return_value = 99999
            self.assertFalse(await tracker.check_due())
        self.assertEqual(check.call_count, 2)

    async def test_transient_error_missing_receipt_and_bounded_retries_without_journal(self):
        self.assertEqual(self.tracker.recent()[0]["created_at"], 0)
        with (patch.object(checks, "_check_public", side_effect=[
            TimeoutError(), checks._Result("missing"), checks._Result("missing"), checks._Result("missing"),
        ]) as check, patch("desktop_pet.comment_checks.time.time", return_value=1000) as now):
            self.assertTrue(await self.tracker.check_due())
            self.assertEqual(self.tracker.recent()[0]["status"], "unavailable")
            for delay in (120, 900, 3600):
                self.assertFalse(await self.tracker.check_due())
                now.return_value += delay
                self.assertTrue(await self.tracker.check_due())
                self.assertEqual(self.tracker.recent()[0]["status"], "missing")
            now.return_value += 10_000
            self.assertFalse(await self.tracker.check_due())
        self.assertEqual(check.call_count, 4)
        self.assertEqual(self.db.execute("SELECT * FROM comment_receipt").fetchall(), [(_BVID, 63, 1)])

    async def test_new_receipt_without_event_is_prioritized_over_old_history(self):
        with self.db:
            self.db.executemany("INSERT INTO comment_receipt VALUES (?, ?, ?)", [
                (f"BV{n:010d}", 100 + n, 0) for n in range(16)
            ])
        with patch.object(checks, "_check_public", return_value=checks._Result("visible")) as check:
            self.assertTrue(await self.tracker.check_due())
            check.assert_called_once_with("BV0000000015", 115, None)
            for _ in range(11):
                self.assertTrue(await self.tracker.check_due())
            self.assertFalse(await self.tracker.check_due())
            with self.db:
                self.db.execute("INSERT INTO comment_receipt VALUES (?, ?, ?)", ("BV0000000016", 116, 0))
            self.assertTrue(await self.tracker.check_due())
            self.assertEqual(self.tracker.recent(1)[0]["url"], "https://www.bilibili.com/video/BV0000000016")
            self.assertEqual(check.call_count, 13)
