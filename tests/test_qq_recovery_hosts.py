"""Both desktop hosts exercise their own local NapCat session, credentials and inbox."""

import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from websockets.asyncio.server import serve

from desktop_pet import __main__ as cli, core, qq_recovery as recovery, settings
from desktop_pet.overlay import read_status
from desktop_pet.qq_signin import LoginSession

HOSTS = {"codex": (101, 201), "deepseekharness": (102, 202)}


def token_for(home):
    return "fixture-" + home.name


def saved(home):
    return {"DESKTOP_PET_QQ_TOKEN": token_for(home)}


def make_profile(home, port):
    home.mkdir()
    bot, peer = HOSTS[home.name]
    cfg = settings.initial_settings(home.name)
    cfg["provider"]["vision"] = False
    cfg["qq"] = dict(bot_id=bot, peer_id=peer, ws_url=f"ws://127.0.0.1:{port}")
    settings.write_json(home / "settings.json", cfg)
    directory = home / "napcat" / "config"
    directory.mkdir(parents=True)
    server = dict(enable=True, host="127.0.0.1", port=port, token=token_for(home))
    settings.write_json(directory / f"onebot11_{bot}.json",
                        {"network": {"websocketServers": [server]}})
    settings.write_json(directory / "webui.json",
                        dict(host="127.0.0.1", port=7000 + bot, autoLoginAccount=str(bot), token="fixture"))
    return cfg


class RecoveryHostTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(settings, "load_secrets", side_effect=saved))
        self.enterContext(patch.dict(os.environ, {"DESKTOP_PET_QQ_TOKEN": "irrelevant-to-bound-profiles"}))

    def command(self, home, *args):
        output = StringIO()
        with redirect_stdout(output):
            rc = cli.main(["--home", str(home), "--host", home.name, *args])
        self.assertEqual(rc, 0)
        return output.getvalue()

    def test_bind_and_doctor_are_host_scoped_and_keep_paths_and_tokens_private(self):
        for host in HOSTS:
            home = self.root / host
            cfg = make_profile(home, 4000 + HOSTS[host][0])
            self.assertEqual(recovery.diagnose(home, cfg["qq"])["state"], "socket_only")
            self.command(home, "bind-napcat", "--runtime", str(home / "napcat"))
            report = self.command(home, "doctor")
            self.assertNotIn(token_for(home), report)
            self.assertNotIn(str(home), report)
            d = json.loads(report)
            self.assertEqual(d["host"], host)
            self.assertEqual(d["qq_recovery"]["state"], "configured")
            self.assertFalse(d["qq_connected"])
            self.assertTrue(d["qq_pair_configured"])
            self.assertNotIn(token_for(home), (home / recovery.BINDING).read_text(encoding="utf-8"))
        dragon = self.root / "codex"
        fish = self.root / "deepseekharness"
        other = settings.load_settings(fish, fish.name)["qq"]
        with self.assertRaises(recovery.BindingError):
            recovery.NapCat(dragon, other, token_for(fish))
        (dragon / recovery.HOLD).touch()
        self.assertEqual(json.loads(self.command(dragon, "doctor"))["qq_recovery"]["state"], "manual")
        self.assertEqual(json.loads(self.command(fish, "doctor"))["qq_recovery"]["state"], "configured")

    def test_unpaired_dragon_does_not_discover_another_profile(self):
        fish = self.root / "deepseekharness"
        cfg = make_profile(fish, 4096)
        recovery.bind(fish, cfg["qq"], token_for(fish), fish / "napcat")
        dragon = self.root / "codex"
        result = json.loads(self.command(dragon, "doctor"))
        self.assertFalse(result["qq_pair_configured"])
        self.assertEqual(result["qq_recovery"]["state"], "unpaired")
        self.assertFalse((dragon / recovery.BINDING).exists())

    def test_missing_account_configuration_does_not_restart_the_server(self):
        home = self.root / "codex"
        cfg = make_profile(home, 4101)
        recovery.bind(home, cfg["qq"], token_for(home), home / "napcat")
        client = recovery.NapCat(home, cfg["qq"], token_for(home))
        (home / "napcat/config/onebot11_101.json").unlink()
        watcher = recovery.Recovery(client)
        with patch.object(client, "ensure_process") as restart, patch.object(client, "_post") as request:
            self.assertEqual(watcher.step(0), "config")
            self.assertEqual(watcher.step(45), "config")
            restart.assert_not_called()
            request.assert_not_called()

    def test_credential_fallback_does_not_copy_saved_values_to_the_environment(self):
        os.environ.pop("DESKTOP_PET_QQ_TOKEN", None)
        for host in HOSTS:
            home = self.root / host
            settings.apply_secrets(home)
            self.assertEqual(settings.qq_token(home), token_for(home))
            self.assertNotIn("DESKTOP_PET_QQ_TOKEN", os.environ)
        with patch.object(settings, "load_secrets", return_value={}):
            os.environ["DESKTOP_PET_QQ_TOKEN"] = "fixture-from-process"
            self.assertEqual(settings.qq_token(self.root / "codex"), "fixture-from-process")

    def test_quick_login_and_security_holds_are_independent(self):
        for host, (bot, _peer) in HOSTS.items():
            home = self.root / host
            cfg = make_profile(home, 4100 + bot)
            recovery.bind(home, cfg["qq"], token_for(home), home / "napcat")
            instance = recovery.NapCat(home, cfg["qq"], settings.qq_token(home))
            calls = []
            phase = {"isLogin": False, "loginPhase": "waiting_qrcode"}

            def exchange(route, **params):
                if route == "CheckLoginStatus":
                    return phase
                if route == "GetQuickLoginList":
                    return [str(b) for b, _ in HOSTS.values()]
                if route == "SetQuickLogin":
                    calls.append(params["uin"])
                    return None
                self.fail(route)

            with patch.object(instance, "_api", side_effect=exchange):
                watch = recovery.Recovery(instance)
                self.assertEqual(watch.step(0), "reconnecting")
                self.assertEqual(watch.step(11), "quick")
                self.assertEqual(calls, [str(bot)])
                phase.update(loginPhase="qrcode_scanned", loginError={"serverErrorCode": 168})
                self.assertEqual(watch.step(13), "manual")
                self.assertEqual(LoginSession(instance).poll(14)[0], "manual")
                phase.clear()
                phase.update(isLogin=False, loginPhase="waiting_qrcode")
                self.assertEqual(watch.step(60), "manual")
                self.assertEqual(calls, [str(bot)])
            if host == "codex":
                self.assertFalse((self.root / "deepseekharness" / recovery.HOLD).exists())

    async def test_two_live_runtimes_recover_separately_after_a_socket_drop(self):
        # Each host uses a local fake OneBot. Only the dragon's first connection drops.
        received = {host: [] for host in HOSTS}
        connections = {host: 0 for host in HOSTS}
        verified = {host: 0 for host in HOSTS}
        ready = {host: asyncio.Event() for host in HOSTS}
        release = asyncio.Event()
        running = []
        problems = []

        async def background(_service):
            await asyncio.Event().wait()

        async def receive(service, text):
            received[service.host].append(str(text))
            ready[service.host].set()

        def endpoint(host):
            bot, peer = HOSTS[host]

            async def onebot(ws):
                if ws.request.headers.get("Authorization") != "Bearer " + token_for(self.root / host):
                    problems.append("incorrect host credential")
                    return
                connections[host] += 1
                seq = connections[host]
                packet = dict(post_type="message", message_type="private", sub_type="friend",
                              self_id=bot, user_id=peer, message_id=1, message=host)
                await ws.send(json.dumps(packet))
                async for raw in ws:
                    req = json.loads(raw)
                    if req["action"] not in ("get_login_info", "get_status"):
                        problems.append("unexpected write")
                        break
                    auth = req["action"] == "get_login_info"
                    payload = {"user_id": bot} if auth else {"online": True}
                    await ws.send(json.dumps(dict(echo=req["echo"], status="ok", retcode=0, data=payload)))
                    if auth:
                        continue
                    verified[host] += 1
                    if host == "codex" and seq == 1:
                        await release.wait()
                        await ws.close()
                        return
                    if seq == 2:
                        await ws.send(json.dumps({**packet, "message_id": 2, "message": "recovered"}))

            return onebot

        for attr in ("background", "_reminder_loop", "_verify_comments"):
            self.enterContext(patch.object(core.Service, attr, background))
        self.enterContext(patch.object(core.Service, "on_message", receive))
        self.enterContext(patch.object(core, "ModelRouter", return_value=SimpleNamespace(auto=False, chat=None)))
        self.enterContext(patch.object(recovery.NapCat, "state", return_value=("checking", "")))
        try:
            for host in HOSTS:
                local = await self.enterAsyncContext(serve(endpoint(host), "127.0.0.1", 0))
                home = self.root / host
                config = make_profile(home, local.sockets[0].getsockname()[1])
                recovery.bind(home, config["qq"], token_for(home), home / "napcat")
                running.append(asyncio.create_task(core.run(home, config)))
            async with asyncio.timeout(12):
                await asyncio.gather(*(event.wait() for event in ready.values()))
                ready["codex"].clear()
                release.set()
                await ready["codex"].wait()
                while any(read_status(self.root / h).qq_link != "online" for h in HOSTS):
                    await asyncio.sleep(0.05)
            self.assertEqual(problems, [])
            self.assertEqual(connections, {"codex": 2, "deepseekharness": 1})
            self.assertEqual(verified, connections)
            self.assertEqual(received["codex"], ["codex", "recovered"])
            self.assertEqual(received["deepseekharness"], ["deepseekharness"])
        finally:
            release.set()
            for task in running:
                task.cancel()
            for task in running:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
