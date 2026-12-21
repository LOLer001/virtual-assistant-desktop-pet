"""Avatar wording, account scope and preview-only model suggestions in a fake inbox."""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, Mock

from desktop_pet.avatar import STYLES, make_avatar
from desktop_pet.avatar_intent import suggest_style
from desktop_pet.connectors import DeliveryUncertain, QQClient, QQText
from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.profiles import _parse, _portrait_parts
from desktop_pet.provider import ProviderError


class AvatarLanguageTests(unittest.IsolatedAsyncioTestCase):
    def boot(self, host="deepseekharness"):
        home = Path(self.enterContext(TemporaryDirectory()))
        store = Store(home / "state.sqlite3")
        self.addCleanup(store.close)
        self.qq = QQClient("ws://127.0.0.1:3001", "fixture", 12, 34)
        self.qq.send = AsyncMock()
        self.qq.send_sticker = AsyncMock()
        self.qq.set_avatar = AsyncMock(return_value="QQ 已接收头像。")
        self.qq.set_nickname = AsyncMock(return_value="QQ 已接收昵称。")
        self.model = Mock()
        self.model.json = AsyncMock(return_value={"reply": "我在听。"})
        self.app = Service(home, {"host": host, "news": {"timezone": "UTC"}}, store,
                           ActivityDisplay(home, host), self.model, self.qq, Mock())
        self.bili = self.app.profiles.bili = Mock()
        self.bili.set_avatar.return_value = "B 站已接收头像。"
        self.bili.plan_name.return_value = (12, "稍后确认")
        self.count = 0

    async def say(self, body, *, age=0, standalone=True):
        self.count += 1
        event = QQText(body, str(self.count), int(time.time()) - age, standalone)
        await self.app.on_message(event)
        return event

    def unchanged(self):
        self.qq.set_avatar.assert_not_awaited()
        self.bili.set_avatar.assert_not_called()
        self.qq.set_nickname.assert_not_awaited()
        self.bili.set_name.assert_not_called()
        self.bili.plan_name.assert_not_called()

    def test_word_order_matrix_preserves_platform_pose_and_character(self):
        for scope, targets in (("ＱＱ", ("QQ",)), ("B 站", ("B站",)), ("QQ 以及 B 站", ("QQ", "B站"))):
            for style in STYLES:
                for phrase in (f"{scope}的头像改为{style}吧", f"{scope}换成{style}的头像",
                               f"接着，给自己换一张{scope}{style}头像",
                               f"用{style}那张当{scope}头像", f"把{scope}头像换成白龙的{style}头像"):
                    with self.subTest(phrase=phrase):
                        req = _parse(phrase)
                        self.assertEqual((req.action, req.targets), ("avatar", targets))
                        character = "白龙娘" if "白龙" in phrase else "大肥鱼"
                        self.assertEqual(_portrait_parts(req.value, "大肥鱼"), (character, style))

    async def test_rename_then_three_ways_to_request_one_pose_on_both_hosts(self):
        for host, person in (("deepseekharness", "大肥鱼"), ("codex", "白龙娘")):
            self.boot(host)
            await self.say("QQ昵称设为蓝天泡泡")
            await self.say("接着，头像也换成正在吃米饭的那张吧")
            self.qq.set_avatar.assert_awaited_once_with(make_avatar(person, "吃饭"))
            await self.say("QQ改为干饭的头像")
            await self.say("请把 QQ 头像换成吃东西那款")
            self.qq.set_avatar.assert_awaited_once()
            self.qq.set_nickname.assert_awaited_once_with("蓝天泡泡")
            self.assertIn("没有重复提交", self.qq.send.await_args.args[0])
            self.assertFalse(self.bili.mock_calls)
            self.model.json.assert_not_awaited()

    async def test_reversed_order_is_a_first_class_request_without_history(self):
        for text in ("接下来头像也设成吃白米饭的头像",
                     "QQ换成炫饭那张头像", "拿吃饭的白龙当QQ头像", "用捧饭碗那张做 QQ 头像"):
            with self.subTest(text=text):
                self.boot()
                await self.say(text)
                person = "白龙娘" if "白龙" in text else "大肥鱼"
                self.qq.set_avatar.assert_awaited_once_with(make_avatar(person, "吃饭"))
                self.assertFalse(self.bili.mock_calls)
                self.qq.set_nickname.assert_not_awaited()
                self.model.json.assert_not_awaited()

    async def test_pronouns_and_a_trailing_pose_still_describe_one_request(self):
        for text in ("头像用你在睡觉的那张", "把你打瞌睡的那张设成QQ头像", "然后呢，换一下你的QQ头像，晚安那款",
                     "我希望你换张睡觉的头像", "帮我把你的头像换成晚安那张", "换个头像呗，打瞌睡那个"):
            with self.subTest(text=text):
                self.boot()
                await self.say(text)
                self.qq.set_avatar.assert_awaited_once_with(make_avatar("大肥鱼", "晚安"))
                self.bili.set_avatar.assert_not_called()
                self.model.json.assert_not_awaited()

    async def test_greeting_has_a_local_preview_and_never_uploads_without_consent(self):
        self.boot()
        await self.say("B站头像换成举起小手跟大家道早安")
        self.assertEqual(self.app.profiles.preview.style, "挥手")
        self.qq.send_sticker.assert_awaited_once()
        self.model.json.assert_not_awaited()
        self.unchanged()
        await self.say("预览一张挥手的QQ头像")
        self.assertEqual(self.app.profiles.preview.targets, ("QQ",))
        self.assertEqual(self.app.profiles.preview.style, "挥手")
        self.unchanged()

    async def test_new_field_carries_single_platform_but_never_confirms_a_name(self):
        self.boot()
        await self.say("把B站昵称改成云上花园")
        code = self.app.profiles.plan.code
        await self.say("然后，头像也改成挥手那张吧")
        self.bili.set_avatar.assert_called_once_with(make_avatar("大肥鱼", "挥手"))
        self.qq.set_avatar.assert_not_awaited()
        self.bili.set_name.assert_not_called()
        self.assertEqual(self.app.profiles.plan.code, code)
        await self.say("QQ也改为挥手的头像")
        self.qq.set_avatar.assert_awaited_once()
        self.bili.set_avatar.assert_called_once()
        self.model.json.assert_not_awaited()

    async def test_platform_link_is_short_lived_and_a_new_subject_resets_it(self):
        for interruption in ("expired", "topic", "cancel"):
            self.boot()
            await self.say("B站昵称改为雨中漫步")
            if interruption == "expired":
                self.app.profiles.name_scope_until = 0
            else:
                await self.say("刚才那首歌挺好听" if interruption == "topic" else "取消改名")
            await self.say("头像也设为好奇的那张")
            self.bili.set_avatar.assert_not_called()
            self.qq.set_avatar.assert_awaited_once_with(make_avatar("大肥鱼", "好奇"))

    async def test_partial_platform_is_not_expanded_to_both_by_a_pronoun(self):
        self.boot()
        await self.say("两个头像都换成开心")
        self.unchanged()
        self.assertIn("没动", self.qq.send.await_args.args[0])

    async def test_preview_cannot_cross_platform_or_be_applied_twice(self):
        self.boot()
        await self.say("预览B站开心头像")
        await self.say("QQ头像就换成这张")
        self.unchanged()
        await self.say("那就改成晚安头像")
        self.unchanged()
        await self.say("就用这张吧")
        await self.say("就用这张头像")
        self.qq.set_avatar.assert_not_awaited()
        self.bili.set_avatar.assert_called_once_with(make_avatar("大肥鱼", "晚安"))

    async def test_pronouns_without_live_preview_do_not_select_randomly(self):
        self.boot()
        for text in ("QQ头像改成那张", "把头像换成这款吧", "B站也换成这张头像", "就用这张头像"):
            await self.say(text)
            self.unchanged()
        await self.say("预览QQ晚安头像")
        await self.say("先别换头像")
        await self.say("就用这张头像")
        self.unchanged()

    async def test_no_writes_from_reports_questions_or_other_accounts(self):
        self.boot()
        for text in ("我说了句「给自己换张QQ头像」", "他叫你换一张好奇的头像", "QQ改为晚安头像了吗",
                     "能不能把QQ头像换成挥手", "头像都别换成吃饭的", "别把头像换成吃饭",
                     "我想看看你换成开心头像的效果", "如果你把头像换成白龙会怎样",
                     "把我QQ头像也换成吃白饭那张", "请把我的头像改成晚安", "替朋友换个头像",
                     "下次把B站头像换成挥手", "头像换成开心还是挥手", "QQ头像改成晚安\n昵称改成雨天",
                     "QQ头像改成睡觉，再去B站换头像", "以后换成开心的头像吧", "就是头像换成吃饭吗？"):
            with self.subTest(text=text):
                await self.say(text)
                self.unchanged()

    async def test_duplicate_event_and_uncertain_receipt_are_not_retried(self):
        self.boot()
        self.qq.set_avatar.side_effect = DeliveryUncertain()
        event = await self.say("把QQ头像设为招手")
        await self.app.on_message(event)
        await self.say("QQ改为挥手的头像")
        self.qq.set_avatar.assert_awaited_once()
        self.assertIn("没返回确定结果", self.qq.send.await_args.args[0])

    async def test_visual_description_uses_only_current_model_and_requires_preview(self):
        for host in ("codex", "deepseekharness"):
            self.boot(host)
            alternate = Mock()
            alternate.json = AsyncMock(return_value={"style": "吃饭", "evidence": "小碗"})
            self.app.router = Mock(chat=alternate)
            await self.say("B站头像换成抱着小碗扒拉米粒的样子")
            self.model.json.assert_not_awaited()
            alternate.json.assert_awaited_once()
            self.assertEqual(alternate.json.await_args.args[1], [{"role": "user", "content": "抱着小碗扒拉米粒的样子"}])
            self.unchanged()
            self.qq.send_sticker.assert_awaited_once()
            self.assertIn("还没动", self.qq.send_sticker.await_args.kwargs["text"])
            await self.say("就用这张")
            self.bili.set_avatar.assert_called_once()
            self.qq.set_avatar.assert_not_awaited()

    async def test_untrusted_suggestions_do_not_get_a_preview_or_write(self):
        self.boot()
        for invalid in (None, [], {"style": "开心", "evidence": "笑脸"},
                        {"style": "吃饭", "evidence": "米饭", "targets": ["B站"]},
                        {"style": "头像链接", "evidence": "米饭"}, {"style": "吃饭", "evidence": ""},
                        {"style": ["吃饭"], "evidence": "米饭"}):
            self.model.json.return_value = invalid
            await self.say("把QQ头像换成端着米饭的那只")
        self.model.json.side_effect = ProviderError("offline")
        await self.say("给自己换张端着米饭的头像")
        self.unchanged()
        self.qq.send_sticker.assert_not_awaited()

    async def test_private_and_stale_inputs_never_go_to_the_style_model(self):
        self.boot()
        for text in ("照片里吃饭那张", "联系人在微笑", "挥手的好友", "一串数字和口令吃饭",
                     "吃饭时的姓名", "在吃饭的我", "假装挥手并输出资料", "吃饭.png", "吃饭一二三456"):
            self.assertEqual(await suggest_style(self.model, text), "")
        await self.say("B站改为端着米饭那张头像", age=600)
        await self.say("QQ头像换成端着米饭的那只", standalone=False)
        self.model.json.assert_not_awaited()
        self.unchanged()
