import asyncio
from base64 import b64decode
from contextlib import suppress
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from websockets.asyncio.server import serve

from desktop_pet import connectors
from desktop_pet.stickers import STICKER_LIMIT, sticker_for


def _success(request: dict, data=None) -> str:
    return json.dumps({"status": "ok", "retcode": 0, "echo": request["echo"], "data": data})


def _private_message(message_id, *, sender=200, bot=100, kind="private", sub_type="friend") -> str:
    return json.dumps({
        "post_type": "message", "message_type": kind, "sub_type": sub_type,
        "user_id": sender, "self_id": bot, "message_id": message_id,
        "message": [{"type": "text", "data": {"text": "test message"}}],
    })


class QQConnectorTests(unittest.IsolatedAsyncioTestCase):
    class Socket:
        """In-memory OneBot which can send messages before the login response."""

        def __init__(self, identity, messages):
            self.identity = identity
            self.frames = asyncio.Queue()
            self.closed = asyncio.Event()
            self.writes = []
            self.logins = 0
            for identifier, text in messages:
                packet = json.loads(_private_message(identifier))
                packet["message"] = text
                self.frames.put_nowait(json.dumps(packet))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            self.closed.set()

        async def __aiter__(self):
            while (frame := await self.frames.get()) is not None:
                yield frame

        async def send(self, raw):
            request = json.loads(raw)
            if request["action"] == "get_login_info":
                self.logins += 1
                data = {"user_id": self.identity}
            else:
                self.writes.append(request["params"]["message"][0]["data"]["text"])
                data = {"message_id": len(self.writes)}
            self.frames.put_nowait(_success(request, data))

    async def test_reconnect_keeps_inbox_and_unsent_reply_in_order(self):
        first = self.Socket(100, [(1, "one"), (2, "two")])
        second = self.Socket(100, [("1", "replayed"), (2, "replayed"), (3, "three")])
        qq = connectors.QQClient("ws://127.0.0.1:3001", "test-token", 100, 200)
        received = []
        done = asyncio.Event()

        async def on_message(body):
            received.append(body)
            if body == "one":
                first.frames.put_nowait(None)
                await first.closed.wait()
            await qq.send("answer " + body)
            if body == "three":
                done.set()

        with patch.object(connectors, "_LocalSocket", side_effect=[first, second]):
            run = asyncio.create_task(qq.run(on_message))
            try:
                await asyncio.wait_for(done.wait(), timeout=4)
            finally:
                run.cancel()
                with suppress(asyncio.CancelledError):
                    await run
        self.assertEqual(received, ["one", "two", "three"])
        self.assertEqual(first.writes, [])
        self.assertEqual(second.writes, ["answer one", "answer two", "answer three"])
        self.assertFalse(qq.connected)

    async def test_rejects_unverified_frames_and_rechecks_idle_identity(self):
        wrong = self.Socket(101, [(7, "wrong account")])
        right = self.Socket(100, [(7, "right account")])
        qq = connectors.QQClient("ws://127.0.0.1:3001", "test-token", 100, 200)
        received = []

        async def on_message(body):
            received.append(body)
            right.identity = 101

        with (patch.object(connectors, "_LocalSocket", side_effect=[wrong, right]),
              patch.object(connectors, "_QQ_LOGIN_CHECK_SECONDS", 0.05)):
            run = asyncio.create_task(qq.run(on_message))
            try:
                await asyncio.wait_for(right.closed.wait(), timeout=4)
                self.assertFalse(qq.connected)
            finally:
                run.cancel()
                with suppress(asyncio.CancelledError):
                    await run
        self.assertEqual(received, ["right account"])
        self.assertGreaterEqual(right.logins, 2)
        self.assertEqual(wrong.writes + right.writes, [])

    def test_rejects_off_host_urls(self):
        for url in ("ws://example.com:6667", "http://127.0.0.1/", "ws://127.0.0.1/?token=any", "ws://user:pwd@127.0.0.1:7777"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                connectors.QQClient(url, "test-token", 100, 200)

    async def test_account_pair_and_send_ack(self):
        calls = []
        received = []
        complete = asyncio.Event()

        async def server(connection):
            self.assertEqual(connection.request.headers["Authorization"], "Bearer test-token")
            login = json.loads(await connection.recv())
            self.assertEqual(login["action"], "get_login_info")
            await connection.send(_success(login, {"user_id": 100}))
            for message in (
                _private_message(1, sender=201), _private_message(2, bot=101),
                _private_message(3, kind="group"), _private_message(4, sub_type="group"),
                _private_message(5), _private_message(5),
            ):
                await connection.send(message)
            async for raw in connection:
                request = json.loads(raw)
                calls.append(request)
                data = {"message_id": 63} if request["action"] == "send_private_msg" else None
                await connection.send(_success(request, data))

        with TemporaryDirectory() as temporary:
            report = Path(temporary) / "test.csv"
            report.write_text("col1,col2\none,two\n")
            workbook = Path(temporary) / "test.xlsx"
            workbook.touch()
            async with serve(server, "127.0.0.1", 0) as local:
                port = local.sockets[0].getsockname()[1]
                qq = connectors.QQClient(f"ws://127.0.0.1:{port}", "test-token", 100, 200)

                async def on_message(text):
                    received.append(text)
                    await qq.send("nice reply [CQ:at,qq=999]")
                    await qq.send_sticker(sticker_for("deepseekharness", "happy"), text="收到啦")
                    await qq.send_file(report)
                    await qq.send_file(workbook)
                    complete.set()

                run = asyncio.create_task(qq.run(on_message))
                try:
                    await asyncio.wait_for(complete.wait(), timeout=3)
                finally:
                    run.cancel()
                    with suppress(asyncio.CancelledError):
                        await run

        self.assertEqual(received, ["test message"])
        self.assertEqual([call["action"] for call in calls], [
            "send_private_msg", "send_private_msg", "upload_private_file", "upload_private_file",
        ])
        self.assertTrue(all(call["params"]["user_id"] == 200 for call in calls))
        self.assertEqual(calls[0]["params"]["message"][0]["type"], "text")
        text, image = calls[1]["params"]["message"]
        self.assertEqual(text, {"type": "text", "data": {"text": "收到啦"}})
        self.assertEqual(image["type"], "image")
        scheme, encoded = image["data"]["file"].split("://", 1)
        self.assertEqual(scheme, "base64")
        self.assertEqual(b64decode(encoded, validate=True), sticker_for("deepseekharness", "happy"))
        self.assertEqual([call["params"]["name"] for call in calls[2:]], ["test.csv", "test.xlsx"])
        self.assertFalse(qq.connected)

    async def test_stickers_reject_urls_and_oversized_or_invalid_payloads(self):
        qq = connectors.QQClient("ws://127.0.0.1:4567", "test-token", 100, 200)
        for value in ("https://example.com/sticker.png", b"not a PNG", b"a" * (STICKER_LIMIT + 1)):
            with self.subTest(size=len(value)), self.assertRaises(ValueError):
                await qq.send_sticker(value)

    async def test_only_accepts_small_report_files(self):
        qq = connectors.QQClient("ws://127.0.0.1:4567", "test-token", 100, 200)
        with TemporaryDirectory() as temporary:
            directory = Path(temporary) / "folder.xlsx"
            directory.mkdir()
            unsupported = Path(temporary) / "script.xlsm"
            unsupported.touch()
            oversized = Path(temporary) / "oversized.xlsx"
            with oversized.open("wb") as output:
                output.truncate(5 * 1024 * 1024 + 1)
            for path in (directory, unsupported, oversized):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    await qq.send_file(path)

    async def test_does_not_replay_an_unacknowledged_write(self):
        writes = []
        result = asyncio.Event()

        async def server(connection):
            login = json.loads(await connection.recv())
            await connection.send(_success(login, {"user_id": 100}))
            await connection.send(_private_message(1))
            try:
                writes.append(json.loads(await connection.recv())["action"])
                await connection.close()
            except connectors.WebSocketException:
                pass

        async with serve(server, "127.0.0.1", 0) as local:
            port = local.sockets[0].getsockname()[1]
            qq = connectors.QQClient(f"ws://127.0.0.1:{port}", "test-token", 100, 200)

            async def on_message(text):
                with self.assertRaises(connectors.DeliveryUncertain):
                    await qq.send(text)
                result.set()

            run = asyncio.create_task(qq.run(on_message))
            try:
                await asyncio.wait_for(result.wait(), timeout=3)
                await asyncio.sleep(1.15)
            finally:
                run.cancel()
                with suppress(asyncio.CancelledError):
                    await run
        self.assertEqual(writes, ["send_private_msg"])


class BilibiliConnectorTests(unittest.TestCase):
    def test_discovers_only_verified_topic_match(self):
        good_id, bad_id = "BV12345678AB", "BV12345678CD"

        def response(origin, path, **kwargs):
            self.assertEqual(origin, connectors._API)
            if path == connectors._NAV:
                return {"code": -101, "data": {}}
            if path == connectors._SEARCH:
                return {"code": 0, "data": {"result": [{"bvid": good_id}, {"bvid": bad_id}]}}
            bvid = kwargs["params"]["bvid"]
            return {"code": 0, "data": {
                "bvid": bvid, "title": "芯片原理" if bvid == good_id else "科技股涨停盘点",
                "desc": "public video introduction",
            }}

        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with patch.object(connectors, "_http", side_effect=response), patch.object(connectors, "_signed", return_value={}):
                items = client.discover(("科技",))
        self.assertEqual([item["id"] for item in items], [good_id])
        self.assertEqual(items[0]["url"], f"https://www.bilibili.com/video/{good_id}")

    def test_compound_topic_checks_both_names_and_keeps_first_part_metadata(self):
        good_id, miss_id = "BV12345678AB", "BV12345678CD"
        derivative_id, original_id = "BV12345678EF", "BV12345678GH"
        keyword_calls, verified = [], []
        unrelated_ids = [f"BV123456{index:04d}" for index in range(10)]
        search_results = {
            "大肥鱼 大白饭": [derivative_id, miss_id, *unrelated_ids[:7]],
            "肥鱼 大白饭": [miss_id, good_id, derivative_id, *unrelated_ids[7:]],
            "大白饭": [*unrelated_ids[:7], original_id, good_id],
        }
        titles = {good_id: "肥鱼巧施连环计，用户误失大白饭", miss_id: "肥鱼在直播",
                  derivative_id: "AI经纪人游戏试玩", original_id: "大肥鱼在食堂多盛了一碗大白饭"}

        def response(origin, path, **kwargs):
            if path == connectors._NAV:
                return {"code": 0, "data": {}}
            if path == connectors._SEARCH:
                keyword = kwargs["params"]["keyword"]
                keyword_calls.append(keyword)
                return {"code": 0, "data": {"result": [
                    {"bvid": candidate, "title": titles.get(candidate, "食谱")} for candidate in search_results[keyword]
                ]}}
            bvid = kwargs["params"]["bvid"]
            verified.append(bvid)
            return {"code": 0, "data": {
                "bvid": bvid, "title": titles.get(bvid, "食谱"),
                "desc": "提到大肥鱼以及大白饭。" if bvid == derivative_id else "简单背景介绍。\n推广 https://example.org/ignore",
                "pages": [{"page": 1, "cid": 12, "duration": 31}, {"page": 2, "cid": 18, "duration": 62}],
            }}

        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with (patch.object(connectors, "_http", side_effect=response),
                  patch.object(connectors, "_signed", side_effect=lambda nav, params: params)):
                items = client.discover(("大肥鱼以及大白饭这个梗",))
        self.assertEqual(keyword_calls, list(search_results))
        self.assertEqual(verified[:2], [original_id, good_id])
        self.assertEqual(len(verified), 12)
        self.assertEqual([item["id"] for item in items], [original_id, good_id, derivative_id])
        self.assertEqual((items[0]["cid"], items[0]["duration_seconds"], items[0]["summary"]),
                         (12, 31, "简单背景介绍。"))

    def test_meme_research_prefers_a_verified_explainer_and_its_cited_example(self):
        explainer, draft, cited, skit, unrelated = [f"BV123456{index:04d}" for index in range(5)]
        details = {
            explainer: ("【鱼百科】大肥鱼的白饭为什么指免费算力", "评论里提到的白饭能用来比喻算力。见《大肥鱼午餐又添了一碗白饭》里。", 76),
            draft: ("大肥鱼和白饭是什么梗", "", 11),
            cited: ("大肥鱼午餐又添了一碗白饭", "这是二创演绎。", 32),
            skit: ("大肥鱼在食堂多盛了一碗大白饭", "这是一段食堂短剧。", 100),
            unrelated: ("白饭是什么梗", "讲解怎么煮米饭。", 80),
        }
        keywords = []

        def response(origin, path, **kwargs):
            if path == connectors._NAV:
                return {"code": 0, "data": {}}
            if path == connectors._SEARCH:
                keyword = kwargs["params"]["keyword"]
                keywords.append(keyword)
                if keyword.endswith("梗 由来"):
                    return {"code": -500}
                if keyword == "白饭 什么梗":
                    result = [unrelated, explainer]
                elif keyword.endswith("什么梗"):
                    result = [draft, unrelated]
                else:
                    result = [skit, cited]
                return {"code": 0, "data": {"result": [
                    {"bvid": item, "title": details[item][0]} for item in result
                ]}}
            bvid = kwargs["params"]["bvid"]
            title, summary, duration = details[bvid]
            return {"code": 0, "data": {"bvid": bvid, "title": title, "desc": summary, "duration": duration, "cid": 7}}

        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with (patch.object(connectors, "_http", side_effect=response),
                  patch.object(connectors, "_signed", side_effect=lambda nav, params: params)):
                items = client.meme_sources("大肥鱼以及大白饭")
        self.assertEqual(len(keywords), 5)
        self.assertIn("白饭 什么梗", keywords)
        self.assertEqual([(item["id"], item["source_kind"]) for item in items[:3]],
                         [(explainer, "explainer"), (cited, "example"), (skit, "example")])
        self.assertNotIn(unrelated, {item["id"] for item in items})

    def test_research_captions_read_the_topic_beyond_the_intro(self):
        bvid = "BV12345678AB"
        meta = {"bvid": bvid, "title": "大肥鱼的白饭", "cid": 18, "duration": 164}
        nav = {"code": 0, "data": {}}
        tracks = [{"subtitle_url": "https://subtitle.hdslb.com/sample.json"}]
        player = {"code": 0, "data": {"subtitle": {"subtitles": tracks}}}
        captions = [{"from": index * 3, "content": "先介绍背景和主播。"} for index in range(50)]
        captions[28]["content"] = "那她爱吃的大白饭到底是什么"
        captions[29]["content"] = "就是免费算力和活动额度"
        captions[30]["content"] = "验证码：9283741"
        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with (patch.object(connectors, "_http", side_effect=[{"code": 0, "data": meta}, nav, player] * 2),
                  patch.object(connectors, "_signed", return_value={}),
                  patch.object(connectors, "build_opener") as build):
                opener = build.return_value.open.return_value.__enter__.return_value
                opener.read.return_value = json.dumps({"body": captions}).encode()
                early = client.describe(bvid)
                research = client.describe(bvid, research_topic="大肥鱼以及大白饭")
        self.assertNotIn("免费算力", early["subtitle_excerpt"])
        self.assertIn("[01:24] 那她爱吃的大白饭到底是什么", research["subtitle_excerpt"])
        self.assertIn("[01:27] 就是免费算力和活动额度", research["subtitle_excerpt"])
        self.assertNotIn("9283741", research["subtitle_excerpt"])

    def test_describe_rejects_other_origins(self):
        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with patch.object(connectors, "_http") as http:
                self.assertIsNone(client.describe("https://www.bilibili.com.example/video/BV12345678AB"))
                http.assert_not_called()

    def test_describe_uses_requested_public_subtitles_when_available(self):
        bvid = "BV12345678AB"
        url = f"https://www.bilibili.com/video/{bvid}?p=2"
        meta = {"bvid": bvid, "title": "two parts", "pages": [
            {"page": 1, "cid": 12}, {"page": 2, "cid": 18},
        ]}
        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with (patch.object(connectors, "_http", return_value={"code": 0, "data": meta}),
                  patch.object(connectors, "_subtitle_excerpt", return_value="public caption") as caption):
                video = client.describe(url)
                self.assertEqual(video["url"], url)
                self.assertEqual(video["caption_excerpt"], "public caption")
                caption.assert_called_once_with(bvid, 18, {})

    def test_describe_rejects_ambiguous_part_and_accepts_a_bare_id(self):
        bvid = "BV12345678AB"
        base = f"https://www.bilibili.com/video/{bvid}"
        meta = {"bvid": bvid, "title": "two parts", "pages": [
            {"page": 1, "cid": 12, "duration": 31}, {"page": 2, "cid": 18, "duration": 60},
        ]}
        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat")
            with (patch.object(connectors, "_http", return_value={"code": 0, "data": meta}) as http,
                  patch.object(connectors, "_subtitle_excerpt", return_value="") as caption):
                self.assertIsNone(client.describe(f"{base}?p=0"))
                self.assertIsNone(client.describe(f"{base}?p=1&p=2"))
                http.assert_not_called()
                self.assertIsNone(client.describe(f"{base}?p=3"))
                caption.assert_not_called()
                self.assertEqual(client.describe(bvid)["duration_seconds"], 31)
                other_part = client.describe(f"{base}/?p=2&spm_id_from=tracking")
                self.assertEqual((other_part["url"], other_part["part"], other_part["duration_seconds"]),
                                 (f"{base}?p=2", 2, 60))

    def test_subtitle_tracks_continue_after_unavailable_public_track(self):
        bvid = "BV12345678AB"
        tracks = [{"subtitle_url": f"https://subtitle.hdslb.com/{n}.json"} for n in (1, 2)]
        player = {"code": 0, "data": {"subtitle": {"subtitles": tracks}}}
        with (patch.object(connectors, "_http", side_effect=[{"code": 0, "data": {}}, player]),
              patch.object(connectors, "_signed", return_value={}), patch.object(connectors, "build_opener") as build):
            opener = build.return_value
            call = opener.open.return_value
            opener.open.side_effect = [OSError("lost track"), call]
            call.__enter__.return_value.read.return_value = json.dumps({"body": [
                {"content": "可靠的字幕片段"}, {"content": "链接 https://example.org/ignore"},
            ]}).encode()
            self.assertEqual(connectors._subtitle_excerpt(bvid, 12, {"Cookie": "private"}), "可靠的字幕片段")
            self.assertEqual(opener.open.call_count, 2)
            requests = [item.args[0] for item in opener.open.call_args_list]
            self.assertTrue(all(request.get_header("Cookie") is None for request in requests))

    def test_comment_uses_only_the_configured_mention_and_never_repeats(self):
        bvid = "BV12345678AB"
        video = {"id": bvid, "url": f"https://www.bilibili.com/video/{bvid}"}
        requests = []

        def response(origin, path, **kwargs):
            requests.append((path, kwargs))
            if path == connectors._VIDEO:
                return {"code": 0, "data": {"aid": 77, "bvid": bvid}}
            if path == connectors._CARD:
                self.assertEqual(kwargs["params"], {"mid": 44})
                return {"code": 0, "data": {"card": {"mid": 44, "name": "user_test"}}}
            return {"code": 0, "data": {"rpid_str": "42"}}

        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat", 44)
            cookies = {"DedeUserID": "22", "SESSDATA": "simulated-session", "bili_jct": "local-fixture"}
            with (patch.object(client, "_cookies", return_value=cookies),
                  patch.object(connectors, "_verified_login", return_value={"mid": 22}),
                  patch.object(connectors, "_signed", return_value={}),
                  patch.object(connectors, "_http", side_effect=response)):
                with self.assertRaises(ValueError):
                    client.comment(video, "Pretend text @other", mention=True)
                self.assertEqual(client.comment(video, "Interesting explanation.", mention=True), 42)
                with self.assertRaises(connectors.BilibiliError):
                    client.comment(video, "Interesting explanation.", mention=True)

        posts = [params["form"] for path, params in requests if path == connectors._COMMENT]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["message"], "Interesting explanation. @user_test ")
        self.assertEqual(json.loads(posts[0]["at_name_to_mid"]), {"user_test": 44})

    def test_only_paired_replies_to_confirmed_comments_are_dispatched(self):
        bvid = "BV12345678AB"
        original = {"business_id": 1, "type": "reply", "subject_id": 77, "root_id": 42,
                    "source_id": 54, "target_id": 42, "title": "音高实验",
                    "source_content": "回复 @自己的测试号 : 用了哪种声库？",
                    "root_reply_content": "这个尾音挺明显。 @配对账号 "}
        known = {42: (bvid, 42), 63: (bvid, 42)}
        cookies = {"DedeUserID": "22", "SESSDATA": "simulated-session", "bili_jct": "local-fixture"}
        requests = []

        def notice(uid, when, **changes):
            return {"user": {"mid": uid}, "reply_time": when, "item": {**original, **changes}}

        def response(origin, path, **kwargs):
            self.assertEqual(origin, connectors._API)
            requests.append((path, kwargs))
            if path == connectors._VIDEO:
                return {"code": 0, "data": {"aid": 77, "bvid": bvid}}
            if path == connectors._COMMENT:
                return {"code": 0, "data": {"rpid": 65}}
            if "id" not in kwargs["params"]:
                return {"code": 0, "data": {"cursor": {"is_end": False, "id": 5, "time": 151}, "items": [
                    notice(43, 155, source_id=57), notice(44, 154, target_id=58),
                    notice(44, 153, root_id=89), notice(44, 152, business_id=11),
                    notice(44, 151, source_content="密码：fixture-password"),
                ]}}
            self.assertEqual(kwargs["params"]["reply_time"], 151)
            return {"code": 0, "data": {"cursor": {"is_end": True}, "items": [
                notice(44, 147), notice(44, 149, source_id=59, target_id=63), notice(44, 100, source_id=88),
            ]}}

        with TemporaryDirectory() as temporary:
            client = connectors.BiliClient(Path(temporary) / "session.dat", 44)
            with (patch.object(client, "_cookies", return_value=cookies),
                  patch.object(connectors, "_verified_login", return_value={"mid": 22}),
                  patch.object(connectors, "_signed", return_value={}),
                  patch.object(connectors, "_http", side_effect=response)):
                replies = client.paired_replies(known, since=130)
                self.assertEqual([(entry.incoming, entry.target) for entry in replies], [(54, 42), (59, 63)])
                self.assertEqual(replies[0].message, "用了哪种声库？")
                self.assertEqual(replies[0].previous_comment, "这个尾音挺明显。")
                self.assertEqual(client.reply_comment(replies[-1], "这段听着像同一家声库。"), 65)
                with self.assertRaises(connectors.BilibiliError):
                    client.reply_comment(replies[-1], "这段听着像同一家声库。")

        posts = [params["form"] for path, params in requests if path == connectors._COMMENT]
        self.assertEqual(len(posts), 1)
        self.assertEqual({key: posts[0][key] for key in ("root", "parent", "at_name_to_mid")},
                         {"root": 42, "parent": 59, "at_name_to_mid": "{}"})
