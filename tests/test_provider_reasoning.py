"""Offline coverage for both providers' reasoning and discovery protocols."""

from http.client import IncompleteRead
from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from desktop_pet.provider import Model, ProviderError


class ReasoningProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "synthetic-ds", "OPENAI_API_KEY": "synthetic-oa",
        }))
        self.opener = self.enterContext(patch("desktop_pet.provider.build_opener"))
        self.send = self.opener.return_value.open

    def test_effort_is_opt_in(self):
        ds = Model("deepseekharness")
        self.assertIsNone(ds.effort)
        self.assertEqual(ds._payload("JSON", [])["thinking"], {"type": "disabled"})
        self.assertEqual(Model("codex")._payload("JSON", [])["reasoning"], {"effort": "low"})
        self.assertNotIn("reasoning", Model("codex", "gpt-4.1")._payload("JSON", []))
        for effort in ("bad", "", 1):
            with self.assertRaises(ProviderError):
                Model("deepseekharness", effort=effort)
        self.send.assert_not_called()

    def test_deepseek_current_and_newer_versions(self):
        for name in ("deepseek-v4-pro", "deepseek-v99-pro", "deepseek-flash"):
            for effort in ("low", "high", "max"):
                with self.subTest(model=name, level=effort):
                    model = Model("deepseekharness", name, effort=effort)
                    request = model._payload("JSON", [])
                    self.assertEqual(model.effort, effort)
                    self.assertEqual(request["thinking"], {"type": "enabled"})
                    self.assertEqual(request["reasoning_effort"], effort)
                    self.assertNotIn("reasoning", request)
                    self.assertGreaterEqual(request["max_tokens"], 8192)
            disabled = Model("deepseekharness", name, effort="off")._payload("JSON", [])
            self.assertEqual(disabled["thinking"], {"type": "disabled"})
            self.assertNotIn("reasoning_effort", disabled)
            self.assertEqual(disabled["max_tokens"], 1800)

    def test_responses_effort_has_its_own_wire_format(self):
        for effort in ("low", "medium", "high", "xhigh", "max", "off"):
            with self.subTest(level=effort):
                request = Model("codex", "gpt-6.3-astra", effort=effort)._payload("JSON", [])
                self.assertEqual(request["reasoning"], {"effort": "none" if effort == "off" else effort})
                self.assertIs(request["store"], False)
                self.assertNotIn("thinking", request)
                self.assertNotIn("reasoning_effort", request)
                self.assertNotIn("max_tokens", request)
                if effort != "off":
                    self.assertGreaterEqual(request["max_output_tokens"], 8192)

    def test_flagship_shares_model_id_but_reserves_more_budget_at_max(self):
        response = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": '{"ok":true}'},
        ]}]}
        model_id = "gpt-6.3-astra"
        previous_tokens = previous_timeout = 0
        for effort in ("medium", "xhigh", "max"):
            self.send.return_value = BytesIO(json.dumps(response).encode())
            model = Model("codex", model_id, effort=effort)
            self.assertEqual(model._request("JSON", []), {"ok": True})
            actual = json.loads(self.send.call_args.args[0].data)
            self.assertEqual(actual["model"], model_id)
            self.assertEqual(actual["reasoning"]["effort"], effort)
            self.assertGreater(actual["max_output_tokens"], previous_tokens)
            self.assertGreater(self.send.call_args.kwargs["timeout"], previous_timeout)
            previous_tokens = actual["max_output_tokens"]
            previous_timeout = self.send.call_args.kwargs["timeout"]
        self.assertGreaterEqual(previous_tokens, 25000)
        self.assertGreaterEqual(previous_timeout, 120)

    def test_response_text_excludes_reasoning_records(self):
        text = '{"reply":"OK"}'
        for host, response in (
            ("deepseekharness", {"choices": [{"finish_reason": "stop", "message": {
                "reasoning_content": "private-marker", "content": text,
            }}]}),
            ("codex", {"status": "completed", "output": [
                {"type": "reasoning", "content": [{"type": "output_text", "text": "private-marker"}]},
                {"type": "message", "content": [{"type": "output_text", "text": text}]},
            ]}),
        ):
            with self.subTest(host=host):
                self.send.return_value = BytesIO(json.dumps(response).encode())
                model = Model(host, effort="high")
                self.assertEqual(model._request("JSON", []), {"reply": "OK"})
                self.assertNotIn("private-marker", repr(vars(model)))
                self.assertGreater(self.send.call_args.kwargs["timeout"], 35)

    def test_authenticated_catalog_keeps_capabilities_on_fixed_endpoint(self):
        records = [{"id": "model", "effort": {"supported_levels": ["high"]}}]
        for host, url, token in (
            ("deepseekharness", "https://api.deepseek.com/models", "synthetic-ds"),
            ("codex", "https://api.openai.com/v1/models", "synthetic-oa"),
        ):
            with self.subTest(host=host):
                self.send.return_value = BytesIO(json.dumps({"data": records}).encode())
                self.assertEqual(Model(host, "unused").list_models(), records)
                req = self.send.call_args.args[0]
                self.assertEqual(req.get_method(), "GET")
                self.assertEqual(req.full_url, url)
                self.assertEqual(req.get_header("Authorization"), f"Bearer {token}")
                self.assertLessEqual(self.send.call_args.kwargs["timeout"], 12)
                redirect = self.opener.call_args.args[0]
                self.assertIsNone(redirect.redirect_request(req, None, 302, "", {}, "https://example.net"))

    def test_discovery_fails_closed_without_echoing_secrets(self):
        model = Model("deepseekharness")
        for raw in (b"[]", b"{", b'{"data":[]}', b'{"data":[{}]}', b'{"data":[{"id":2}]}',
                    b'{"data":[{"id":" "}]}', b"synthetic-ds", b"x" * (2 * 1024 * 1024 + 1)):
            self.send.return_value = BytesIO(raw)
            with self.assertRaises(ProviderError) as err:
                model.list_models()
            self.assertNotIn("synthetic-ds", str(err.exception))
        for exc in (TimeoutError("synthetic-ds"), IncompleteRead(b"synthetic-ds"),
                    HTTPError("https://example.net", 403, "synthetic-ds", {}, None)):
            self.send.side_effect = exc
            with self.assertRaises(ProviderError) as err:
                model.list_models()
            self.assertNotIn("synthetic-ds", str(err.exception))
