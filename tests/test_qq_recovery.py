"""QQ recovery tests use a dummy WebUI and loopback-only OneBot connections."""

import asyncio
from contextlib import suppress
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from websockets.asyncio.server import serve

from desktop_pet import qq_recovery as qr
from desktop_pet.connectors import QQClient, ConnectorError
from desktop_pet.core import ActivityDisplay
from desktop_pet.overlay import PetOverlay, read_status
from desktop_pet.qq_signin import LoginSession, qr_image
from desktop_pet.settings import write_json


def profile(home, port=3032):
    runtime = home / "runtime"
    cfg = runtime / "config"
    cfg.mkdir(parents=True)
    write_json(cfg / "webui.json", {"host": "127.0.0.1", "port": 6081, "token": "test",
                                    "autoLoginAccount": "100"})
    write_json(cfg / "onebot11_100.json", {"network": {"websocketServers": [
        {"enable": True, "host": "127.0.0.1", "port": 3032, "token": "test"}]}})
    write_json(home / qr.BINDING, {"webui_port": 6081, "runtime": str(runtime)})
    return {"bot_id": 100, "peer_id": 200, "ws_url": f"ws://127.0.0.1:{port}"}


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.qq = profile(self.home)

    def test_rejects_different_onebot_port_or_token_before_authentication(self):
        with patch.object(qr.NapCat, "_post") as post:
            for qq, value in [(self.qq, "mismatch"), (dict(self.qq, ws_url="ws://127.0.0.1:3033"), "test"),
                              (dict(self.qq, ws_url="ws://remote.invalid:3032"), "test")]:
                with self.assertRaises(qr.BindingError):
                    qr.NapCat(self.home, qq, value)
            post.assert_not_called()

    def test_registration_validates_before_save_and_excludes_credentials(self):
        original = (self.home / qr.BINDING).read_bytes()
        with self.assertRaises(qr.BindingError):
            qr.bind(self.home, self.qq, "invalid", self.home / "runtime")
        self.assertEqual((self.home / qr.BINDING).read_bytes(), original)
        qr.bind(self.home, self.qq, "test", self.home / "runtime")
        cfg = json.loads((self.home / qr.BINDING).read_bytes())
        self.assertEqual(cfg, {"runtime": str((self.home / "runtime").resolve()), "webui_port": 6081})

    def test_never_contact_foreign_webui_or_other_owner(self):
        for change in ({"autoLoginAccount": "409"}, {"port": 6554}, {"host": "0.0.0.0"},
                       {"enable2FA": True}, {"token": ""}):
            cfg = {"host": "127.0.0.1", "port": 6081, "token": "test"}
            write_json(self.home / "runtime/config/webui.json", {**cfg, **change})
            with self.assertRaises(qr.BindingError):
                qr.NapCat(self.home, self.qq, "test")

    def test_credentials_are_reused_and_renewed_after_expiry(self):
        manager = qr.NapCat(self.home, self.qq, "test")
        logged = {"code": 0, "data": {"Credential": "fixture"}}
        wait = {"code": 0, "data": {"isLogin": False, "loginPhase": "waiting_qrcode"}}
        manager._post = Mock(side_effect=[logged, wait, wait, {"code": -1}, logged, wait])
        self.assertEqual(manager.state(), ("scan", ""))
        self.assertEqual(manager.state(), ("scan", ""))
        with self.assertRaises(qr.BindingError):
            manager.state()
        self.assertEqual(manager.state(), ("scan", ""))
        self.assertEqual(sum(c.args[0] == "auth/login" for c in manager._post.call_args_list), 2)

    def test_account_mismatch_and_confirmation_do_not_trigger_quick_login_or_refresh(self):
        manager = qr.NapCat(self.home, self.qq, "test")
        for state, phase in [({"isLogin": True}, "different"),
                             ({"isLogin": False, "loginPhase": "qrcode_scanned"}, "confirm"),
                             ({"isLogin": False, "qrLoginAccepted": True}, "checking"),
                             ({"isLogin": False, "loginError": "需要安全验证"}, "manual")]:
            replies = {"CheckLoginStatus": state, "GetQQLoginInfo": {"uin": "200"}}
            manager._api = Mock(side_effect=lambda route: replies[route])
            self.assertEqual(manager.state()[0], phase)
            self.assertFalse(manager.quick_login())
            manager.refresh()
            self.assertTrue(all(call.args[0] in replies for call in manager._api.call_args_list))

    def test_missing_or_other_quick_account_is_not_eligible(self):
        manager = qr.NapCat(self.home, self.qq, "test")
        manager._api = Mock(side_effect=[None, [], ["200"], ["200", "100"]])
        self.assertEqual([manager.eligible() for _ in range(4)], [False, False, False, True])

    def test_security_error_overrides_old_scanned_flag_and_blocks_automatic_login(self):
        client = qr.NapCat(self.home, self.qq, "test")
        response = {"loginPhase": "qrcode_scanned", "isLogin": False,
                    "loginError": 'failure: {"serverErrorCode":168}'}
        client._api = Mock(side_effect=lambda endpoint: response)
        session = LoginSession(client)
        self.assertEqual(session.poll(2), ("manual", None))
        self.assertTrue((self.home / qr.HOLD).is_file())
        self.assertFalse(client.quick_login())
        response.update(loginPhase="waiting_qrcode", loginError="")
        self.assertEqual(qr.Recovery(client).step(30), "manual")
        self.assertEqual(session.poll(34), ("manual", None))
        client.refresh()
        self.assertEqual({a.args[0] for a in client._api.call_args_list}, {"CheckLoginStatus"})
        self.assertEqual(session.poll(40, True), ("refresh", None))
        self.assertEqual(client._api.call_args.args[0], "RefreshQRcode")
        self.assertFalse((self.home / qr.HOLD).exists())

    def test_ordinary_refresh_click_cannot_release_later_security_challenge(self):
        client = qr.NapCat(self.home, self.qq, "test")
        client._api = Mock(return_value={"loginPhase": "qrcode_scanned", "isLogin": False,
                                        "loginError": {"serverErrorCode": 168}})
        self.assertEqual(LoginSession(client).poll(1, True)[0], "manual")
        self.assertEqual(client._api.call_count, 1)
        self.assertFalse(client.ensure_process())

    def test_active_login_removes_a_previous_safety_latch(self):
        (self.home / qr.HOLD).touch()
        manager = qr.NapCat(self.home, self.qq, "test")
        manager._api = Mock(side_effect=[{"isLogin": True}, {"uin": "100"}])
        self.assertEqual(manager.state(), ("checking", ""))
        self.assertFalse((self.home / qr.HOLD).exists())

    def test_no_duplicate_worker_and_no_env_credentials_on_relaunch(self):
        root = self.home / "program"
        for name in qr.ENGINE_FILES:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"test")
        pins = qr._fingerprints(root)
        if qr.os.name != "nt":
            self.skipTest("Windows deployment only")
        with patch.object(qr, "_running", return_value=True) as running, \
                patch.object(qr.subprocess, "Popen") as start, \
                patch.dict(qr.os.environ, {"DESKTOP_PET_QQ_TOKEN": "synthetic", "OPENAI_API_KEY": "demo",
                                            "NAPCAT_QUICK_PASSWORD": "disabled", "NODE_OPTIONS": "unused"}):
            self.assertFalse(qr._launch(root, self.home, pins))
            start.assert_not_called()
            running.return_value = False
            self.assertTrue(qr._launch(root, self.home, pins))
            self.assertEqual(start.call_count, 1)
            env = start.call_args.kwargs["env"]
            self.assertFalse(set(env) & {"DESKTOP_PET_QQ_TOKEN", "OPENAI_API_KEY",
                                         "NAPCAT_QUICK_PASSWORD", "NODE_OPTIONS"})
            self.assertEqual(env["NAPCAT_WORKDIR"], str(self.home))
            (root / "node.exe").write_bytes(b"changed")
            with self.assertRaises(qr.BindingError):
                qr._launch(root, self.home, pins)
            self.assertEqual(start.call_count, 1)

    def test_connection_history_never_persists_untrusted_text(self):
        write_json(self.home / "qq-connection.json", {"events": [{"state": "online", "time": 1, "raw": "hidden"}]})
        for k in range(50):
            qr.record_change(self.home, ("checking", "scan")[k % 2])
        qr.record_change(self.home, "invalid-input")
        events = json.loads((self.home / "qq-connection.json").read_text("utf-8"))["events"]
        self.assertEqual(len(events), 20)
        self.assertTrue(all(set(e) == {"state", "time"} and e["state"] in qr.LABELS for e in events))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.state.return_value = ("scan", "")
        self.client.eligible.return_value = True
        self.client.quick_login.return_value = False
        self.monitor = qr.Recovery(self.client)

    def test_invalidated_identity_escalates_to_scan_once_per_outage(self):
        self.assertEqual(self.monitor.step(0), "reconnecting")
        self.assertEqual(self.monitor.step(9), "reconnecting")
        self.client.quick_login.assert_not_called()
        self.assertEqual(self.monitor.step(11), "scan")
        self.assertEqual(self.monitor.step(20), "scan")
        self.assertEqual(self.monitor.step(4000), "scan")
        self.client.quick_login.assert_called_once()
        self.monitor.reset()
        self.monitor.step(4001)
        self.client.quick_login.return_value = True
        self.assertEqual(self.monitor.step(4020), "quick")
        self.assertEqual(self.client.quick_login.call_count, 2)

    def test_no_session_no_login_loop(self):
        self.client.eligible.return_value = False
        self.monitor.step(0)
        self.assertEqual(self.monitor.step(45), "scan")
        self.client.quick_login.assert_not_called()

    def test_short_network_outage_deferred_and_missing_process_start_capped(self):
        self.client.state.side_effect = ConnectionRefusedError
        self.client.ensure_process.return_value = True
        for t in (2, 8, 25):
            self.assertEqual(self.monitor.step(t), "reconnecting")
        self.client.ensure_process.assert_not_called()
        self.assertEqual(self.monitor.step(27), "starting")
        self.assertEqual(self.monitor.step(80), "unavailable")
        self.client.ensure_process.assert_called_once()
        self.client.state.side_effect = None
        self.client.state.return_value = ("checking", "")
        self.assertEqual(self.monitor.step(83), "checking")
        self.assertEqual(self.monitor.step(131), "bridge")
        self.monitor.reset()
        self.assertEqual(self.monitor.step(137), "checking")

    def test_no_restart_on_untrusted_configuration(self):
        self.client.state.side_effect = qr.BindingError
        for t in (0, 5, 30, 600):
            self.assertEqual(self.monitor.step(t), "config")
        self.client.ensure_process.assert_not_called()

    def test_login_prompt_once_until_reconnected_and_not_during_focus(self):
        overlay = SimpleNamespace(status=SimpleNamespace(activity="offline", qq_link="scan"),
                                  _show_bubble=Mock(), _qq_notice_shown=set(), _focus_until=time.time() + 200)
        PetOverlay._notify_qq_login(overlay)
        overlay._show_bubble.assert_not_called()
        overlay._focus_until = 0
        for _ in range(3):
            PetOverlay._notify_qq_login(overlay)
        overlay._show_bubble.assert_called_once()
        overlay.status.qq_link = "manual"
        PetOverlay._notify_qq_login(overlay)
        PetOverlay._notify_qq_login(overlay)
        self.assertEqual(overlay._show_bubble.call_count, 2)
        overlay.status.qq_link = "online"
        PetOverlay._notify_qq_login(overlay)
        overlay.status.qq_link = "scan"
        PetOverlay._notify_qq_login(overlay)
        self.assertEqual(overlay._show_bubble.call_count, 3)

    def test_overlay_shows_correct_chinese_reason_for_both_hosts(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            for host in ("deepseekharness", "codex"):
                display = ActivityDisplay(home, host)
                display.qq_link = "scan"
                display.write("offline", "QQ 尚未连接，等待 OneBot")
                status = read_status(home)
                self.assertEqual(status.caption, "请扫码")
                self.assertIn("扫码登录", status.detail)
                self.assertNotIn("OneBot", status.detail)

    def test_qr_rotation_without_interrupting_scan(self):
        with TemporaryDirectory() as directory:
            self.client.runtime = Path(directory)
            self.client.state.return_value = ("scan", "https://txz.qq.com/p?k=fixture")
            window = LoginSession(self.client)
            self.assertEqual(window.poll(0)[0], "scan")
            self.assertEqual(window.poll(121)[0], "refresh")
            self.assertEqual(window.poll(124)[0], "refresh")
            self.client.refresh.assert_called_once()
            self.client.state.return_value = ("confirm", "")
            self.assertEqual(window.poll(150, True), ("confirm", None))
            self.client.refresh.assert_called_once()
            self.client.state.return_value = ("scan", "https://txz.qq.com/p?k=changed")
            self.assertIsNotNone(window.poll(154)[1])
            self.client.state.return_value = ("checking", "")
            self.client.home = Path(directory)
            self.assertEqual(window.poll(155)[0], "checking")
            write_json(self.client.home / "status.json", {"qq_connected": True})
            self.assertEqual(window.poll(156), ("online", None))

    def test_external_login_urls_are_rejected(self):
        for val in ["http://txz.qq.com/p?k=fake", "https://txz.qq.com@invalid.test/p?k=x",
                    "https://txz.qq.com.invalid.test/p?k=fake", "data:text/html,invalid"]:
            with self.assertRaises(ValueError):
                qr_image(val)


class SocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_monitor_sees_login_before_socket_ready_and_wakes_backoff(self):
        with TemporaryDirectory() as d:
            home = Path(d)
            record = ActivityDisplay(home, "deepseekharness")
            sock = SimpleNamespace(connected=False, retry_now=Mock())
            fake = Mock()
            fake.state.return_value = ("checking", "")
            seen = []
            async def advance(_):
                seen.append(read_status(home).qq_link)
                if sock.connected:
                    raise asyncio.CancelledError
                sock.connected = True
            with patch.object(qr, "NapCat", return_value=fake), patch.object(qr.asyncio, "sleep", advance):
                with self.assertRaises(asyncio.CancelledError):
                    await qr.monitor(home, {}, "", sock, record)
            sock.retry_now.assert_called_once()
            self.assertEqual(seen, ["checking", "online"])
            self.assertTrue(record.qq_connected)

    async def test_stale_identity_is_not_connection_success(self):
        bot = QQClient("ws://127.0.0.1:8084", "test", 100, 200)
        bot.check_online = True
        bot._action = AsyncMock(side_effect=[{"user_id": 100}, {"online": False}])
        with self.assertRaises(ConnectorError):
            await bot._verify_login()

    async def test_recovery_uses_one_existing_inbox_and_never_repeats_events(self):
        ready = asyncio.Event()
        calls, delivered = [], []
        active = 0
        maximum = 0

        async def server(ws):
            nonlocal active, maximum
            active += 1
            maximum = max(active, maximum)
            try:
                packet = {"post_type": "message", "message_type": "private", "sub_type": "friend",
                          "user_id": 200, "self_id": 100, "message": "demo", "message_id": 1}
                await ws.send(json.dumps(packet))
                async for frame in ws:
                    req = json.loads(frame)
                    calls.append(req["action"])
                    data = {"user_id": 100} if req["action"] == "get_login_info" else {"online": True}
                    await ws.send(json.dumps({"echo": req["echo"], "retcode": 0, "status": "ok", "data": data}))
                    if req["action"] == "get_status":
                        if len(calls) == 2:
                            await asyncio.sleep(0.08)
                            await ws.send(json.dumps({"post_type": "meta_event", "status": {"online": False}}))
                        else:
                            await ws.send(json.dumps({**packet, "message_id": 2, "message": "after"}))
            finally:
                active -= 1

        async def receive(t):
            delivered.append(t)
            if t == "after":
                ready.set()

        async with serve(server, "127.0.0.1", 0) as local:
            port = local.sockets[0].getsockname()[1]
            bot = QQClient(f"ws://127.0.0.1:{port}", "test", 100, 200)
            bot.check_online = True
            task = asyncio.create_task(bot.run(receive))
            try:
                async with asyncio.timeout(3):
                    while bot.connected or len(calls) < 2:
                        await asyncio.sleep(0.02)
                    bot.retry_now()
                    await asyncio.wait_for(ready.wait(), timeout=0.9)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self.assertEqual(delivered, ["demo", "after"])
        self.assertEqual(calls, ["get_login_info", "get_status"] * 2)
        self.assertEqual(maximum, 1)
        self.assertFalse(bot.connected)
