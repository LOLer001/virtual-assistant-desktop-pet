import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from desktop_pet import settings
from desktop_pet.provider import Model, ProviderError, TransientProviderError


class WindowProviderTests(unittest.TestCase):
    def test_window_models_use_their_own_saved_key_and_background_route(self):
        for host, model, effort in (("codex", "gpt-5.2", "medium"),
                                    ("deepseekharness", "deepseek-flash", "off")):
            with (TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True),
                  patch("desktop_pet.settings.load_secrets", return_value={
                      "OPENAI_API_KEY": "synthetic-open", "DEEPSEEK_API_KEY": "synthetic-deep"}),
                  patch("desktop_pet.model_routes.saved_status", return_value={
                      "mode": "auto", "verified": True, "background": {"model": model, "effort": effort}})):
                home = Path(folder) / host
                home.mkdir()
                settings.write_json(home / "settings.json", settings.initial_settings(host))
                client = Model.for_window(home, host)
                self.assertEqual(client._key, "synthetic-open" if host == "codex" else "synthetic-deep")
                self.assertEqual((client.name, client.effort), (model, effort))
                self.assertNotIn(settings.PROVIDER_KEYS[host], os.environ)
                self.assertLessEqual(client._timeout, 10)
                data = client._payload("只返回JSON", [{"role": "user", "content": "材料"}])
                self.assertNotIn("tools", data)
                if host == "codex":
                    self.assertFalse(data["store"])
                    self.assertEqual(len(data["input"]), 1)
                else:
                    self.assertEqual(data["thinking"]["type"], "disabled")
                with self.assertRaises(ProviderError):
                    Model.for_window(home, "codex" if host != "codex" else "deepseekharness")

    def test_no_key_crossover_or_provider_request_when_one_host_is_missing(self):
        with (TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True),
              patch("desktop_pet.settings.load_secrets", return_value={"DEEPSEEK_API_KEY": "fictional"}),
              patch("desktop_pet.provider.build_opener") as opener):
            home = Path(folder) / "codex"
            home.mkdir()
            settings.write_json(home / "settings.json", settings.initial_settings("codex"))
            with self.assertRaises(ProviderError):
                Model.for_window(home, "codex")
            opener.assert_not_called()


class DeepSeekJSONTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "synthetic-value"}):
            self.model = Model("deepseekharness")

    def test_transport_failure_can_be_distinguished_from_bad_credentials(self):
        from urllib.error import HTTPError
        with patch("desktop_pet.provider.build_opener") as patched:
            send = patched.return_value.open
            send.side_effect = TimeoutError("private details")
            with self.assertRaises(TransientProviderError) as slow:
                self.model._request("{}", [])
            self.assertNotIn("private details", str(slow.exception))
            send.side_effect = HTTPError("local", 401, "rejected", {}, None)
            with self.assertRaises(ProviderError) as denied:
                self.model._request("{}", [])
            self.assertNotIsInstance(denied.exception, TransientProviderError)
            self.assertEqual(send.call_count, 2)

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
