"""The autonomous shortlist should not fill up with prior discoveries."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from desktop_pet import connectors
from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.settings import initial_settings


def video(index):
    return f"BVDemoTest{index:02d}"


class UnseenTests(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.api = connectors.BiliClient(directory / "no-session")
        self.pages = {}
        self.calls, self.details = [], []
        self.enterContext(patch.object(connectors, "_http", side_effect=self.respond))
        self.enterContext(patch.object(connectors, "_signed", side_effect=lambda _nav, params: params))

    def respond(self, origin, path, **kw):
        if path == connectors._NAV:
            return {"code": 0, "data": {}}
        params = kw["params"]
        if path == connectors._SEARCH:
            self.calls.append((params["keyword"], params["page"]))
            ids = self.pages.get(params["page"], [])
            return {"code": 0, "data": {"result": [{"bvid": key} for key in ids]}}
        if path == connectors._POPULAR:
            return {"code": 0, "data": {"list": [{"bvid": key} for key in self.pages[1]]}}
        self.assertEqual(path, connectors._VIDEO)
        key = params["bvid"]
        self.details.append(key)
        if key == video(99):
            raise connectors.BilibiliError("access rejected", 412)
        title = "科技股涨停" if key == video(97) else "机器人技术与芯片原理"
        return {"code": 0, "data": {"bvid": key, "title": title, "desc": "测试作品"}}

    def test_skip_seen_before_ranking_and_keep_explicit_search_unchanged(self):
        ids = [video(i) for i in range(10)]
        self.pages[1] = ids
        result = self.api.discover_unseen(("科技",), frozenset(ids[:4]))
        self.assertEqual(ids[4:8], [item["id"] for item in result])
        self.assertEqual(ids[4:8], self.details)
        self.assertEqual([1], [v[1] for v in self.calls])
        self.assertEqual(ids[:4], [v["id"] for v in self.api.discover(("科技",))])

    def test_second_page_shares_keyword_budget_and_category(self):
        consumed = [video(i) for i in range(20)]
        self.pages[1] = consumed
        self.pages[2] = [video(1), video(97), video(31), video(31)]
        result = self.api.discover_unseen(("科技",), frozenset(consumed))
        self.assertEqual([video(31)], [item["id"] for item in result])
        self.assertEqual([video(97), video(31)], self.details)
        self.assertEqual([1, 2], [k[1] for k in self.calls])
        self.assertEqual(self.calls[0][0], self.calls[1][0])

    def test_has_more_than_twelve_raw_candidates_but_no_repeat_calls(self):
        ids = [video(i) for i in range(20)]
        self.pages[1] = ids
        self.assertEqual(4, len(self.api.discover_unseen(("科技",), frozenset(ids[:16]))))
        self.assertEqual(ids[-4:], self.details)
        self.assertEqual(len(self.calls), 1)

    def test_no_further_paging_on_rejection_or_entirely_seen_catalog(self):
        self.pages = {1: [video(2)], 2: [video(2)]}
        self.assertEqual(self.api.discover_unseen(("科技",), frozenset({video(2)})), [])
        self.assertEqual(2, len(self.calls))
        self.assertFalse(self.details)
        self.calls.clear()
        self.pages[1] = [video(2), video(99), video(4)]
        with self.assertRaises(connectors.BilibiliError):
            self.api.discover_unseen(("科技",), frozenset({video(2)}))
        self.assertEqual(1, len(self.calls))
        self.assertEqual([video(99)], self.details)

    def test_real_detail_cap_across_both_pages(self):
        self.pages[1] = [video(0), video(97)]
        self.pages[2] = [video(i) for i in range(1, 19)]
        with patch.object(connectors, "_topic_matches", return_value=False):
            self.assertFalse(self.api.discover_unseen(("科技",), frozenset({video(0)})))
        self.assertEqual(12, len(self.details))
        self.assertEqual(12, len(set(self.details)))

    def test_popular_only_checks_previously_unseen_items(self):
        ids = [video(i) for i in range(15)]
        self.pages[1] = ids
        result = self.api.discover_unseen((), frozenset(ids[:12]))
        self.assertEqual(ids[12:], [v["id"] for v in result])
        self.assertEqual(ids[12:], self.details)


class DiscoveryServiceTests(IsolatedAsyncioTestCase):
    async def test_snapshot_includes_uncertain_writes_and_preserves_final_dedupe(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            with closing(Store(home / "state.sqlite3")) as db:
                db.reserve("discover", video(0))
                db.reserve("comment", video(1))
                db.reserve("share", video(1))
                db.reserve("share", video(2))
                self.assertEqual(frozenset({video(0), video(1)}), db.discovery_exclusions())
                db.set("topics", ["科技"])
                provider = Mock()
                # Even if a third-party connector returns a repeat, the live check still applies.
                provider.discover_unseen.return_value = [{
                    "kind": "video", "id": video(0), "title": "芯片原理", "summary": "测试",
                    "url": "https://www.bilibili.com/video/" + video(0),
                }]
                cfg = initial_settings("deepseekharness")
                service = Service(home, cfg, db, ActivityDisplay(home, cfg["host"]), None, Mock(), provider)
                service._enrich_work = AsyncMock()
                await service.browse()
                provider.discover_unseen.assert_called_once_with(("科技",), frozenset({video(0), video(1)}))
                service._enrich_work.assert_not_awaited()
                self.assertFalse(db.has_attempt("comment", video(0)))
