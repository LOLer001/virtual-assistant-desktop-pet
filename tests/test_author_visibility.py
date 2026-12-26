"""The author can see a private copy without the public being able to see it."""
from contextlib import closing
import io
import json
from pathlib import Path
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch
import asyncio

from desktop_pet import comment_checks as checks, connectors
from desktop_pet.core import Store
from desktop_pet.panel import PanelData
from desktop_pet.settings import initial_settings

BVID = "BVTestCase01"
URL = "https://www.bilibili.com/video/" + BVID


def response(*, missing=False, author=10101, rid=27, parent=0, oid=42, mention=True):
    content = {"message": "一起看 @星云 ", "at_name_to_mid": {"星云": 20202 if mention else 30303}}
    root = {"rpid": rid, "oid": oid, "mid": author, "parent": parent, "content": content}
    data = {"code": 12006} if missing else {"code": 0, "data": {"root": root}}
    return io.BytesIO(json.dumps(data).encode())


class AuthorVisibility(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.home / "state.sqlite3")))
        self.store.reserve("comment", BVID)
        self.store.confirm_comment(BVID, 27, mention_requested=True)
        self.session = self.enterContext(patch.object(connectors.BiliClient, "_cookies",
                                                  return_value=dict(DedeUserID="10101", SESSDATA="test")))
        self.meta = self.enterContext(patch.object(connectors, "_http", return_value={"code": 0,
                                            "data": {"title": "星空", "aid": 42, "bvid": BVID}}))
        self.api = connectors.BiliClient(self.home / "fixture.session")
        self.open = self.enterContext(patch.object(checks, "build_opener")).return_value.open
        self.checks = checks.CommentChecks(self.store.db, 20202, video_lookup=self.api.comment_video,
                                            author_lookup=self.api.comment_author_view)

    def test_author_view_is_not_public_and_later_visibility_supersedes_it(self):
        self.open.side_effect = [response(missing=True), response(), response()]
        self.assertTrue(asyncio.run(self.checks.recheck(BVID)))
        report = self.checks.recent()[0]
        self.assertTrue(report["author_visible"] and report["author_mention_verified"])
        self.assertIn("作者端可见", report["label"])
        self.assertEqual("missing", report["status"])
        self.assertFalse(report["mention_verified"])
        self.assertNotIn("星云", str(report))
        self.assertNotIn("10101", str(report))
        self.assertTrue(asyncio.run(self.checks.recheck(BVID)))
        report = self.checks.recent()[0]
        self.assertFalse(report["author_visible"])
        self.assertTrue(report["mention_verified"])
        self.assertEqual("visible", report["status"])
        self.assertEqual([False, True, False], [c.args[0].has_header("Cookie") for c in self.open.call_args_list])

    def test_no_author_claim_from_wrong_video_comment_account_or_parent(self):
        for bad in (dict(author=9), dict(oid=98), dict(rid=100), dict(parent=22), dict(missing=True)):
            self.open.side_effect = [response(missing=True), response(**bad)]
            asyncio.run(self.checks.recheck(BVID))
            report = self.checks.recent()[0]
            self.assertFalse(report["author_visible"] or report["mention_verified"])
            self.assertEqual("missing", report["status"])

    def test_first_guest_miss_is_not_an_immediate_second_lookup(self):
        self.open.side_effect = [response(missing=True), response(missing=True), response(mention=False)]
        with patch("desktop_pet.comment_checks.time.time", return_value=500) as clock:
            asyncio.run(self.checks.check_due())
            self.assertEqual(1, self.open.call_count)
            clock.return_value = 620
            asyncio.run(self.checks.check_due())
            report = self.checks.recent()[0]
            self.assertTrue(report["author_visible"])
            self.assertFalse(report["author_mention_verified"])
            self.assertEqual(3, self.open.call_count)
            self.assertFalse(asyncio.run(self.checks.check_due()))

    def test_guest_error_never_infers_a_moderation_decision(self):
        self.open.side_effect = OSError("connection unavailable")
        asyncio.run(self.checks.recheck(BVID))
        report = self.checks.recent()[0]
        self.assertEqual("unavailable", report["status"])
        self.assertFalse(report["author_visible"])
        self.open.assert_called_once()

    def test_failure_on_author_lookup_does_not_hide_guest_result(self):
        self.open.side_effect = [response(missing=True), OSError("connection unavailable")]
        asyncio.run(self.checks.recheck(BVID))
        report = self.checks.recent()[0]
        self.assertEqual("missing", report["status"])
        self.assertFalse(report["author_visible"])

    def test_panel_recheck_is_scoped_and_does_not_reset_automatic_retries(self):
        cfg = initial_settings("deepseekharness")
        cfg["bilibili"]["mention_uid"] = "20202"
        panel = PanelData(self.home, cfg, self.store)
        with self.assertRaises(ValueError):
            panel.change({"action": "recheck", "value": "https://invalid.example/"})
        self.meta.assert_not_called()
        self.open.side_effect = [response(missing=True), response()]
        with self.store.db:
            self.store.db.execute("INSERT INTO comment_check VALUES (?,?,?,?,?,?,?,?)",
                                  (27, "missing", "星空", None, 0, time.time() - 300, 4, None))
        action = {"action": "recheck", "value": URL}
        self.assertIn("作者端可见", panel.change(action))
        self.assertIn("刚核验", panel.change(action))
        self.assertEqual((4, None), tuple(self.store.db.execute("SELECT attempts, retry_at FROM comment_check").fetchone()))
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM comment_receipt").fetchone()[0], 1)
        self.assertEqual(2, self.open.call_count)
        self.assertEqual(self.meta.call_count, 1)
