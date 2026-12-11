import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from desktop_pet import local_window_reader as reader


class LocalWindowReaderTests(unittest.TestCase):
    def test_chat_rows_take_priority_over_a_noisy_screenshot(self):
        image = b"\x89PNG\r\n\x1a\n123"
        rows = [{"位置": "当前账号（右侧）", "文字": "这车晚点了"}, {"位置": "对方（左侧）", "文字": "还没发车"}]

        content, visible = reader._material("微信", rows, image)

        self.assertEqual([item["type"] for item in content], ["text"])
        self.assertEqual(visible, ["这车晚点了", "还没发车"])
        self.assertEqual(json.loads(content[0]["text"])["可见正文"], rows)
        visual_only, _ = reader._material("图表", [], image)
        self.assertEqual([item["type"] for item in visual_only], ["text", "image_url"])

    @unittest.skipUnless(os.name == "nt", "reader uses Windows-owned loopback")
    def test_request_requires_the_foreground_and_owned_listener(self):
        model = reader.LocalWindowReader(Path("unused.json"))
        rows = [{"位置": "左侧", "文字": "列车晚点了"}]
        server = SimpleNamespace(process=SimpleNamespace(pid=4321), port=1000)
        with (patch.object(model, "_start", return_value=server),
              patch.object(reader, "_owns_listener", return_value=False),
              patch.object(reader, "_http") as request):
            self.assertEqual(model.react("微信", rows, None, lambda: True), "")
            self.assertEqual(model.react("微信", rows, None, Mock(side_effect=(True, False))), "")
            request.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "reader uses Windows-owned loopback")
    def test_reaction_needs_specific_evidence(self):
        model = reader.LocalWindowReader(Path("unused.json"))
        rows = [{"位置": "左侧", "文字": "列车晚点了"}]
        server = SimpleNamespace(process=SimpleNamespace(pid=4321), port=1000)

        def response(evidence: str, reply: str) -> bytes:
            return json.dumps({"choices": [{"message": {
                "content": json.dumps({"evidence": evidence, "reply": reply}),
            }}]}).encode()

        outputs = [
            response("晚点", "啊，画面很有意思。"),
            response("下雨", "下雨了，没想到这个天气。"),
            response("晚点", "听起来列车晚点后，你们又得算一遍到站时间。"),
        ]
        with (patch.object(model, "_start", return_value=server),
              patch.object(reader, "_owns_listener", return_value=True),
              patch.object(reader, "_http", side_effect=outputs)):
            self.assertEqual(model.react("微信", rows, None, lambda: True), "")
            self.assertEqual(model.react("微信", rows, None, lambda: True), "")
            self.assertEqual(model.react("微信", rows, None, lambda: True),
                             "听起来列车晚点后，你们又得算一遍到站时间。")

    @unittest.skipUnless(os.name == "nt", "reader uses Windows-owned loopback")
    def test_video_description_uses_only_the_supplied_storyboard(self):
        model = reader.LocalWindowReader(Path("unused.json"))
        model._can_view_image = True
        server = SimpleNamespace(process=SimpleNamespace(pid=4321), port=1000)
        response = json.dumps({"choices": [{"message": {"content": json.dumps({
            "evidence": "蓝色建筑", "reply": "蓝色建筑位在分镜的右侧，旁边有一段浅色道路。",
        })}}]}).encode()
        image = b"\xff\xd8\xff" + b"storyboard"
        with (patch.object(model, "_start", return_value=server),
              patch.object(reader, "_owns_listener", return_value=True),
              patch.object(reader, "_http", return_value=response) as request):
            self.assertEqual(model.describe_video(image, (3, 18, 42)),
                             "蓝色建筑位在分镜的右侧，旁边有一段浅色道路。")
        payload = json.loads(request.call_args.args[3])
        self.assertEqual(payload["messages"][0]["content"], reader._VIDEO_INSTRUCTIONS)
        content = payload["messages"][1]["content"]
        self.assertEqual(json.loads(content[0]["text"])["分镜取样秒数"], [3, 18, 42])
        self.assertEqual(content[1]["type"], "image_url")

    @unittest.skipUnless(os.name == "nt", "reader uses Windows-owned loopback")
    def test_video_description_rejects_invalid_or_generic_material(self):
        model = reader.LocalWindowReader(Path("unused.json"))
        with patch.object(model, "_start") as start:
            self.assertEqual(model.describe_video(b"not-an-image", (3,)), "")
            self.assertEqual(model.describe_video(b"\xff\xd8\xffx", (4, 3)), "")
            start.assert_not_called()

        model._can_view_image = True
        server = SimpleNamespace(process=SimpleNamespace(pid=4321), port=1000)
        generic = json.dumps({"choices": [{"message": {"content": json.dumps({
            "evidence": "画面", "reply": "画面里有一些内容。",
        })}}]}).encode()
        textual = json.dumps({"choices": [{"message": {"content": json.dumps({
            "evidence": "白色文字", "reply": "白色文字显示在画面中央。",
        })}}]}).encode()
        with (patch.object(model, "_start", return_value=server),
              patch.object(reader, "_owns_listener", return_value=True),
              patch.object(reader, "_http", side_effect=(generic, textual))):
            self.assertEqual(model.describe_video(b"\xff\xd8\xffx", (3,)), "")
            self.assertEqual(model.describe_video(b"\xff\xd8\xffx", (3,)), "")
