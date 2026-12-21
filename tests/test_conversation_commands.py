"""End-to-end private intent regressions. All network/account operations are doubles."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from desktop_pet.chat_intents import local_settings, read_only_alias, topic_hints
from desktop_pet.command_language import FollowUp, guarded
from desktop_pet.connectors import QQText
from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.desk import focus_until
from desktop_pet.provider import ProviderError
from desktop_pet.workflows import daily_time, mentioned_time


def video(n):
    code = f"BV{n:010}"
    return {"id": code, "kind": "video", "title": f"示例{n}", "summary": "模拟作品",
            "url": "https://www.bilibili.com/video/" + code}


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2030, 1, 7, 9, 0, tzinfo=timezone.utc)
        self.enterContext(patch("time.time", return_value=self.now.timestamp()))
        self.start()

    def start(self, host="deepseekharness"):
        home = self.folder / host
        home.mkdir(exist_ok=True)
        self.store = Store(home / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.qq = Mock(bot_id=20, peer_id=30, connected=True, set_nickname=AsyncMock(return_value="昵称已提交。"),
                       send=AsyncMock(), send_file=AsyncMock(), set_avatar=AsyncMock(return_value="头像已提交。"))
        self.model = Mock(json=AsyncMock(return_value={"reply": "明白了。"}))
        self.bili = Mock()
        self.settings = {"host": host, "news": {"timezone": "UTC"},
                         "bilibili": {"allow_comments": True, "allow_mentions": True, "mention_uid": 11}}
        self.service = Service(home, self.settings, self.store, ActivityDisplay(home, host),
                               self.model, self.qq, self.bili)
        self.profile = self.service.profiles.bili = Mock()
        self.profile.set_avatar.return_value = "B 站已提交。"
        self.profile.plan_name.return_value = (11, "等待确认。")
        self.count = 0

    async def say(self, body, *, standalone=True, age=0):
        self.count += 1
        previous = self.qq.send.await_count
        await self.service.on_message(QQText(body, str(self.count), int(time.time()) - age, standalone))
        self.assertEqual(self.qq.send.await_count, previous + 1, body)
        return self.qq.send.await_args.args[0]

    async def test_daily_news_asks_only_for_time_then_edits_the_existing_job(self):
        for host in ("deepseekharness", "codex"):
            self.start(host)
            self.assertIn("几点", await self.say("每天整理一份国内新闻简报发我"))
            self.assertIn("08:15", await self.say("就早上八点一刻吧"))
            self.assertIn("20:45", await self.say("那改到晚上八点三刻"))
            self.assertEqual(self.store.get("news")["time"], "20:45")
            self.assertIn("20:45", await self.say("现在的新闻表是几点发？"))
            await self.say("取消每日新闻简报")
            self.assertIsNone(self.store.get("news"))
            self.model.json.assert_not_awaited()

    async def test_schedule_and_immediate_delivery_have_independent_receipts(self):
        self.service.send_news = AsyncMock(return_value=True)
        reply = await self.say("每天中午一点半整理新闻表给我，今天先来一份")
        self.assertIn("13:30", reply)
        self.assertIn("发你了", reply)
        self.service.send_news.assert_awaited_once_with(on_request=True)
        self.service.send_news.return_value = False
        self.assertIn("没取到", await self.say("现在给我发一份新闻表"))
        self.assertEqual(self.store.get("news")["time"], "13:30")
        self.model.json.assert_not_awaited()

    async def test_reset_corrections_status_then_stop(self):
        self.assertIn("几个小时", await self.say("帮我定期盯着Codex额度重置"))
        self.assertIn("12 小时", await self.say("每隔十二小时查一次"))
        self.assertIn("3 小时", await self.say("换成三个钟头一次"))
        self.assertIn("3 小时", await self.say("你还在查 Codex 重置吗？"))
        self.assertEqual(self.store.get("codex_reset_watch")["interval_hours"], 3)
        await self.say("关闭Codex重置提醒")
        self.assertIsNone(self.store.get("codex_reset_watch"))
        self.model.json.assert_not_awaited()

    async def test_no_watch_on_unrelated_host_or_question(self):
        for text in ("每小时看看 other.invalid 的重置消息", "每3小时查一下codex-reset.com.example.invalid",
                     "你可以每6小时检查Codex重置吗？", "如果每4小时查一下Codex重置，合适吗？"):
            await self.say(text)
            self.assertIsNone(self.store.get("codex_reset_watch"))

    async def test_no_schedule_from_stale_prompt_or_topic_switch(self):
        await self.say("每天推送新闻表给我")
        self.service.follow_up = FollowUp("news_time", "", 0)
        await self.say("早上六点")
        await self.say("每天推送新闻表给我")
        await self.say("我今天很开心")
        await self.say("下午三点")
        self.assertIsNone(self.store.get("news"))

    async def test_reminder_with_profile_words_is_only_a_private_reminder(self):
        await self.say("明早十点半提醒我换一张QQ头像")
        [r] = self.service.reminders.upcoming()
        self.assertEqual(r["text"], "换一张QQ头像")
        self.assertIn("15:15", await self.say("还是改到下午三点一刻吧"))
        [moved] = self.service.reminders.upcoming()
        self.assertEqual(moved["id"], r["id"])
        self.assertEqual(datetime.fromtimestamp(moved["due_at"], timezone.utc).day, 8)
        self.qq.set_avatar.assert_not_awaited()
        self.model.json.assert_not_awaited()
        self.assertEqual(self.store.history(), [])

    async def test_missing_task_and_trailing_duration_and_weekly_time_adjustment(self):
        self.assertIn("什么", await self.say("过一刻钟提醒我"))
        self.assertIn("09:15", await self.say("提醒我下楼"))
        self.assertIn("什么时候", await self.say("提醒我取包裹"))
        self.assertIn("10:20", await self.say("过一小时二十分钟"))
        self.assertIn("09:30", await self.say("提醒我休息，半小时后"))
        await self.say("每周三下午三点喊我开会")
        await self.say("把第四条提醒改到晚上八点半")
        [weekly] = [v for v in self.service.reminders.upcoming() if v["id"] == 4]
        self.assertEqual(weekly["repeat"], "每周三")
        self.assertIn("取消", await self.say("取消刚才那条提醒"))
        self.assertEqual(len(self.service.reminders.upcoming()), 3)
        self.model.json.assert_not_awaited()

    async def test_private_memory_supports_correction_and_chinese_ids(self):
        await self.say("我平时用铅笔，帮我记下来")
        self.assertIn("改好了", await self.say("把刚才那条改成我平时用钢笔"))
        self.assertIn("钢笔", await self.say("你现在记住了哪些事？"))
        await self.say("忘掉第一条记忆")
        self.assertEqual(self.service.memories.items(), [])
        self.assertEqual(self.store.history(), [])
        self.model.json.assert_not_awaited()

    async def test_focus_time_and_status_are_distinct(self):
        for text, length in (("让我专注半个小时", 30), ("开启勿扰一刻钟", 15),
                             ("专注模式一个半小时", 90), ("来个番茄钟", 25)):
            await self.say(text)
            self.assertEqual(focus_until(self.store), time.time() + 60 * length)
        self.assertIn("专注到", await self.say("专注还剩多久？"))
        await self.say("把勿扰模式关掉")
        self.assertFalse(focus_until(self.store))
        self.model.json.assert_not_awaited()

    async def test_platform_specific_rename_after_avatar_still_needs_confirmation(self):
        await self.say("给自己换个B站晚安头像")
        await self.say("接着昵称也换成蓝风铃")
        self.assertIsNotNone(self.service.profiles.plan)
        self.profile.set_name.assert_not_called()
        self.qq.set_nickname.assert_not_awaited()
        self.assertNotIn("蓝风铃", repr(self.service._private_chat_context("改好了吗")))
        await self.say("QQ改名叫做云朵")
        self.qq.set_nickname.assert_awaited_once_with("云朵")
        self.assertEqual(self.store.history(), [])
        self.model.json.assert_not_awaited()

    async def test_compound_controls_do_not_invert_other_settings(self):
        await self.say("关闭自动分享")
        await self.say("评论继续，但先别@我")
        self.assertTrue(self.service._enabled("comments"))
        self.assertFalse(self.service._enabled("mentions"))
        self.assertFalse(self.service._enabled("sharing"))
        await self.say("把B站评论关掉")
        self.assertIn("还关着", await self.say("开启评论提及"))
        self.settings["bilibili"]["allow_comments"] = False
        self.assertIn("授权", await self.say("打开自动评论"))
        self.assertFalse(self.service._enabled("comments"))
        self.assertFalse(self.service._enabled("sharing"))
        self.model.json.assert_not_awaited()

    async def test_interest_follow_up_keeps_other_interests_and_never_turns_off_sharing(self):
        self.store.set("topics", ["绘画"])
        self.model.json.return_value = {"reply": "记住了", "changes": [{"kind": "share_off", "evidence": "分享"}]}
        await self.say("以后多分享点天文和科普的视频，绘画也保留")
        await self.say("摄影也加上")
        await self.say("以后别再给我推荐天文了")
        self.assertEqual(self.store.get("topics"), ["绘画", "科普", "摄影"])
        self.assertTrue(self.service._enabled("sharing"))
        self.bili.discover.assert_not_called()
        self.model.json.side_effect = ProviderError("offline")
        self.assertIn("园艺", await self.say("以后也多给我发点园艺相关的视频"))
        self.assertIn("园艺", self.store.get("topics"))

    async def test_local_read_query_uses_actual_data_and_checks_evidence(self):
        self.service.desk.handle("专注20分钟")
        self.model.json.return_value = {"query": {"kind": "focus", "evidence": "番茄钟"},
                                        "reply": "没开呀。"}
        self.assertIn("09:20", await self.say("我的番茄钟还有多长时间响？"))
        for proposal in ({"kind": "cancel", "evidence": "番茄钟"},
                         {"kind": "focus", "evidence": "完全没有"},
                         {"kind": "favorites", "evidence": "番茄钟"},
                         {"kind": "focus", "evidence": "番茄钟", "action": "stop"}):
            self.assertFalse(read_only_alias(proposal, "番茄钟还要多久"))
        self.assertTrue(focus_until(self.store))

    async def test_reference_after_link_and_bookmark_select_same_video(self):
        a, b = video(1), video(2)
        self.service.videos.remember([a, b])
        self.store.set("last_work", a)
        self.assertIn(b["url"], await self.say("最后一条的链接给我"))
        self.assertIn(b["url"], await self.say("原链接呢？"))
        await self.say("收藏这条")
        self.assertEqual(self.service.desk.saved()[0]["url"], b["url"])
        await self.say("把第一条视频加入收藏夹")
        self.assertEqual(self.service.desk.saved()[0]["url"], a["url"])
        self.assertIn("没有这个编号", await self.say("收藏第七条"))
        self.assertEqual(len(self.service.desk.saved()), 2)
        self.model.json.assert_not_awaited()
        self.bili.discover.assert_not_called()

    async def test_transcript_question_or_attachment_cannot_approve_proposals(self):
        self.store.set_many({"comments": False, "news": {"time": "12:00", "first": "2030-01-07"}})
        self.service.reminders.handle("一刻钟后提醒我休息")
        self.model.json.return_value = {"reply": "开启了。", "changes": [
            {"kind": "comments_on", "evidence": "开启评论"},
            {"kind": "news_cancel", "evidence": "取消新闻表"}]}
        for text in ("如果开启评论会发生什么", "你刚说开启评论", "我想知道怎么开启评论？",
                     "开启评论吗", "不要开启评论", "先别开启评论", "请解释「开启评论」",
                     "你能取消新闻表吗？", "我没让你取消新闻表", "取消提醒 #1？"):
            await self.say(text)
            self.assertFalse(self.service._enabled("comments"), text)
            self.assertTrue(self.store.get("news"), text)
            self.assertEqual(len(self.service.reminders.upcoming()), 1)
        await self.say("开启评论", age=600)
        await self.say("开启评论", standalone=False)
        self.assertFalse(self.service._enabled("comments"))

    async def test_do_not_claim_an_unexecuted_task_or_convert_search_to_a_preference(self):
        for claim in ("已经设置好了。", "帮你设好了。", "已修改。", "我记下了。"):
            self.model.json.return_value = {"reply": claim}
            reply = await self.say("以后把你喜欢的栏目改成另一种")
            self.assertIn("还没改设置", reply)
        self.model.json.return_value = {"changes": [{"kind": "topic_add", "value": "星空",
                                                   "evidence": "今天推荐一条星空视频"}]}
        await self.say("今天推荐一条星空视频")
        self.assertFalse(self.store.get("topics"))

    async def test_tone_model_query_and_proactive_do_not_change_other_switches(self):
        self.service.router = Mock(refresh=AsyncMock(), describe=Mock(return_value="模型已验证"))
        await self.say("以后跟我聊天的时候稍微俏皮点")
        self.assertEqual(self.store.get("tone_preset"), "俏皮")
        self.assertEqual(await self.say("你现在的思考强度是多少？"), "模型已验证")
        self.service.router.refresh.assert_not_awaited()
        await self.say("麻烦你检查一下模型更新")
        self.service.router.refresh.assert_awaited_once_with(force=True)
        await self.say("以后别主动找我聊天了")
        self.assertFalse(self.service._enabled("proactive"))
        await self.say("我想让你主动找我聊天")
        self.assertTrue(self.service._enabled("proactive"))
        await self.say("把语气换回原来的")
        self.assertIsNone(self.store.get("tone"))
        self.assertTrue(self.service._enabled("sharing"))

    def test_model_cannot_act_on_quoted_fragments_or_negated_whole_turns(self):
        base = {
            "让自动分享恢复": "share_on", "开启自动分享": "share_on", "打开B站评论": "comments_on",
            "开启主动聊天": "proactive_on", "关闭自动评论": "comments_off", "开启评论提及": "mentions_on",
            "每天下午一点整理新闻表": "news_daily", "以后说话柔和一点": "personality",
            "以后多推荐点园艺作品": "topic_add", "我不想你主动找我聊天": "proactive_off",
        }
        frames = ("如果我说{}", "例如{}", "你刚才说{}", "我只是在举例，{}", "我没有让你{}",
                  "我不希望你{}", "假如{}", "不允许{}", "先别{}", "不要{}", "不用{}",
                  "请解释一下{}", "我只想问一下{}", "我在研究{}的原理", "教我怎么{}",
                  "{}，先别执行", "{}，但不要提交", "{}？", "{}吗", "刚刚是不是{}")
        for command, kind in base.items():
            for template in frames:
                text = template.format(command)
                for evidence in (command, text):
                    value = {"personality": "柔和", "news_daily": "13:00", "topic_add": "园艺"}.get(kind)
                    change = {"kind": kind, "value": value, "evidence": evidence}
                    self.assertFalse(self.service.apply_change(change, text), text)
                self.assertFalse(any(i.kind not in {"news_status", "reset_status", "status"}
                                     for i in local_settings(text, None, news=True, watching=True)), text)
                self.assertFalse(topic_hints(text, None), text)
        self.assertIsNone(self.store.get("news"))
        self.assertIsNone(self.store.get("topics"))
        self.assertIsNone(self.store.get("tone"))

    async def test_local_intent_matrix_for_natural_requests_and_non_commands(self):
        cases = [
            ("每隔半天看看 Codex 有没有重置", "reset_interval", "12"),
            ("每两天留意一下 Codex 额度重置", "reset_interval", "48"),
            ("之前的新闻表改到早上九点", "news_daily", "09:00"),
            ("我想每天清晨七点收到一份早报", "news_daily", "07:00"),
            ("帮我汇总最新的国内新闻发过来", "news_now", ""),
            ("你现在是max吗", "model_status", ""),
            ("你现在用的是最高档吗？", "model_status", ""),
            ("我想知道我有什么分享偏好", "status", ""),
            ("以后别在B站评论区艾特我", "mentions_off", ""),
            ("你多主动找我聊聊天", "proactive_on", ""),
            ("我不想让你主动来找我了", "proactive_off", ""),
            ("先不要主动发视频", "share_off", ""),
        ]
        for raw, kind, value in cases:
            results = local_settings(raw, None, news=True, watching=True)
            self.assertEqual([(r.kind, r.value) for r in results], [(kind, value)], raw)
        for t in ("今天的天空挺好看的", "我今天看了两条新闻", "假设每天发一份早报",
                  "等会再考虑要不要开启自动评论", "我不要你帮我打开自动分享", "你知不知道明早有什么新闻"):
            self.assertFalse(local_settings(t, None, news=False, watching=False), t)
        self.assertTrue(guarded("先别真的设置啊"))

    async def test_referenced_task_is_not_allowed_to_change_other_settings(self):
        await self.say("明天下午五点提醒我确认是否开启自动评论")
        self.assertEqual(len(self.service.reminders.upcoming()), 1)
        self.assertIsNone(self.store.get("comments"))
        await self.say("先别取消提醒 #1")
        self.assertEqual(len(self.service.reminders.upcoming()), 1)
        await self.say("提醒我关闭自动分享，半小时以后")
        self.assertEqual(len(self.service.reminders.upcoming()), 2)
        self.assertTrue(self.service._enabled("sharing"))
        await self.say("三刻钟后记得叫我去拿钥匙")
        self.assertEqual(len(self.service.reminders.upcoming()), 3)

    def test_clock_boundaries_and_slots(self):
        for phrase, expected in (("八点一刻", "08:15"), ("两点三刻", "02:45"), ("十二点整", "12:00")):
            self.assertEqual(daily_time(phrase), expected)
        self.assertFalse(mentioned_time("每天二十五点发新闻表", "05:00"))
        self.assertTrue(mentioned_time("每日中午两点整", "14:00"))
        self.assertFalse(topic_hints("技术也要", None))
        self.assertFalse(topic_hints("技术也要", FollowUp("topics", "", 0)))
        for s in ("不要开启评论", "取消提醒吗", "之前说关闭评论", "“开启评论”是什么意思"):
            self.assertTrue(guarded(s), s)
            self.assertFalse(local_settings(s, None, news=True, watching=True))
