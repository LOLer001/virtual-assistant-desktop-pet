"""No provider network calls or account files are used by these tests."""

import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError

from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.model_routes import INTERVAL, RETRY, ModelRouter, check_model, choose_routes, saved_status
from desktop_pet.provider import Model, ProviderError
from desktop_pet.settings import initial_settings, write_json


DS = "deepseekharness"
OPENAI = "codex"
CATALOG = [{"id": "deepseek-flash", "name": "DeepSeek-V4.1-Flash"},
           {"id": "deepseek-v4-pro", "effort": {"supported_levels": ["low", "high", "max"]}}]
NEW = [{"id": "deepseek-v5-pro"}, {"id": "deepseek-v5-flash"}]
ASTRA = [{"id": "gpt-6.3-astra"}, {"id": "gpt-6.2-sol"}, {"id": "gpt-6.4-mini"}]


class ModelSelectionTests(TestCase):
    def test_newest_version_per_tier_not_most_recent_flash_for_chat(self):
        pair = choose_routes(DS, CATALOG)
        self.assertEqual((pair.chat.model, pair.chat.effort), ("deepseek-v4-pro", "max"))
        self.assertEqual(pair.levels, ("low", "high", "max"))
        self.assertEqual((pair.background.model, pair.background.effort), ("deepseek-flash", "off"))
        future = choose_routes(DS, CATALOG + NEW + [
            {"id": "deepseek-v9.9-pro"}, {"id": "deepseek-v10.2-pro"},
            {"id": "deepseek-v11-pro", "effort": {"supported_levels": ["low"]}},
            {"id": "deepseek-v11-pro-preview"}, {"id": "deepseek-v12-pro", "input_modalities": ["image"]},
            {"id": "deepseek-v10.4-flash"}, {"id": "deepseek-v12-flash-test"}])
        self.assertEqual(future.chat.model, "deepseek-v10.2-pro")
        self.assertEqual(future.background.model, "deepseek-v10.4-flash")
        with self.assertRaises(ProviderError):
            choose_routes(DS, [{"id": "deepseek-v6-pro"}])

    def test_same_flagship_for_both_roles_second_lowest_enabled_effort(self):
        pair = choose_routes(OPENAI, ASTRA + [
            {"id": "gpt-6.3-astra-2026-10-21"}, {"id": "gpt-10-image"},
            {"id": "gpt-7.0-astra-preview"}, {"id": "gpt-7-nano"}, {"id": "gpt-6.4-realtime"}])
        self.assertEqual(pair.background.model, "gpt-6.3-astra")
        self.assertEqual(pair.background.model, pair.chat.model)
        self.assertEqual((pair.chat.effort, pair.background.effort), ("max", "medium"))
        future = choose_routes(OPENAI, ASTRA + [{"id": "gpt-6.10-astra", "effort": {
            "supported_levels": ["xhigh", "none", "high", "low", "max"]}}])
        self.assertEqual((future.chat.model, future.background.model), ("gpt-6.10-astra",) * 2)
        self.assertEqual((future.chat.effort, future.background.effort), ("max", "high"))
        with self.assertRaises(ProviderError):
            choose_routes(OPENAI, [{"id": "gpt-6.3-astra-preview"}, {"id": "gpt-5-mini"}])


class ModelRouteTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fixture-ds", "OPENAI_API_KEY": "fixture-oa"}))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.catalog = self.enterContext(patch.object(Model, "list_models", return_value=CATALOG))
        self.check = self.enterContext(patch("desktop_pet.model_routes.check_model", new_callable=AsyncMock))
        self.router = ModelRouter(self.home, DS, {})

    async def test_refresh_updates_live_pair_only_after_verification(self):
        r = self.router
        self.assertTrue(await r.refresh())
        self.assertEqual(self.check.await_count, 2)
        self.assertEqual(r.next_check - r.checked_at, INTERVAL)
        old = (r.chat, r.background)
        self.catalog.return_value = CATALOG + NEW
        self.assertFalse(await r.refresh())
        self.catalog.assert_called_once()
        self.check.side_effect = [None, ProviderError("fixture failure")]
        r.next_check = time.time() - 1
        self.assertFalse(await r.refresh())
        self.assertEqual((r.chat, r.background), old)
        self.assertFalse(r.check_ok)
        self.assertEqual(r.next_check - r.checked_at, RETRY)
        self.assertEqual(ModelRouter(self.home, DS, {}).routes, r.routes)
        self.check.side_effect = None
        r.next_check = time.time() - 1
        self.assertTrue(await r.refresh())
        self.assertEqual((r.chat.name, r.background.name), ("deepseek-v5-pro", "deepseek-v5-flash"))
        self.assertEqual(self.check.await_count, 6)
        cached = saved_status(self.home, DS, {})
        self.assertTrue(cached["verified"])
        self.assertEqual(cached["background"]["effort"], "off")
        self.assertNotIn("fixture", (self.home / "model-routes.json").read_text())

    async def test_alias_upgrade_checks_only_affected_route_and_caches_across_restart(self):
        await self.router.refresh()
        another = ModelRouter(self.home, DS, {})
        self.assertIsNotNone(another.routes)
        self.check.reset_mock()
        await another.refresh()
        self.check.assert_not_called()
        self.catalog.return_value = [{"id": "deepseek-flash", "name": "DeepSeek-V4.2-Flash"}, CATALOG[1]]
        another.checked_at -= 70
        self.assertTrue(await another.refresh(force=True))
        self.assertEqual(self.check.await_args.args[0].name, "deepseek-flash")
        self.assertEqual(another.routes.background.version, "DeepSeek-V4.2-Flash")
        self.check.assert_awaited_once()

    async def test_failure_keeps_cache_and_concurrent_checks_are_coalesced(self):
        await asyncio.gather(self.router.refresh(), self.router.refresh(force=True))
        self.catalog.assert_called_once()
        self.catalog.side_effect = ProviderError("fixture error")
        resumed = ModelRouter(self.home, DS, {})
        self.assertFalse(await resumed.refresh())
        self.assertEqual(resumed.routes, self.router.routes)
        self.assertIn("保留原配置", resumed.describe())
        self.assertNotIn("fixture", resumed.describe())
        self.assertFalse(saved_status(self.home, OPENAI, {})["verified"])

    async def test_manual_model_stays_fixed_and_corrupted_cache_is_ignored(self):
        r = ModelRouter(self.home, DS, {"model": "deepseek-flash"})
        await r.refresh(force=True)
        self.assertFalse(r.auto)
        self.assertIs(r.chat, r.background)
        self.catalog.assert_not_called()
        write_json(self.home / "model-routes.json", {"host": DS, "verified_at": 45, "chat": {"model": "wrong"}})
        self.assertIsNone(ModelRouter(self.home, DS, {}).routes)

    async def test_latest_white_dragon_switches_as_a_pair_and_uses_same_model(self):
        self.catalog.return_value = ASTRA
        r = ModelRouter(self.home, OPENAI, {})
        self.assertTrue(await r.refresh())
        for client, level in ((r.chat, "max"), (r.background, "medium")):
            body = client._payload("JSON", [])
            self.assertEqual(body["model"], "gpt-6.3-astra")
            self.assertEqual(body["reasoning"], {"effort": level})
            self.assertFalse(body["store"])
        self.catalog.return_value = [*ASTRA, {"id": "gpt-7-astra"}]
        r.checked_at -= 75
        await r.refresh(force=True)
        self.assertEqual(r.chat.name, r.background.name)
        self.assertEqual(r.chat.name, "gpt-7-astra")

    async def test_failed_first_check_preserves_host_specific_defaults(self):
        self.catalog.side_effect = ProviderError("offline")
        for host, chat, bg, effort, low in (
            (DS, "deepseek-v4-pro", "deepseek-flash", "max", "off"),
            (OPENAI, "gpt-6.3-astra", "gpt-6.3-astra", "max", "medium"),
        ):
            router = ModelRouter(self.home, host, {})
            await router.refresh()
            self.assertIsNone(router.routes)
            self.assertEqual((router.chat.name, router.background.name), (chat, bg))
            self.assertEqual((router.chat.effort, router.background.effort), (effort, low))
            self.assertFalse(saved_status(self.home, host, {})["verified"])

    async def test_deepseek_upgrades_legacy_cache_and_uses_max_on_the_wire(self):
        write_json(self.home / "model-routes.json", {
            "host": DS, "verified_at": 45, "levels": [],
            "chat": {"model": "deepseek-v4-pro", "effort": "high"},
            "background": {"model": "deepseek-flash", "effort": "off"},
        })
        r = ModelRouter(self.home, DS, {})
        self.assertIsNone(r.routes)
        self.assertTrue(await r.refresh())
        body = r.chat._payload("test", [])
        self.assertEqual(body["reasoning_effort"], "max")
        self.assertEqual(body["thinking"], {"type": "enabled"})
        self.assertEqual(r.background._payload("test", [])["thinking"], {"type": "disabled"})
        self.assertIn("max", r.describe())
        self.assertEqual(ModelRouter(self.home, DS, {}).chat.effort, "max")

    async def test_deepseek_effort_can_upgrade_without_a_new_model_id(self):
        r = self.router
        def catalog(*levels):
            return [CATALOG[0], {"id": "deepseek-v4-pro", "effort": {"supported_levels": list(levels)}}]
        self.catalog.return_value = catalog("high", "low")
        await r.refresh()
        self.assertEqual(r.chat.effort, "high")
        self.check.reset_mock()
        self.catalog.return_value = catalog("max", "low", "high")
        r.checked_at -= 61
        await r.refresh(force=True)
        self.assertEqual(r.chat.effort, "max")
        self.check.assert_awaited_once()
        self.assertEqual(choose_routes(DS, catalog("max")).chat.effort, "max")

    async def test_deepseek_retries_lower_only_after_explicit_unsupported_effort(self):
        r = self.router
        self.check.side_effect = check_model
        success = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}]}).encode()
        failure = json.dumps({"error": {"code": "unsupported_value", "param": "reasoning_effort",
                                        "message": "Supported values are: 'low' and 'high'."}}).encode()
        with patch("desktop_pet.provider.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [HTTPError("https://api.deepseek.com", 400, "", {}, BytesIO(failure)),
                                BytesIO(success), BytesIO(success)]
            await r.refresh()
            self.assertEqual([json.loads(c.args[0].data).get("reasoning_effort") for c in send.call_args_list],
                             ["max", "high", None])
            self.assertEqual(r.chat.effort, "high")
            self.assertTrue(r.check_ok)
            r.checked_at -= 61
            send.side_effect = [BytesIO(success)]
            await r.refresh(force=True)
            self.assertEqual(r.chat.effort, "max")
            self.assertEqual(send.call_count, 4)

    async def test_effort_negotiation_only_on_explicit_provider_rejection(self):
        self.catalog.return_value = [{"id": "gpt-7-astra"}]
        self.check.side_effect = check_model
        r = ModelRouter(self.home, OPENAI, {})
        response = json.dumps({"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": '{"ok":true}'}]}]}).encode()
        failure = json.dumps({"error": {"code": "unsupported_value", "param": "reasoning.effort",
            "message": "Unsupported value. Supported values are: 'low', 'medium', 'high', and 'xhigh'."}}).encode()
        with patch("desktop_pet.provider.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [HTTPError("https://api.openai.com/v1/responses", 400, "", {}, BytesIO(failure)),
                                BytesIO(response), BytesIO(response)]
            self.assertTrue(await r.refresh())
            self.assertEqual([json.loads(call.args[0].data)["reasoning"]["effort"] for call in send.call_args_list],
                             ["max", "xhigh", "medium"])
            self.assertEqual(r.chat.name, r.background.name)
            self.assertEqual((r.chat.effort, r.background.effort), ("xhigh", "medium"))
            resumed = ModelRouter(self.home, OPENAI, {})
            self.assertEqual(resumed.routes, r.routes)
            self.assertFalse(await resumed.refresh())
            self.assertEqual(send.call_count, 3)
        state = saved_status(self.home, OPENAI, {})
        state["chat"], state["background"] = state["background"], state["chat"]
        write_json(self.home / "model-routes.json", {"host": OPENAI, **state})
        self.assertIsNone(ModelRouter(self.home, OPENAI, {}).routes)

    async def test_live_service_routes_dialogue_and_background_without_changing_qq(self):
        await self.router.refresh()
        store = Store(self.home / "state.sqlite3")
        self.addCleanup(store.close)
        config = initial_settings(DS)
        config["sharing"]["quiet_after_chat"] = 0
        qq = SimpleNamespace(connected=True, send=AsyncMock())
        video = {"title": "测试作品", "id": "BV1234567890", "url": "https://www.bilibili.com/video/BV1234567890",
                 "kind": "video", "summary": "钢琴模拟雨声"}
        bili = SimpleNamespace(discover=Mock(return_value=[video]), describe=Mock(return_value=video))
        service = Service(self.home, config, store, ActivityDisplay(self.home, DS), self.router.chat,
                          qq, bili, router=self.router)
        self.router.chat.json = AsyncMock(return_value={"reply": "嗯，我在。"})
        self.router.background.json = AsyncMock(return_value={"share": False})
        await service.on_message("在嘛")
        self.router.chat.json.assert_awaited_once()
        self.router.background.json.assert_not_awaited()
        await service.browse()
        self.router.background.json.assert_awaited_once()
        self.router.chat.json.assert_awaited_once()
        self.catalog.return_value = NEW
        self.router.checked_at -= 61
        await service.on_message("检查模型更新")
        self.assertIn("deepseek-v5-pro", qq.send.await_args.args[0])
        self.assertEqual(service.model.name, "deepseek-v5-pro")
        self.assertEqual(service.background_model.name, "deepseek-v5-flash")
        self.assertIs(service.qq, qq)
        self.assertTrue(qq.connected)
