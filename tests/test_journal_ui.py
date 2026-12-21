"""Regression tests for a live desktop overlay spanning a code update."""

import builtins
from datetime import datetime, timezone
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from desktop_pet import journal_icon, overlay, panel
from desktop_pet.launcher import start_child
from desktop_pet.settings import initial_settings, write_json


class LiveOverlayTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.ui = object.__new__(overlay.PetOverlay)
        self.ui.home = self.home
        self.ui.host = "deepseekharness"
        self.ui.root = Mock()
        self.ui._focus_until = 0
        self.ui._focus_modified = None
        self.ui._poll_failed = False
        self.ui._missing_updates = 0
        self.ui._launch_error = ""
        self.ui._pending_windows = {}
        self.ui._qq_notice_shown = set()
        self.ui.desktop = None
        self.ui.bubble = None
        self.ui.status = overlay.read_status(self.home)
        self.ui._load_portrait = Mock()
        self.ui._draw_status = Mock()
        self.ui._show_bubble = Mock()
        self.ui._update_bubble = Mock()

    def publish(self, activity, link):
        write_json(self.home / "status.json", {
            "host": self.ui.host, "activity": activity, "qq_link": link,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })

    def test_old_settings_in_memory_never_imports_new_cli_or_auth_module_on_click(self):
        previous = builtins.__import__
        attempted = []

        def mixed_version_import(name, *args, **kwargs):
            if name.split(".")[-1] in {"__main__", "qq_recovery"}:
                attempted.append(name)
                raise ImportError("simulated incompatible older process")
            return previous(name, *args, **kwargs)

        self.publish("offline", "scan")
        with patch.object(builtins, "__import__", mixed_version_import), \
                patch.object(overlay, "start_child") as start:
            self.ui._poll_status()
            self.assertEqual(self.ui.status.caption, "请扫码")
            self.ui._open_panel()
            self.ui._open_qq_login()
            self.publish("idle", "online")
            self.ui._poll_status()
        self.assertEqual(attempted, [])
        self.assertEqual([c.args[-1] for c in start.call_args_list], ["panel", "qq-login"])
        self.assertEqual(self.ui.status.caption, "待机")
        self.assertEqual(self.ui.status.qq_link, "online")

    def test_a_failed_refresh_cannot_kill_later_ticks(self):
        self.publish("offline", "scan")
        self.ui._show_bubble.side_effect = [ImportError("unavailable"), None]
        with self.assertLogs(overlay.__name__, "WARNING") as log:
            self.ui._poll_status()
        self.assertNotIn("unavailable", "".join(log.output))
        self.assertNotIn("scan", self.ui._qq_notice_shown)
        self.ui.root.after.assert_called_once_with(1000, self.ui._poll_status)
        self.ui.root.after.call_args.args[1]()
        self.assertEqual(self.ui._show_bubble.call_count, 2)
        self.assertEqual(self.ui._qq_notice_shown, {"scan"})
        self.publish("idle", "online")
        self.ui.root.after.call_args.args[1]()
        self.ui.root.after.assert_called_with(500, self.ui._poll_status)
        self.assertFalse(self.ui._poll_failed)
        self.assertEqual(self.ui.status.caption, "待机")

    def test_transient_incomplete_file_does_not_flash_waiting_or_hide_actual_logout(self):
        self.publish("idle", "online")
        self.ui._poll_status()
        (self.home / "status.json").write_text("{", encoding="utf-8")
        for _ in range(2):
            self.ui._poll_status()
            self.assertEqual(self.ui.status.activity, "idle")
        self.ui._poll_status()
        self.assertEqual(self.ui.status.activity, "offline")
        self.publish("idle", "online")
        self.ui._poll_status()
        self.publish("offline", "manual")
        self.ui._poll_status()
        self.assertEqual(self.ui.status.caption, "需要验证")

    def test_journal_launch_errors_are_visible_and_retryable_for_both_hosts(self):
        for host in ("codex", "deepseekharness"):
            self.ui.host = host
            with patch.object(overlay, "start_child", side_effect=OSError("sensitive path")):
                self.ui._open_panel()
            self.assertIn("手记", self.ui._launch_error)
            self.assertNotIn("sensitive", self.ui._launch_error)
            with patch.object(overlay, "start_child") as spawn:
                self.ui._open_panel()
                self.ui._open_panel()
                spawn.assert_called_once_with(self.home, host, "panel")
                spawn.return_value.poll.return_value = 1
                self.ui._check_window("panel", spawn.return_value, 0)
                self.assertIn("重试", self.ui._launch_error)
                self.assertNotIn("panel", self.ui._pending_windows)

    def test_launcher_scopes_the_child_and_has_no_arbitrary_action(self):
        with patch("desktop_pet.launcher.subprocess.Popen") as popen:
            start_child(self.home, "codex", "panel")
            argv = popen.call_args.args[0]
            self.assertEqual(argv[1:], ["-m", "desktop_pet", "--host", "codex", "--home",
                                        str(self.home), "panel"])
            self.assertNotIn("shell", popen.call_args.kwargs)
            with self.assertRaises(ValueError):
                start_child(self.home, "codex", "../other")
            self.assertEqual(popen.call_count, 1)


