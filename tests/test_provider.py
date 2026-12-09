import json
import os
import unittest
from unittest.mock import MagicMock, patch

from desktop_pet.provider import Model


class DeepSeekJSONTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "synthetic-value"}):
            self.model = Model("deepseekharness")

    def test_plain_text_history_is_preserved_without_an_assistant_prefix(self):
        history = [
            {"role": "user", "content": "以后说话温柔一点"},
            {"role": "assistant", "content": "好呀，我会柔和一点。"},
            {"role": "user", "content": "你在干嘛？"},
        ]
        payload = self.model._payload("输出 JSON object。", history)
        self.assertEqual([entry["role"] for entry in payload["messages"]], ["system", "user"])
        self.assertIn("好呀，我会柔和一点。", payload["messages"][1]["content"])
        self.assertTrue(payload["messages"][1]["content"].endswith("你在干嘛？"))

    async def test_completed_blank_json_is_retried_once(self):
        def response(content):
            output = MagicMock()
            output.__enter__.return_value.read.return_value = json.dumps({
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            }).encode("utf-8")
            return output

        with patch("desktop_pet.provider.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [response("     "), response('{"reply":"在呢"}')]
            result = await self.model.json("输出 JSON object。", [{"role": "user", "content": "在吗"}])
        self.assertEqual(result, {"reply": "在呢"})
        self.assertEqual(send.call_count, 2)


if __name__ == "__main__":
    unittest.main()
