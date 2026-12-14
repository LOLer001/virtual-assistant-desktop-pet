from __future__ import annotations

from datetime import datetime, timezone
from http.client import IncompleteRead
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from openpyxl import load_workbook

from desktop_pet.core import ActivityDisplay, CHARACTERS, Service, Store
from desktop_pet.connectors import BiliCommentReply
from desktop_pet.provider import Model, ProviderError
from desktop_pet.workflows import DEFAULT_FEEDS, collect_headlines, daily_time, mentioned_time, parse_headlines


_WORK = {
    "id": "BV1or4y1L7aP",
    "title": "音频合成软件入门",
    "url": "https://www.bilibili.com/video/BV1or4y1L7aP",
    "summary": "用音高与声库让软件生成一段歌声。",
    "kind": "video",
}


class _Model:
    def __init__(self):
        self.responses = []
        self.calls = []

    async def json(self, instruction, messages):
        self.calls.append((instruction, messages))
        return self.responses.pop(0)


class _QQ:
    connected = True

    def __init__(self):
        self.sent = []
        self.files = []
        self.stickers = []
        self.drop_receipt = False

    async def send(self, text):
        self.sent.append(text)
        if self.drop_receipt:
            raise TimeoutError

    async def send_file(self, path):
        self.files.append(path)

    async def send_sticker(self, data, *, text=""):
        self.stickers.append((data, text))
        if self.drop_receipt:
            raise TimeoutError


class _Bili:
    def __init__(self):
        self.queries = []
        self.meme_queries = []
        self.comments = []
        self.items = [_WORK]
        self.caption = ""
        self.comment_id = None
        self.notices = []
        self.replies = []
        self.fail_comment_reply = False

    def discover(self, topics):
        self.queries.append(topics)
        return self.items

    def meme_sources(self, topic):
        self.meme_queries.append(topic)
        return self.items

    def describe(self, url, *, research_topic=""):
        item = next((entry for entry in self.items if entry["url"] == url), None)
        return {**item, "subtitle_excerpt": self.caption} if item and self.caption else item

    def comment(self, item, text, *, mention):
        self.comments.append((item, text, mention))
        return self.comment_id

    def paired_replies(self, owned, *, since):
        return [notice for notice in self.notices if notice.target in owned and notice.received_at >= since]

    def reply_comment(self, notice, text):
        self.replies.append((notice.incoming, text))
        if self.fail_comment_reply:
            raise TimeoutError
        return 60 + len(self.replies)


class CoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.store = Store(self.home / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.model, self.qq, self.bili = _Model(), _QQ(), _Bili()
        self.settings = {"host": "codex", "sharing": {"quiet_after_chat": 0}, "news": {"timezone": "UTC"},
                         "bilibili": {"allow_comments": True, "allow_mentions": True, "mention_uid": "1"}}
        self.display = ActivityDisplay(self.home, "codex")
        self.service = Service(self.home, self.settings, self.store, self.display, self.model, self.qq, self.bili)

    async def test_qq_change_commits_additively_and_replies_afterward(self):
        self.store.set("topics", ["二次元"])
        self.model.responses = [
            {"reply": "记住了。", "changes": [{"kind": "topic_add", "value": "科技", "evidence": "以后也多分享点科技相关的"}]},
            {"reply": "正好闲着呢", "changes": [], "lookup": None},
        ]
        await self.service.on_message("以后也多分享点科技相关的")
        await self.service.on_message("现在忙啥呢？")
        reopened = Store(self.home / "state.sqlite3")
        try:
            self.assertEqual(reopened.get("topics"), ["二次元", "科技"])
        finally:
            reopened.close()
        self.assertIn("二次元、科技", self.qq.sent[0])
        self.assertEqual(self.qq.sent[1], "正好闲着呢")
        self.assertEqual(self.bili.queries, [])
        self.assertEqual(len(self.store.history()), 4)

    def test_changes_need_current_evidence_and_local_permission(self):
        cases = [
            ({"kind": "topic_add", "value": "科技", "evidence": "以后多分享科技"}, "你在忙啥？"),
            ({"kind": "topic_add", "value": "科技", "evidence": "以后不要发科技"}, "以后不要发科技"),
            ({"kind": "topic_add", "value": "我的密码", "evidence": "以后分享我的密码"}, "以后分享我的密码"),
            ({"kind": "personality", "value": "真温柔", "evidence": "你性格真温柔"}, "你性格真温柔"),
        ]
        for proposal, current in cases:
            with self.subTest(proposal=proposal):
                self.assertEqual(self.service.apply_change(proposal, current), "")
        self.service.bilibili["allow_comments"] = False
        result = self.service.apply_change({"kind": "comments_on", "evidence": "开启评论"}, "开启评论")
        self.assertIn("本机", result)
        self.assertFalse(self.service._enabled("comments"))

    async def test_personality_preset_has_distinct_confirmation_and_survives_restart(self):
        await self.service.on_message("以后说话温柔一点")
        await self.service.on_message("把性格改成高冷")
        self.assertNotEqual(self.qq.sent[0], self.qq.sent[1])
        self.assertIn("柔和", self.qq.sent[0])
        self.assertIn("重点", self.qq.sent[1])
        self.assertEqual(self.model.calls, [])
        reopened = Store(self.home / "state.sqlite3")
        self.addCleanup(reopened.close)
        service = Service(self.home, self.settings, reopened, self.display, self.model, self.qq, self.bili)
        self.assertEqual(service.journal.identity(), {"tone": "高冷", "tone_preset": "冷淡"})
        self.model.responses = [{"reply": "先看看你要做什么。"}]
        await service.on_message("你有空吗？")
        self.assertIn("当前语气用「冷淡」", self.model.calls[-1][0])
        self.assertEqual(self.model.calls[-1][1][-1]["content"], "你有空吗？")
        await service.on_message("恢复默认性格")
        self.assertIsNone(reopened.get("tone"))

    async def test_chat_feeling_survives_restart_then_yields_to_present_context(self):
        self.model.responses = [
            {"reply": "哈哈，原来是桌宠自己被桌面绊了一跤。"},
            {"reply": "那个急刹确实有点好笑。"},
            {"reply": "忙了一天还碰上这事，确实挺累的。"},
        ]
        await self.service.on_message("笑死，刚才它在屏幕边上急刹")
        reopened = Store(self.home / "state.sqlite3")
        self.addCleanup(reopened.close)
        service = Service(self.home, self.settings, reopened, self.display, self.model, self.qq, self.bili)
        self.assertEqual(reopened.get("conversation_feeling")["mode"], "amused")
        await service.on_message("就是那一下")
        self.assertIn("上一轮的气氛可以淡淡延续", self.model.calls[-1][0])
        await service.on_message("不过我今天其实好累")
        self.assertIn("先接住对方这句里的难处", self.model.calls[-1][0])
        self.assertEqual(reopened.get("conversation_feeling")["mode"], "care")

    async def test_duplicate_draft_rewrites_prose_without_applying_rewrite_changes(self):
        old = "它这个急刹车怪好笑的。"
        self.store.record_turn("这个桌宠会突然停下", old)
        self.model.responses = [
            {"reply": "它这个急刹车怪好笑的！"},
            {"reply": "停在边上那一下，像差点坐过站。",
             "changes": [{"kind": "topic_add", "value": "科技", "evidence": "再回我刚才那句"}]},
        ]
        await self.service.on_message("再回我刚才那句")
        self.assertEqual(self.qq.sent, ["停在边上那一下，像差点坐过站。"])
        self.assertIn("把草稿重说一遍", self.model.calls[-1][0])
        self.assertIsNone(self.store.get("topics"))

    async def test_desktop_and_bili_context_feed_private_chat_and_same_thought_is_shared(self):
        self.settings["bilibili"]["allow_comments"] = False
        self.service.journal.record("desktop", "thought", "我刚给那个示波器研究小软件打了个招呼。")
        self.model.responses = [{"thought": "第一次听明白原来只换音高就能做出不同唱法。",
                                 "share": True, "share_note": "合成操作比较有意思。"},
                                {"reply": "你是说我桌宠气泡里那条吧。"}]
        await self.service.browse()
        discover = self.service.journal.recent(channel="bilibili")[-1]
        self.assertTrue(discover["bubble"])
        self.assertIn("只换音高", discover["text"])
        self.assertIn("只换音高", self.qq.sent[0])
        self.assertIn(_WORK["url"], self.qq.sent[0])
        self.assertNotIn("示波器研究", repr(self.model.calls[0]))
        await self.service.on_message("桌宠刚才那条链接发我")
        prompt = repr(self.model.calls[-1][1])
        self.assertIn("示波器研究", prompt)
        self.assertIn("只换音高", prompt)
        self.assertIn(_WORK["url"], self.qq.sent[-1])

    async def test_proactive_chat_is_grounded_and_duplicate_send_is_persistently_blocked(self):
        source = self.service.journal.record("desktop", "thought", "刚摆弄了一下电子琴软件。")
        self.store.set("next_proactive_at", time.time() - 1)
        self.store.set("last_qq_interaction", time.time())
        self.assertFalse(await self.service.proactive())
        self.assertEqual(self.model.calls, [])
        self.store.set("last_qq_interaction", time.time() - 3600)
        self.model.responses = [{"reply": "刚发现电子琴做反拍还挺顺手。", "source": source, "mood": "curious"}]
        with patch("desktop_pet.core.random.random", return_value=0):
            self.assertTrue(await self.service.proactive())
        self.assertEqual(len(self.qq.stickers), 1)
        self.assertTrue(self.qq.stickers[0][0].startswith(b"\x89PNG"))
        thought = self.service.journal.recent(channel="qq", kind="proactive")[-1]
        self.assertEqual(thought["text"], self.qq.stickers[0][1])
        self.assertTrue(thought["bubble"])
        self.assertIn("电子琴软件", repr(self.model.calls[-1]))
        reopened = Store(self.home / "state.sqlite3")
        self.addCleanup(reopened.close)
        service = Service(self.home, self.settings, reopened, self.display, self.model, self.qq, self.bili)
        self.assertFalse(await service.proactive())
        reopened.set("next_proactive_at", time.time() - 1)
        reopened.set("last_qq_interaction", time.time() - 3600)
        self.model.responses = [{"reply": thought["text"], "source": source}]
        self.assertFalse(await service.proactive())
        await service.on_message("不要主动找我聊天")
        self.assertFalse(service._enabled("proactive"))

    def test_old_private_message_is_recalled_only_with_a_matching_cue(self):
        self.store.record_turn("帮我记住示波器校准必须先观察方波。", "好。")
        for index in range(15):
            self.store.record_turn(f"测试日常交流{index}。", "收到。")
        history = self.store.recall("还记得我说过的示波器校准吗？")
        self.assertTrue(any("先观察方波" in row["content"] for row in history))
        self.assertEqual(self.store.recall("今天的示波器校准"), [])

    async def test_requested_video_is_confirmed_then_usable_in_followup(self):
        self.model.responses = [
            {"lookup": {"kind": "find", "value": "科技", "evidence": "推荐个科技视频"}},
            {"reply": "这条说的是声音合成。"},
            {"reply": "从输入音高、选声库开始讲。"},
        ]
        await self.service.on_message("推荐个科技视频")
        await self.service.on_message("这条视频讲啥？")
        self.assertEqual(self.store.get("last_work"), _WORK)
        self.assertEqual(self.bili.queries, [("科技",)])
        self.assertTrue(self.qq.sent[1].startswith("从输入音高"))

    async def test_bili_meme_search_reads_the_matched_video_without_a_model_lookup_plan(self):
        match = {**_WORK, "title": "大肥鱼偷吃大白饭", "summary": "一碗饭引出反差。", "cid": 451,
                 "duration_seconds": 31}
        self.bili.items = [match]
        self.bili.caption = "这碗白饭是我的。"
        self.model.responses = [{"reply": "大家在拿她惦记白饭开玩笑。"}]
        await self.service.on_message("你去B站搜一下大肥鱼和大白饭这个梗")
        self.assertEqual(self.bili.meme_queries, ["大肥鱼和大白饭"])
        self.assertEqual(self.bili.queries, [])
        self.assertEqual(len(self.model.calls), 1)
        evidence = json.loads(self.model.calls[0][1][0]["content"])["sources"][0]
        self.assertEqual(evidence["summary"], match["summary"])
        self.assertEqual(evidence["subtitle_excerpt"], self.bili.caption)
        self.assertIn(match["url"], self.qq.sent[0])
        self.assertEqual(self.store.get("topics"), None)

    async def test_posted_video_link_is_read_even_without_a_model_lookup_plan(self):
        self.bili.caption = "换一个声库，音色就变了。"
        self.model.responses = [{"reply": "换声库以后音色就不一样了。"}]
        await self.service.on_message(f"帮我看看这条视频讲啥 {_WORK['url']}")
        self.assertEqual(len(self.model.calls), 1)
        evidence = json.loads(self.model.calls[0][1][0]["content"])
        self.assertEqual(evidence["subtitle_excerpt"], self.bili.caption)
        self.assertIn(_WORK["url"], self.qq.sent[0])

    async def test_plain_meme_question_reads_multiple_sources_and_links_them(self):
        match = {**_WORK, "title": "大肥鱼多盛了一碗大白饭", "summary": "食堂里多盛了一碗饭。"}
        guide = {**_WORK, "id": "BV1r2yPYwEwV", "url": "https://www.bilibili.com/video/BV1r2yPYwEwV",
                 "title": "白饭梗科普", "summary": "解释评论区里的喂鱼玩法。", "source_kind": "explainer"}
        short = {**_WORK, "id": "BV1s2yPYwEwV", "url": "https://www.bilibili.com/video/BV1s2yPYwEwV",
                 "title": "大肥鱼又吃白饭了", "summary": ""}
        self.bili.items = [guide, short, guide, match]
        self.model.responses = [{"reply": "白饭有时指免费额度 [1]，食堂段子把它变成了真的一碗饭 [2]。"}]
        sources = {short["url"]: short, guide["url"]: {**guide, "subtitle_excerpt": "白饭也用来比喻免费额度。"},
                   match["url"]: {**match, "subtitle_excerpt": "今天你敢多吃一碗米饭。"}}
        with patch.object(self.bili, "describe", side_effect=lambda url, **options: sources[url]) as describe:
            await self.service.on_message("大肥鱼和大白饭是什么梗")
        self.assertEqual(self.bili.meme_queries, ["大肥鱼和大白饭"])
        self.assertEqual(self.bili.queries, [])
        self.assertEqual(len(self.model.calls), 1)
        self.assertTrue(all(call.kwargs == {"research_topic": "大肥鱼和大白饭"} for call in describe.call_args_list))
        evidence = json.loads(self.model.calls[0][1][0]["content"])["sources"]
        self.assertEqual([(row["kind"], row["subtitle_excerpt"]) for row in evidence],
                         [("解说", "白饭也用来比喻免费额度。"), ("例子", "今天你敢多吃一碗米饭。")])
        self.assertIn("免费额度", self.qq.sent[0])
        self.assertEqual(self.qq.sent[0].count(guide["url"]), 1)
        self.assertIn(match["url"], self.qq.sent[0])
        self.assertNotIn(short["url"], self.qq.sent[0])

    async def test_meme_question_with_natural_suffix_still_searches(self):
        self.bili.items = [{**_WORK, "summary": "白饭在评论区被用来比喻免费额度。", "source_kind": "explainer"}]
        for request in ("大肥鱼和大白饭是什么梗 你仔细看看再回答我", "大肥鱼和大白饭是什么梗呀，给我讲讲"):
            self.model.responses = [{"reply": "评论区有人把免费额度叫白饭。"}]
            await self.service.on_message(request)
        self.assertEqual(self.bili.meme_queries, ["大肥鱼和大白饭", "大肥鱼和大白饭"])
        self.assertEqual(len(self.model.calls), 2)
        self.assertTrue(all(_WORK["url"] in reply for reply in self.qq.sent))

    async def test_posted_video_supplies_local_speech_when_subtitles_are_missing(self):
        self.bili.items = [{**_WORK, "cid": 451, "duration_seconds": 31}]
        self.service.bilibili["transcription"] = {
            "ffmpeg": "portable/ffmpeg.exe", "whisper": "portable/whisper-cli.exe", "model": "portable/base.bin",
        }
        self.model.responses = [{"reply": "听见了她在念叨白饭。"}]
        with (patch("desktop_pet.storyboard.fetch_frame_sheet", return_value=None),
              patch("desktop_pet.video_audio.transcribe_video", return_value="0–16 秒语音转录：白饭") as transcribe):
            await self.service.on_message(f"帮我看看这条视频讲啥 {_WORK['url']}")
        transcribe.assert_called_once_with(
            _WORK["id"], 451, ffmpeg=self.home / "portable/ffmpeg.exe", whisper=self.home / "portable/whisper-cli.exe",
            model=self.home / "portable/base.bin",
        )
        evidence = json.loads(self.model.calls[0][1][0]["content"])
        self.assertEqual(evidence["speech_excerpt"], "0–16 秒语音转录：白饭")
        self.assertEqual(evidence["subtitle_excerpt"], "")

    async def test_requested_another_video_inherits_topic_and_skips_previous_link(self):
        new_work = {**_WORK, "id": "BV1r2yPYwEwV", "title": "计算机生成语音",
                    "url": "https://www.bilibili.com/video/BV1r2yPYwEwV"}
        self.bili.items = [_WORK, new_work]
        self.store.set("last_work", _WORK)
        self.store.record_turn("推荐个科技视频", _WORK["url"])
        self.model.responses = [
            {"lookup": {"kind": "find", "value": "科技", "evidence": "再来条类似的"}},
            {"reply": "这回换条语音生成的。"},
        ]
        await self.service.on_message("再来条类似的")
        self.assertEqual(self.bili.queries, [("科技",)])
        self.assertIn(new_work["url"], self.qq.sent[0])
        self.assertNotIn(_WORK["url"], self.qq.sent[0])

    async def test_background_public_decision_has_no_private_data_and_deduplicates(self):
        self.store.set("topics", ["二次元", "科技"])
        self.store.set("tone", "private-tone")
        self.store.record_turn("private user turn", "private assistant turn")
        self.bili.caption = "先给合成器输入音高。"
        self.model.responses = [{"share": True, "share_note": "这段把音高说得挺直观。",
                                 "comment": "这段声库换过去，尾音一下就透亮了。", "comment_basis": "声库", "mention": True}]
        await self.service.browse()
        state = json.loads((self.home / "status.json").read_text(encoding="utf-8"))
        self.assertEqual((state["activity"], state["url"]), ("sharing", _WORK["url"]))
        await self.service.browse()
        self.assertEqual(self.bili.queries, [("二次元",), ("科技",)])
        self.assertEqual(len(self.bili.comments), 1)
        self.assertTrue(self.bili.comments[0][-1])
        self.assertEqual(len(self.qq.sent), 1)
        self.assertNotIn("private", repr(self.model.calls))
        self.assertIn(self.bili.caption, repr(self.model.calls))
        self.assertEqual(self.store.db.execute("SELECT * FROM comment_receipt").fetchall(), [])

    async def test_confirmed_comment_receipt_keeps_only_platform_id_and_mention_intent(self):
        self.bili.comment_id = 54321
        self.model.responses = [{"comment": "声库切换会不会影响尾音？", "comment_basis": "声库", "mention": True}]
        await self.service.browse()
        reopened = Store(self.home / "state.sqlite3")
        try:
            self.assertEqual(reopened.db.execute("SELECT * FROM comment_receipt").fetchall(),
                             [(_WORK["id"], 54321, 1)])
            self.assertEqual(reopened.db.execute(
                "SELECT confirmed FROM action WHERE kind='comment' AND target=?", (_WORK["id"],)
            ).fetchone(), (1,))
        finally:
            reopened.close()

    async def test_share_question_does_not_override_the_decision_to_skip_a_mention(self):
        self.store.set("topics", ["二次元"])
        self.model.responses = [{"share": True, "share_note": "这段比较了两种声库的尾音。",
                                 "comment": "声库换成气声之后，副歌尾音会变得更短吗？",
                                 "comment_basis": "音高与声库", "mention": False}]
        await self.service.browse()
        self.assertEqual(len(self.qq.sent), 1)
        self.assertFalse(self.bili.comments[0][-1])

    def test_browsing_resumes_its_existing_schedule_after_restart(self):
        self.store.set("next_browse_at", None)
        with patch("desktop_pet.core.time.time", return_value=8100):
            self.service.journal.record("bilibili", "discovery", "看过一条公开视频", url=_WORK["url"])
        with (patch("desktop_pet.core.time.time", return_value=9900),
              patch("desktop_pet.core.time.monotonic", return_value=400),
              patch("desktop_pet.core.random.uniform", return_value=3600) as choose):
            self.assertEqual(self.service._browse_after(resume=True), 2200)
            self.assertEqual(self.store.get("next_browse_at"), 11700)
            self.assertEqual(self.service._browse_after(resume=True), 2200)
        choose.assert_called_once_with(2700, 6300)

    async def test_public_comment_uses_detail_fallback_and_avoids_recent_repeat(self):
        self.bili.comment_id = 54321
        self.model.responses = [
            {"thought": "有点想试一试。", "share": True, "share_note": "这段用了音高控制来合成歌声。",
             "comment": "生成一段歌声，合成器这回兼任歌手。", "mood": "amused"},
            {"comment": "生成一段歌声，合成器这回兼任歌手！"},
            {"comment": "高能反转，我的下巴掉了。", "comment_basis": "天降主角"},
        ]
        for identifier in (_WORK["id"], "BV1r2yPYwEwV", "BV1eU4y1Y7EF"):
            self.bili.items = [{**_WORK, "id": identifier, "url": f"https://www.bilibili.com/video/{identifier}"}]
            await self.service.browse()
        self.assertEqual([entry[1] for entry in self.bili.comments], ["生成一段歌声，合成器这回兼任歌手。"])
        self.assertTrue((self.qq.sent + [item[1] for item in self.qq.stickers])[0].startswith("有点想试一试。"))
        second_context = json.loads(self.model.calls[1][1][0]["content"])
        self.assertEqual(second_context["recent_public_comments"], ["生成一段歌声，合成器这回兼任歌手。"])

    async def test_bili_reply_uses_public_thread_context_and_continues_after_restart(self):
        self.store.reserve("comment", _WORK["id"])
        self.store.confirm_comment(_WORK["id"], 42, mention_requested=True)
        self.store.record_turn("只在 QQ 中显示的材料", "记住啦")
        self.store.set("last_seen_work", {**_WORK, "subtitle_excerpt": "副歌测试了声库自带的尾音。"})
        now = int(time.time())
        self.bili.notices = [BiliCommentReply(_WORK["id"], 77, 42, 42, 53, 22, now,
                                              "音高实验", "尾音很特别", "尾音很特别", "用了哪种声库？")]
        self.model.responses = [{"reply": "我只辨出了这个尾音，具体声库还真没听准。", "reply_basis": "哪种声库"}]
        self.qq.connected = False
        self.assertTrue(await self.service.reply_on_bilibili())
        self.assertEqual(self.bili.replies, [(53, "我只辨出了这个尾音，具体声库还真没听准。")])
        self.assertIn("用了哪种声库", self.model.calls[0][1][0]["content"])
        self.assertIn("副歌测试了声库自带的尾音", self.model.calls[0][1][0]["content"])
        self.assertNotIn("只在 QQ 中显示的材料", self.model.calls[0][1][0]["content"])
        reopened = Store(self.home / "state.sqlite3")
        try:
            service = Service(self.home, self.settings, reopened, self.display, self.model, self.qq, self.bili)
            self.assertFalse(await service.reply_on_bilibili())
            self.assertEqual(reopened.comment_targets()[61], (_WORK["id"], 42))
            self.bili.notices.append(BiliCommentReply(_WORK["id"], 77, 42, 61, 62, 22, now,
                                                       "音高实验", "尾音很特别", "", "是所用声库的固有效果。"))
            reopened.set("comments", False)
            self.assertFalse(await service.reply_on_bilibili())
            reopened.set("comments", True)
            self.model.responses = [{"reply": "怪不得尾音接得这么自然。", "reply_basis": "固有效果"}]
            self.assertTrue(await service.reply_on_bilibili())
            self.assertEqual(self.bili.replies[-1], (62, "怪不得尾音接得这么自然。"))
            self.assertIn("我只辨出了这个尾音，具体声库还真没听准。", self.model.calls[-1][1][0]["content"])
        finally:
            reopened.close()

    async def test_bili_reply_does_not_retry_an_uncertain_write_or_an_unsafe_answer(self):
        self.store.reserve("comment", _WORK["id"])
        self.store.confirm_comment(_WORK["id"], 42, mention_requested=True)
        now = int(time.time())
        self.bili.notices = [BiliCommentReply(_WORK["id"], 77, 42, 42, incoming, 22, now,
                                              "音高实验", "尾音很特别", "尾音很特别", "用了哪种声库？")
                             for incoming in (53, 54)]
        self.bili.fail_comment_reply = True
        self.model.responses = [{"reply": "听着像同一个声库的音高处理。", "reply_basis": "哪种声库"},
                                {"reply": "试试这个 https://example.com", "reply_basis": "哪种声库"}]
        with self.assertLogs("desktop_pet.core", level="WARNING"):
            self.assertFalse(await self.service.reply_on_bilibili())
        self.assertFalse(await self.service.reply_on_bilibili())
        self.assertFalse(await self.service.reply_on_bilibili())
        self.assertEqual(len(self.bili.replies), 1)
        self.assertTrue(self.store.has_attempt("comment_reply", "53"))
        self.assertTrue(self.store.has_attempt("comment_reply_skipped", "54"))
        self.assertEqual(self.store.comment_targets(), {42: (_WORK["id"], 42)})

    async def test_public_reply_can_use_latest_phrase_without_separate_basis(self):
        self.store.reserve("comment", _WORK["id"])
        self.store.confirm_comment(_WORK["id"], 42, mention_requested=True)
        now = int(time.time())
        self.bili.notices = [BiliCommentReply(
            _WORK["id"], 77, 42, 42, 53, 22, now,
            "音高实验", "尾音很特别", "尾音很特别", "能加长副歌尾音吗？",
        )]
        self.model.responses = [{"reply": "副歌尾音可以先试试调释放，实在不行再换声库。"}]
        self.assertTrue(await self.service.reply_on_bilibili())
        self.assertEqual(self.bili.replies, [(53, "副歌尾音可以先试试调释放，实在不行再换声库。")])

    async def test_public_comment_rewrites_invented_hands_on_experience(self):
        self.model.responses = [
            {"comment": "我装过这种声库，换音高的时候还踩过坑。", "comment_basis": "音高"},
            {"reply": "先改音高再挑声库，有点像台词都写完了才找配音。"},
        ]
        await self.service.browse()
        self.assertEqual(len(self.bili.comments), 1)
        self.assertEqual(self.bili.comments[0][1], "先改音高再挑声库，有点像台词都写完了才找配音。")
        self.assertIn("围绕作品或对方留言", self.model.calls[-1][0])

    def test_existing_database_keeps_old_comment_attempts_and_receipts_are_atomic(self):
        path = self.home / "old-core.sqlite3"
        with sqlite3.connect(path) as old:
            old.execute("CREATE TABLE action (kind TEXT, target TEXT, confirmed INTEGER DEFAULT 0, "
                        "PRIMARY KEY(kind, target))")
            old.execute("INSERT INTO action VALUES ('comment','prior',1)")
        old.close()
        migrated = Store(path)
        try:
            self.assertFalse(migrated.reserve("comment", "prior"))
            migrated.confirm_comment("prior", 55, mention_requested=False)
            migrated.confirm_comment("unreserved", 56, mention_requested=False)
            self.assertEqual(migrated.db.execute("SELECT * FROM comment_receipt").fetchall(), [])
            self.assertTrue(migrated.reserve("comment", "new"))
            with self.assertRaises(sqlite3.IntegrityError):
                migrated.confirm_comment("new", None, mention_requested=False)
            self.assertEqual(migrated.db.execute("SELECT confirmed FROM action WHERE target='new'").fetchone(), (0,))
            migrated.confirm_comment("new", 57, mention_requested=False)
            migrated.confirm_comment("new", 58, mention_requested=True)
            self.assertEqual(migrated.db.execute("SELECT * FROM comment_receipt").fetchall(), [("new", 57, 0)])
        finally:
            migrated.close()

    async def test_background_uses_verified_frame_samples_separately_from_subtitles(self):
        self.bili.items = [{**_WORK, "cid": 451, "part": 2, "duration_seconds": 47}]
        self.bili.caption = "先输入音高。"
        vision = AsyncMock()
        vision.observe_frames.return_value = "8 秒的画面显示软件音轨。"
        self.service.vision = vision
        self.model.responses = [{"share": False}]
        with patch("desktop_pet.storyboard.fetch_frame_sheet", return_value=(b"sheet", (8, 33))) as fetch:
            await self.service.browse()
        fetch.assert_called_once_with(_WORK["id"], 451, 47)
        vision.observe_frames.assert_awaited_once_with(b"sheet", (8, 33))
        evidence = json.loads(self.model.calls[-1][1][-1]["content"])
        self.assertEqual(evidence["subtitle_excerpt"], "先输入音高。")
        self.assertEqual(evidence["visual_sample"],
                         {"part": 2, "seconds": [8, 33], "observation": "8 秒的画面显示软件音轨。"})
        self.assertEqual(self.qq.sent, [])

    async def test_local_video_vision_keeps_frame_observation_and_text_without_cloud(self):
        video = {**_WORK, "cid": 451, "duration_seconds": 31}
        with (patch("desktop_pet.core.LocalWindowReader") as reader,
              patch("desktop_pet.storyboard.fetch_frame_sheet", return_value=(b"sheet", (0, 8, 16, 24))),
              patch("desktop_pet.storyboard.read_frame_text", return_value="00:08 画面文字：声库")):
            local = reader.return_value
            local.describe_video.return_value = "00:08 有两条并排的音轨。"
            self.service.local_vision = local
            self.service.vision = AsyncMock()
            evidence = await self.service._observe_video(video)
        local.describe_video.assert_called_once_with(b"sheet", (0, 8, 16, 24))
        self.service.vision.observe_frames.assert_not_awaited()
        self.assertEqual(evidence, {"part": 1, "seconds": (0, 8, 16, 24),
                                    "observation": "00:08 有两条并排的音轨。",
                                    "on_screen_text": "00:08 画面文字：声库"})

    async def test_video_followup_uses_subtitles_when_vision_quota_is_exhausted(self):
        self.bili.items = [{**_WORK, "cid": 451, "part": 1, "duration_seconds": 47}]
        self.bili.caption = "先输入音高。"
        vision = AsyncMock()
        vision.observe_frames.side_effect = ProviderError("HTTP 429")
        self.service.vision = vision
        self.model.responses = [{"reply": "从字幕来看，先给合成器选音高。"}]
        text = "看看这条视频讲啥 " + _WORK["url"]
        with patch("desktop_pet.storyboard.fetch_frame_sheet", return_value=(b"sheet", (8, 33))) as fetch:
            await self.service.on_message(text)
        fetch.assert_called_once_with(_WORK["id"], 451, 47)
        self.assertIn("从字幕来看", self.qq.sent[0])
        evidence = json.loads(self.model.calls[-1][1][-1]["content"])
        self.assertEqual(evidence["visual_sample"], {"part": 1, "seconds": [8, 33], "on_screen_text": ""})
        self.assertEqual(evidence["subtitle_excerpt"], "先输入音高。")

    async def test_frame_sheet_payload_is_bounded_openai_image_input(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "example", "DEEPSEEK_API_KEY": "example"}):
            openai = Model("codex")
            deepseek = Model("deepseekharness")
        image = bytes.fromhex("ffd8ffd9")
        with patch.object(openai, "json", new=AsyncMock(return_value={"observations": "显示音轨。"})) as model:
            self.assertEqual(await openai.observe_frames(image, (8, 33)), "显示音轨。")
            payload = model.await_args.args[1][0]["content"]
            self.assertTrue(payload[1]["image_url"].startswith("data:image/jpeg;base64,"))
            self.assertIn("33 秒", payload[0]["text"])
            self.assertIn("JSON", payload[0]["text"])
            self.assertEqual(await openai.observe_frames(b"not jpeg", (8, 33)), "")
            self.assertEqual(model.await_count, 1)
        self.assertEqual(await deepseek.observe_frames(image, (8, 33)), "")

    async def test_uncertain_qq_write_is_not_repeated_after_receipt_timeout(self):
        self.settings["bilibili"]["allow_comments"] = False
        self.qq.drop_receipt = True
        self.model.responses = [{"share": True, "share_note": "这段把合成原理说得挺直观。"}]
        with self.assertRaises(TimeoutError):
            await self.service.browse()
        await self.service.browse()
        self.assertEqual(len(self.qq.sent), 1)
        self.assertTrue(self.store.has_attempt("share", _WORK["id"]))

    async def test_news_schedule_is_grounded_and_delivers_one_safe_table(self):
        self.assertEqual(daily_time("八点半"), "08:30")
        self.assertTrue(mentioned_time("每天晚上八点半发新闻表", "20:30"))
        self.assertFalse(mentioned_time("每天晚上八点半发新闻表", "08:30"))
        confirmation = self.service.apply_change(
            {"kind": "news_daily", "value": "20:30", "evidence": "每天晚上八点半发新闻表"},
            "每天晚上八点半发新闻表",
        )
        self.assertIn("20:30", confirmation)
        self.store.set("news", {"first": "2000-01-01", "time": "00:00"})
        rows = [{"title": "=malicious spreadsheet text", "source": "Test News",
                 "link": "https://example.com/news", "posted": datetime.now(timezone.utc)}]
        with patch("desktop_pet.core.collect_headlines", return_value=rows) as collect:
            self.assertTrue(await self.service.send_news())
            self.assertFalse(await self.service.send_news())
        self.assertEqual(collect.call_count, 1)
        self.assertEqual(self.qq.files[0].suffix, ".xlsx")
        report = load_workbook(self.qq.files[0])
        self.addCleanup(report.close)
        self.assertEqual(report.active["B2"].value, "=malicious spreadsheet text")
        self.assertEqual(report.active["B2"].data_type, "s")
        self.assertEqual(report.active["D2"].hyperlink.target, "https://example.com/news")

    async def test_news_ranking_cannot_invent_or_repeat_source_rows(self):
        rows = [{"title": f"真实新闻 {number}", "source": "Test News",
                 "link": f"https://example.com/news/{number}", "posted": datetime.now(timezone.utc)}
                for number in range(1, 11)]
        self.model.responses = [{"selected": [3, 3, 0, 2, 10, 6, 11]}]
        with patch("desktop_pet.core.collect_headlines", return_value=rows):
            self.assertTrue(await self.service.send_news(on_request=True))
        report = load_workbook(self.qq.files[0])
        self.addCleanup(report.close)
        self.assertEqual([cell.hyperlink.target for cell in report.active["D"][1:]],
                         [f"https://example.com/news/{index}" for index in (3, 2, 10, 6)])

    def test_rss_omits_old_and_http_links(self):
        xml = b"""<rss><channel><title>News Desk</title>
            <item><title>Today's headline</title><link>https://example.com/news</link>
            <pubDate>Wed, 09 Dec 2026 09:00:00 GMT</pubDate></item>
            <item><title>Old</title><link>https://example.com/old</link>
            <pubDate>Wed, 02 Dec 2026 09:00:00 GMT</pubDate></item>
            <item><title>Wrong scheme</title><link>http://example.com/news</link>
            <pubDate>Wed, 09 Dec 2026 09:00:00 GMT</pubDate></item>
            </channel></rss>"""
        headlines = parse_headlines(xml, datetime(2026, 12, 9, 10, tzinfo=timezone.utc), "example.com")
        self.assertEqual([(item["title"], item["source"]) for item in headlines],
                         [("Today's headline", "News Desk")])

    def test_default_feeds_keep_recent_chinese_articles_with_direct_links(self):
        now = datetime(2026, 12, 9, 3, tzinfo=timezone.utc)
        reports = [
            {"title": "国内新闻报道", "url": "http://news.cctv.com/2026/12/09/ARTIabc.shtml?ref=index",
             "focus_date": "2026-12-09 10:30:00"},
            {"title": "无法打开的报道", "url": "https://news.cctv.com/2026/12/09/ARTIbad.shtml",
             "focus_date": "2026-12-09 10:30:00"},
            {"title": "新闻栏目", "url": "https://news.cctv.com/china/",
             "focus_date": "2026-12-09 10:30:00"},
            {"title": "English headline", "url": "https://news.cctv.com/2026/12/09/ARTIxyz.shtml",
             "focus_date": "2026-12-09 10:30:00"},
            {"title": "发布时间已过期", "url": "https://news.cctv.com/2026/12/06/ARTIxyz.shtml",
             "focus_date": "2026-12-06 10:30:00"},
        ]
        payload = json.dumps({"data": {"list": reports}})

        def feed_response(request, timeout):
            if request.full_url.endswith("china_1.jsonp"):
                return BytesIO(f"china({payload});".encode())
            if request.full_url.endswith("world_1.jsonp"):
                return BytesIO(b"world({invalid JSON});")
            if request.full_url.endswith("/rss/china.xml"):
                return BytesIO("""<rss><channel><title>原标题</title><item>
                    <title>中新网政策报道</title><link>https://www.chinanews.com.cn/gn/2026/12-09/123.shtml</link>
                    <pubDate>Wed, 09 Dec 2026 10:05:00 +0800</pubDate>
                    </item></channel></rss>""".encode())
            raise IncompleteRead(b"")

        with patch("desktop_pet.workflows.build_opener") as opener, patch(
            "desktop_pet.workflows._article_available", side_effect=lambda row: "ARTIbad" not in row["link"]
        ):
            opener.return_value.open.side_effect = feed_response
            rows = collect_headlines(DEFAULT_FEEDS, now)

        self.assertEqual([(row["title"], row["source"], row["link"]) for row in rows], [
            ("国内新闻报道", "央视网", "https://news.cctv.com/2026/12/09/ARTIabc.shtml"),
            ("中新网政策报道", "中国新闻网", "https://www.chinanews.com.cn/gn/2026/12-09/123.shtml"),
        ])

    def test_provider_modes_and_personas(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "example", "DEEPSEEK_API_KEY": "example"}):
            openai = Model("codex")
            deepseek = Model("deepseekharness")
        self.assertEqual(CHARACTERS["codex"][:2], ("bailong", "白龙娘"))
        self.assertEqual(CHARACTERS["deepseekharness"][:2], ("dafeiyu", "大肥鱼"))
        self.assertEqual(openai._payload("Return JSON", [])["text"]["format"]["type"], "json_object")
        self.assertEqual(deepseek._payload("Return JSON", [])["response_format"]["type"], "json_object")