class JournalIconTests(unittest.TestCase):
    def test_every_icon_size_is_decodable_and_each_pet_has_its_own_icon(self):
        for host in ("codex", "deepseekharness"):
            with Image.open(BytesIO(journal_icon.favicon(host))) as ico:
                self.assertEqual(ico.format, "ICO")
                self.assertEqual(ico.ico.sizes(), {(s, s) for s in journal_icon.SIZES})
                for size in journal_icon.SIZES:
                    im = ico.ico.getimage((size, size))
                    self.assertEqual(im.size, (size, size))
                    self.assertLess(im.getpixel((0, 0))[3], 90)
                    self.assertEqual(im.getpixel((size // 2, size // 2))[3], 255)
        self.assertNotEqual(journal_icon.png_icon("codex", 40), journal_icon.png_icon("deepseekharness", 40))

    def test_browser_serves_distinct_favicon_without_exposing_private_data(self):
        with TemporaryDirectory() as tmp, panel.PanelServer(Path(tmp), initial_settings("codex")) as server:
            worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            try:
                for path in ("/journal.ico", "/favicon.ico"):
                    conn = HTTPConnection(server.address, timeout=3)
                    conn.request("GET", path)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Content-Type"), "image/x-icon")
                    self.assertEqual(response.read(), journal_icon.favicon("codex"))
                    conn.close()
                self.assertFalse(server.ready)
            finally:
                server.shutdown()
                worker.join(timeout=2)

    def test_only_a_new_matching_window_receives_icons_and_dpi_changes_recreate_them(self):
        watch = object.__new__(journal_icon.EdgeWindowIcon)
        watch.api = Mock()
        watch.api.GetDpiForWindow.return_value = 120
        watch.api.GetSystemMetricsForDpi.side_effect = lambda metric, dpi: (16 if metric == 49 else 32) * dpi // 96
        watch.api.CreateIconFromResourceEx.side_effect = [201, 202, 301, 302]
        watch.original = {11}
        watch._windows = Mock(return_value={11, 12, 13})
        watch._is_journal = Mock(side_effect=lambda w: w == 13)
        watch.limit = float("inf")
        watch.window = None
        watch.next_check = 0
        watch.host = "deepseekharness"
        watch.owned = {}
        native = {0: 41, 1: 42}

        def dispatch(msg, kind, value):
            current = native[kind]
            if msg == 0x80:
                native[kind] = value
            return current

        watch._message = dispatch
        watch.update()
        self.assertEqual(watch.window, 13)
        self.assertEqual([v[1] for v in watch.owned.values()], [20, 40])
        watch.next_check = 0
        watch.update()
        self.assertEqual(watch.api.CreateIconFromResourceEx.call_count, 2)
        watch.api.GetDpiForWindow.return_value = 144
        watch.next_check = 0
        watch.update()
        self.assertEqual([v[1] for v in watch.owned.values()], [24, 48])
        watch.close()
        self.assertEqual(native, {0: 41, 1: 42})
        self.assertEqual({call.args[0] for call in watch.api.DestroyIcon.call_args_list}, {201, 202, 301, 302})
