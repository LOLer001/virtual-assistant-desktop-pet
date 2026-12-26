"""Identity resolution and public visibility use separate request contexts."""
from contextlib import closing
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from desktop_pet import comment_checks as checks, connectors
from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.settings import initial_settings


VIDEO = "BVDemoTest01"


class PublicVisibilityTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.home / "state.sqlite3")))
        self.api = connectors.BiliClient(self.home / "no-session")
        self.enterContext(patch.object(self.api, "_cookies", return_value={"example": "fixture"}))
        self.video = self.enterContext(patch.object(connectors, "_http", return_value={
            "code": 0, "data": {"aid": 42, "bvid": VIDEO, "title": "雨后", "unrelated": "ignored"}
        }))
        self.opener = self.enterContext(patch.object(checks, "build_opener"))
        self.open = self.opener.return_value.open

    def guest(self, payload):
        self.open.return_value = io.BytesIO(json.dumps(payload).encode())

    def assert_guest(self):
        self.video.assert_called_once_with(connectors._API, connectors._VIDEO, params={"bvid": VIDEO},
                                           headers={"Cookie": "example=fixture"})
        self.open.assert_called_once()
        request = self.open.call_args.args[0]
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "api.bilibili.com", "/x/v2/reply/detail"))
        self.assertEqual(parse_qs(url.query), {"type": ["1"], "oid": ["42"], "root": ["73"], "ps": ["1"]})
        self.assertFalse(request.has_header("Cookie"))
        self.assertFalse(request.has_header("Authorization"))
        self.assertNotIn("fixture", repr(request.header_items()))

    async def test_author_session_only_resolves_video_missing_is_not_visible(self):
        cfg = initial_settings("deepseekharness")
        cfg["bilibili"]["mention_uid"] = "30303"
        service = Service(self.home, cfg, self.store, ActivityDisplay(self.home, cfg["host"]), None, Mock(), self.api)
        self.store.reserve("comment", VIDEO)
        self.store.confirm_comment(VIDEO, 73, mention_requested=True)
        self.guest({"code": 12006})
        self.assertTrue(await service.checks.check_due())
        item = service.checks.recent()[0]
        self.assertEqual("missing", item["status"])
        self.assertIn("访客", item["label"])
        self.assertTrue(item["mention_requested"])
        self.assertFalse(item["mention_verified"])
        self.assert_guest()
        self.assertFalse(await service.checks.check_due())

    async def test_only_a_public_matching_mention_counts(self):
        self.guest({"code": 0, "data": {"root": {
            "oid": 42, "rpid": 73, "content": {"message": "看这里 @小雨 ", "at_name_to_mid": {"小雨": 30303}}
        }}})
        outcome = checks._check_public(VIDEO, 73, 30303, self.api.comment_video)
        self.assertEqual("visible", outcome.status)
        self.assertTrue(outcome.mention_verified)
        self.assert_guest()

    async def test_wrong_or_missing_metadata_never_queries_another_video(self):
        for entry in (None, {}, {"aid": 42, "bvid": "BVDemoTest02"}):
            self.assertEqual("unavailable", checks._check_public(VIDEO, 73, None, lambda _: entry).status)
        self.open.assert_not_called()
        self.video.assert_not_called()

    async def test_no_logged_in_retry_for_unavailable_guest_view(self):
        self.guest({"code": 0, "data": {"root": {"oid": 42, "rpid": 74}}})
        self.assertEqual("unavailable", checks._check_public(VIDEO, 73, None, self.api.comment_video).status)
        self.assert_guest()
