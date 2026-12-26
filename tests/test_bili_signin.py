"""Bilibili sign-in routing uses only fake challenges and in-memory pipes."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from desktop_pet import __main__ as main, bili_signin, cloud, cloud_link
from desktop_pet.settings import initial_settings, write_json

URL = "https://account.bilibili.com/h5/account-h5/auth/scan-web?demo=fixture"


class SignInTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.host = "deepseekharness"
        self.link = {"host": self.host, "node": "5" * 32, "target": "fixture"}
        self.configure()
        self.show = self.enterContext(patch.object(bili_signin, "present"))
        self.local = self.enterContext(patch("desktop_pet.connectors.bilibili_login"))
        self.proc = self.enterContext(patch("desktop_pet.cloud.subprocess.Popen"))
        self.display = Mock()

        def show(host, remote, action):
            self.assertEqual(self.host, host)
            self.assertEqual((self.home / cloud_link.LINK).exists(), remote)
            action(self.display, bili_signin.Attempt())
        self.show.side_effect = show

    def configure(self):
        cfg = initial_settings(self.host)
        cfg["bilibili"]["mention_uid"] = "30303"
        write_json(self.home / "settings.json", cfg)

    def args(self):
        return ["--home", str(self.home), "--host", self.host, "bilibili-login"]

    def attach(self, **kw):
        write_json(self.home / cloud_link.LINK, {**self.link, **kw})

    def fake_remote(self, **kw):
        p = self.proc.return_value.__enter__.return_value
        prompt = json.dumps({"node": self.link["node"], "url": URL, **kw})
        p.stdout = BytesIO(prompt.encode() + b"\nok\n")
        p.wait.return_value = 0
        p.poll.return_value = 0
        return p

    def test_local_after_recovery_never_opens_ssh_on_either_host(self):
        for self.host in ("deepseekharness", "codex"):
            self.configure()
            write_json(self.home / "cloud-previous.json", {**self.link, "retired": True})
            self.assertEqual(0, cloud.main(self.args()))
            self.assertEqual(0, main.main(self.args()))
            args, kwargs = self.local.call_args
            self.assertEqual("30303", kwargs["exclude"])
            self.assertTrue(kwargs["identity_ok"](40404))
            self.assertEqual(self.home / "bilibili-session.json", args[0])
        self.assertEqual(4, self.local.call_count)
        self.proc.assert_not_called()

    def test_cloud_only_displays_correct_node_and_url_without_a_file(self):
        self.attach()
        self.fake_remote()
        self.assertEqual(0, cloud.main(self.args()))
        self.display.assert_called_once_with(URL)
        self.local.assert_not_called()
        self.assertFalse(list(self.home.glob("*.png")))
        ssh = self.proc.call_args.args[0]
        self.assertIn("StrictHostKeyChecking=yes", ssh)
        self.assertIn("fixture", ssh)
        self.assertNotIn(URL, str(ssh))

    def test_wrong_node_or_login_origin_never_reaches_the_screen(self):
        self.attach()
        for bad in ({"node": "0" * 32}, {"url": URL.replace("https:", "http:")},
                    {"url": URL.replace(".com/", ".com.invalid/")}, {"url": URL.split("?")[0]}):
            self.fake_remote(**bad)
            with self.assertRaises((ValueError, cloud_link.LinkError)):
                cloud.bili_scan(self.home, self.host)
        self.display.assert_not_called()

    def test_returning_or_changed_owner_does_not_silently_fall_back(self):
        self.attach(returning=True)
        with self.assertRaises(cloud_link.LinkError):
            cloud.bili_scan(self.home, self.host)
        self.attach()

        def change(_, __, action):
            self.attach(node="0" * 32)
            action(self.display, bili_signin.Attempt())

        self.show.side_effect = change
        with self.assertRaises(cloud_link.LinkError):
            cloud.bili_scan(self.home, self.host)
        self.proc.assert_not_called()
        self.local.assert_not_called()

    def test_cancel_is_private_and_no_response_is_replayed(self):
        task = bili_signin.Attempt()
        process = Mock()
        process.poll.return_value = None
        task.attach(process)
        task.cancel()
        process.terminate.assert_called_once()
        task.run(lambda display, attempt: display(URL))
        self.assertTrue(task.events.empty())

    def test_expiry_allows_fresh_attempt_without_exposing_link(self):
        def fail(display, task):
            display(URL)
            raise ValueError(URL)
        task = bili_signin.Attempt()
        task.run(fail)
        label, picture = task.events.get_nowait()
        self.assertEqual("code", label)
        self.assertGreater(picture.width, 100)
        self.assertLessEqual(picture.width, 350)
        self.assertEqual(("retry", None), task.events.get_nowait())
        self.assertTrue(task.events.empty())
        second = bili_signin.Attempt()
        second.run(lambda display, attempt: None)
        self.assertEqual(("done", None), second.events.get_nowait())

    def test_login_lock_blocks_parallel_session(self):
        with main.instance_lock(self.home / "bili-login.lock") as own:
            self.assertTrue(own)
            with self.assertRaises(cloud_link.LinkError):
                cloud.bili_scan(self.home, self.host)
        self.show.assert_not_called()
        self.local.assert_not_called()
        self.proc.assert_not_called()
