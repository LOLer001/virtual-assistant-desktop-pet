"""Offline recovery uses synthetic accounts and never contacts a real service."""
import asyncio
from contextlib import closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from desktop_pet import cloud, cloud_node, cloud_recovery as recovery
from desktop_pet.cloud_link import LINK, LinkError
from desktop_pet.cloud_state import initialize
from desktop_pet.core import Store
from desktop_pet.settings import initial_settings, read_json, write_json


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home, self.server = root / "local", root / "remote"
        self.host = "deepseekharness"
        self.cfg = initial_settings(self.host)
        self.cfg["qq"].update(bot_id="10101", peer_id="20202")
        self.link = dict(host=self.host, node="d" * 32, target="fixture")
        for path in (self.home, self.server):
            path.mkdir()
            write_json(path / "settings.json", self.cfg)
            initialize(path, self.cfg, {})
        write_json(self.home / LINK, self.link)
        write_json(self.home / cloud.CANDIDATE, self.link)
        write_json(self.server / cloud_node.READY, {k: self.link[k] for k in ("node", "host")})
        with closing(Store(self.home / "state.sqlite3")) as db:
            db.set("desktop_choice", True)
            db.record_turn("previous desktop input", "previous desktop answer")
        with closing(Store(self.server / "state.sqlite3")) as db:
            db.set("topics", ["动画"])
            db.set("codex_reset_watch", {"enabled": True})
            db.set("operator_secret", "private fixture")
            db.record_turn("no raw question", "no raw answer")
            with db.db:
                db.db.execute("INSERT INTO memory_card(text,created_at) VALUES (?,?)", ("喜欢天文", 10))
                db.db.execute("INSERT INTO reminder(text,due_at,recurrence) VALUES (?,?,?)",
                              ("看流星", time.time() + 86400, "一次"))
        self.raw = self.checkpoint()
        # Linux CI verifies the boundaries with a test double. The Windows test
        # below also exercises the real current-user encryption and decryption.
        if os.name != "nt":
            self.enterContext(patch.object(recovery, "_encrypt", side_effect=lambda s: b"test:" + s[::-1]))
            self.enterContext(patch.object(recovery, "_decrypt", side_effect=lambda s: s[5:][::-1]))
        self.start = self.enterContext(patch("desktop_pet.__main__._start"))
        self.stop = self.enterContext(patch("desktop_pet.__main__._stop"))
        self.check = self.enterContext(patch("desktop_pet.cloud.checked_remote", return_value=self.raw))

    def checkpoint(self):
        with patch.object(cloud_node, "DATA", self.server), patch.object(cloud_node, "healthy", return_value=True), \
                redirect_stdout(StringIO()) as stream:
            self.assertEqual(0, cloud_node.main("checkpoint"))
            return stream.getvalue().encode()

    def run_local(self, *, reachable=False, original=False):
        with patch("desktop_pet.cloud_recovery.subprocess.run") as probe:
            probe.return_value.returncode = 0 if reachable else 255
            recovery.recover(self.home, self.host, retired=True, original=original)

    def test_offline_access_never_needs_cloud_to_check_the_copy(self):
        recovery.save(self.home, self.host)
        self.assertNotIn(b"no raw", self.raw)
        self.assertNotIn(b"private fixture", self.raw)
        self.assertNotIn(b'"bot_id"', self.raw)
        self.assertNotIn(b'"peer_id"', self.raw)
        self.assertNotIn(b'"turn":', self.raw)
        self.assertNotIn("喜欢天文".encode(), (self.home / recovery.CACHE).read_bytes())
        self.check.reset_mock()
        self.assertTrue(recovery.status(self.home, self.host)["backup_verified"])
        self.assertEqual(self.raw.decode().strip(), json.dumps(recovery.read_cache(self.home, self.link),
                         ensure_ascii=False, separators=(",", ":")))
        self.check.assert_not_called()

    def test_recover_after_retirement_preserves_both_sources(self):
        recovery.save(self.home, self.host)
        self.run_local()
        self.stop.assert_called_once_with(self.home)
        self.start.assert_called_once_with(self.home, self.host, False)
        self.assertFalse((self.home / LINK).exists())
        self.assertFalse((self.home / cloud.CANDIDATE).exists())
        self.assertIs(read_json(self.home / "cloud-previous.json")["retired"], True)
        with closing(Store(self.home / "state.sqlite3")) as db:
            self.assertTrue(db.get("desktop_choice"))
            self.assertEqual(["动画"], db.get("topics"))
            self.assertTrue(db.get("codex_reset_watch")["enabled"])
            self.assertIn("previous desktop answer", str(db.history()))
            self.assertNotIn("no raw", str(db.history()))
            self.assertEqual(db.db.execute("SELECT text FROM memory_card").fetchone()[0], "喜欢天文")
            self.assertEqual(db.db.execute("SELECT text FROM reminder").fetchone()[0], "看流星")

    def test_no_confirmation_or_still_live_never_switches(self):
        recovery.save(self.home, self.host)
        with self.assertRaises(LinkError):
            recovery.recover(self.home, self.host, retired=False)
        for original in (False, True):
            with self.assertRaisesRegex(LinkError, "return-local"):
                self.run_local(reachable=True, original=original)
        self.assertTrue((self.home / LINK).exists())
        self.stop.assert_not_called()
        self.start.assert_not_called()

    def test_unreadable_cache_needs_explicit_original_data_choice(self):
        (self.home / recovery.CACHE).write_bytes(b"invalid")
        with self.assertRaises(LinkError):
            self.run_local()
        self.start.assert_not_called()
        self.stop.assert_not_called()
        self.run_local(original=True)
        self.start.assert_called_once()
        with closing(Store(self.home / "state.sqlite3")) as db:
            self.assertIsNone(db.get("topics"))
            self.assertTrue(db.get("desktop_choice"))

    def test_mismatched_persona_node_or_pair_blocks_recovery(self):
        recovery.save(self.home, self.host)
        for changed in ({"node": "f" * 32}, {"host": "codex"}):
            with self.assertRaises(LinkError):
                recovery.read_cache(self.home, {**self.link, **changed})
        self.cfg["qq"]["peer_id"] = "30303"
        write_json(self.home / "settings.json", self.cfg)
        with self.assertRaises(LinkError):
            self.run_local()
        self.stop.assert_not_called()

    def test_interruption_and_old_packets_cannot_destroy_last_good_copy(self):
        saved = recovery.save(self.home, self.host)
        original = (self.home / recovery.CACHE).read_bytes()
        for bad in (b"not json", b"{}", self.raw.replace(b'"tables":{', b'"tables":{"turn":{},')):
            self.check.return_value = bad
            self.assertFalse(asyncio.run(recovery.refresh(self.home, self.host)))
            self.assertEqual(original, (self.home / recovery.CACHE).read_bytes())
        self.check.return_value = json.dumps({**json.loads(self.raw), "saved_at": saved - 10}).encode()
        self.assertEqual(recovery.save(self.home, self.host), saved)
        self.assertEqual(original, (self.home / recovery.CACHE).read_bytes())
        self.check.side_effect = LinkError("unavailable")
        self.assertFalse(asyncio.run(recovery.refresh(self.home, self.host)))
        self.start.assert_not_called()
        self.stop.assert_not_called()

    def test_lost_return_confirmation_can_be_recovered_when_retired(self):
        recovery.save(self.home, self.host)
        write_json(self.home / LINK, {**self.link, "returning": True})
        with self.assertRaises(LinkError):
            recovery.save(self.home, self.host)
        with patch("desktop_pet.cloud_recovery.subprocess.run",
                   side_effect=subprocess.TimeoutExpired(["ssh"], 16)):
            recovery.recover(self.home, self.host, retired=True)
        self.start.assert_called_once()

    def test_bad_schema_keeps_single_owner_and_local_records(self):
        recovery.save(self.home, self.host)
        old = (self.home / recovery.CACHE).read_bytes()
        bad = json.loads(self.raw)
        bad["tables"]["reminder"]["columns"][1] = "unknown"
        self.check.return_value = json.dumps(bad).encode()
        with self.assertRaises(LinkError):
            recovery.save(self.home, self.host)
        self.assertEqual(old, (self.home / recovery.CACHE).read_bytes())
        self.start.assert_not_called()
        self.assertTrue((self.home / LINK).exists())
        with closing(Store(self.home / "state.sqlite3")) as db:
            self.assertIsNone(db.get("topics"))
            self.assertTrue(db.get("desktop_choice"))

    def test_both_personas_protect_their_own_pair(self):
        for host in ("codex", "deepseekharness"):
            self.cfg["host"] = host
            self.link["host"] = host
            for path in (self.home, self.server):
                write_json(path / "settings.json", self.cfg)
            write_json(self.home / LINK, self.link)
            write_json(self.server / cloud_node.READY, {"host": host, "node": self.link["node"]})
            self.check.return_value = self.checkpoint()
            recovery.save(self.home, host)
            self.assertTrue(recovery.status(self.home, host)["backup_verified"])
            self.assertEqual(recovery.read_cache(self.home, self.link)["host"], host)

    def test_backup_in_flight_cannot_overwrite_the_next_deployment(self):
        recovery.save(self.home, self.host)
        old = (self.home / recovery.CACHE).read_bytes()

        def delayed(*args, **kwargs):
            write_json(self.home / LINK, {**self.link, "node": "c" * 32})
            return self.raw

        self.check.side_effect = delayed
        with self.assertRaises(LinkError):
            recovery.save(self.home, self.host)
        self.assertEqual(old, (self.home / recovery.CACHE).read_bytes())
        self.assertFalse(recovery.status(self.home, self.host)["backup_verified"])
        self.stop.assert_not_called()

    def test_only_healthy_node_exports_checkpoints(self):
        with patch.object(cloud_node, "DATA", self.server), patch.object(cloud_node, "healthy", return_value=False):
            with self.assertRaises(ValueError):
                cloud_node.main("checkpoint")
