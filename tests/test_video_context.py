from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from desktop_pet.video_context import VideoContext


def _video(index):
    bvid = f"BV{index:010d}"
    return {"id": bvid, "title": f"作品 {index}", "summary": "公开简介", "kind": "video",
            "url": f"https://www.bilibili.com/video/{bvid}"}


class VideoContextTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "state.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.context = VideoContext(self.db)
        self.works = [_video(i) for i in range(1, 5)]
        self.context.remember(self.works)

    def test_qq_followups_resolve_in_reply_order_and_survive_restart(self):
        reopened = sqlite3.connect(self.path)
        self.addCleanup(reopened.close)
        context = VideoContext(reopened)
        for incoming, kind, index in (
            ("第二条讲了什么", "read", 2),
            ("刚才第三条的链接发我", "recall", 3),
            ("第2个视频", "recall", 2),
            ("再发一下第一条", "recall", 1),
            ("帮我看看第４条吧", "read", 4),
            ("[3] 的链接呢？", "recall", 3),
        ):
            with self.subTest(incoming=incoming):
                target = self.works[index - 1]
                self.assertEqual(context.resolve(incoming), {
                    "kind": kind, "value": target["url"], "evidence": incoming,
                })
                self.assertEqual(context.get(target["url"]), target)
        self.assertEqual(context.items(), self.works)

    def test_multiple_references_resolve_only_for_explicit_comparisons(self):
        for text, selected in (
            ("把第一条和第二条对比一下", [1, 2]),
            ("第4和第2条有什么区别？", [4, 2]),
            ("比较第1、2、3条", [1, 2, 3]),
            ("刚才这几个视频有什么不同？", [1, 2, 3, 4]),
            ("前两条有什么区别", [1, 2]),
            ("【2】与【3】的说法矛盾吗？", [2, 3]),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.context.comparison(text), [self.works[n - 1] for n in selected])
                self.assertIsNone(self.context.resolve(text))
        for text in ("第一条和第二条", "比较第1条和第8条", "第二条和第二条有区别吗", "哪一个更好",
                     "对比一下上次发的两组任务", "第一条新闻和第二条新闻哪里不同",
                     "比较一下第一章和第二章", "第一题讲了什么"):
            self.assertEqual(self.context.comparison(text), [])
            self.assertIsNone(self.context.resolve(text))

    def test_ignore_unrelated_commands_and_out_of_range_numbers(self):
        for incoming in ("取消第2条提醒", "删除第三条记忆", "解释一下第2条规则", "再发一下第一条新闻",
                         "为什么第三条消息没发给我", "别再发我第二条", "第7条讲了什么", "1",
                         "今天我看了第一条", "第三条的链接发我 https://example.invalid",
                         "第二条评论是什么", "我昨天看完了第一部电影"):
            with self.subTest(text=incoming):
                self.assertIsNone(self.context.resolve(incoming))
        self.context.remember([self.works[1]])
        self.assertIsNone(self.context.resolve("第二条"))
        self.assertEqual(self.context.resolve("第一条")["value"], self.works[1]["url"])

    def test_invalid_links_do_not_shift_reference_numbers_and_secrets_are_removed(self):
        sensitive = {**self.works[0], "summary": "口味调查，密码是 very-private",
                     "subtitle_excerpt": "账号提供了邮箱 example@invalid.test",
                     "speech_excerpt": "密码：private-token", "owner": "not for the prompt"}
        external = {**self.works[1], "url": "https://example.org/BV0000000002"}
        part = {**self.works[2], "part": 2, "part_title": "第二集", "speech_excerpt": "这里是第二集",
                "url": self.works[2]["url"] + "?p=2"}
        self.context.remember([sensitive, external, part])
        self.assertEqual(self.context.get(part["url"]), part)
        self.assertIsNone(self.context.get(external["url"]))
        self.assertIsNone(self.context.resolve("第二条讲了什么"))
        self.assertEqual(self.context.resolve("第三条讲了什么")["value"], part["url"])
        self.assertEqual(self.context.comparison("第一条和第二条比较一下"), [])
        payloads = str(self.db.execute("SELECT work FROM video_reference").fetchall())
        for fragment in ("very-private", "example@invalid.test", "private-token", "not for the prompt", "example.org"):
            self.assertNotIn(fragment, payloads)

    def test_invalid_or_corrupt_records_are_never_resolved(self):
        with self.db:
            self.db.execute("UPDATE video_reference SET work='bad json' WHERE position=2")
        self.assertIsNone(self.context.resolve("第二条"))
        self.assertEqual(self.context.resolve("第三条")["value"], self.works[2]["url"])
        self.assertEqual(self.context.comparison("第二条与第三条对比"), [])
        self.context.remember([])
        self.assertEqual(self.context.items(), [])
        self.assertIsNone(self.context.resolve("第一条"))


if __name__ == "__main__":
    unittest.main()
