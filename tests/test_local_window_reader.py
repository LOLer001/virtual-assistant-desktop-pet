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
