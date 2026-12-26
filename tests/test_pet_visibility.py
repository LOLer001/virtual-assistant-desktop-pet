"""A single assistant window stays findable without a global keyboard hook."""
from pathlib import Path
import os
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from desktop_pet import __main__ as cli
from desktop_pet import overlay, pet_visibility as visibility
from desktop_pet.settings import read_json


class PetVisibilityTests(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_manual_recall_is_one_shot_and_old_request_expires(self):
        visibility.request_recall(self.home)
        self.assertTrue(visibility.take_recall(self.home))
        self.assertFalse(visibility.take_recall(self.home))
        visibility.request_recall(self.home)
        os.utime(self.home / "pet-recall.json", (1, 1))
        self.assertFalse(visibility.take_recall(self.home))

    def test_second_launch_notifies_original_instance_without_restarting_service(self):
        with cli.instance_lock(self.home / "pet.lock") as own, patch.object(overlay, "run") as launch, \
                patch.object(cli, "_start") as start:
            self.assertTrue(own)
            cli._show(self.home, "deepseekharness")
            launch.assert_not_called()
            start.assert_not_called()
        self.assertTrue(visibility.take_recall(self.home))

    def test_recall_when_closed_opens_overlay_only_for_either_persona(self):
        for host in ("codex", "deepseekharness"):
            home = self.home / host
            with patch.object(overlay, "run") as launch, patch.object(cli, "_start") as start:
                self.assertEqual(0, cli.main(["--home", str(home), "--host", host, "recall"]))
                launch.assert_called_once_with(home, host)
                start.assert_not_called()
                self.assertTrue(visibility.take_recall(home))

    def test_manual_recall_persists_position_inside_primary_work_area(self):
        p = overlay.PetOverlay.__new__(overlay.PetOverlay)
        p.root, p.home = Mock(), self.home
        p._dismiss_bubbles, p._preview_animation, p._return_to_work_area = Mock(), Mock(), Mock()
        area = (0, 0, 1920, 1040)
        with patch.object(overlay, "_work_area", return_value=area):
            p._recall()
        x, y = p._return_to_work_area.call_args.args
        self.assertEqual({"x": x, "y": y}, read_json(self.home / "pet-position.json"))
        self.assertLess(x + p.WIDTH, area[2])
        self.assertLess(y + p.HEIGHT, area[3])
        p._dismiss_bubbles.assert_called_once()

    def test_recover_after_monitor_disconnect_without_disturbing_negative_coordinates(self):
        box = (-800, 121, -592, 347)
        self.assertIsNone(visibility.fit_position(box, (-1920, 0, 0, 1040)))
        self.assertEqual((0, 121), visibility.fit_position(box, (0, 0, 1920, 1040)))
        self.assertEqual((1712, 814), visibility.fit_position((1999, 940, 2207, 1166), (0, 0, 1920, 1040)))
        self.assertEqual((0, 0), visibility.home_position((0, 0, 100, 100), 208, 226))

    def test_transient_cover_does_not_cause_an_always_on_top_loop(self):
        guard = visibility.Obstruction()
        self.assertFalse(guard.check(0, True))
        self.assertFalse(guard.check(3, False))
        self.assertFalse(guard.check(4, True))
        self.assertTrue(guard.check(8, True))
        self.assertFalse(guard.check(200, True))
        self.assertFalse(guard.check(202, False))
        self.assertFalse(guard.check(204, True))
        self.assertTrue(guard.check(208, True))

    def test_visible_sprite_and_fullscreen_app_are_left_alone(self):
        gui = Mock()
        gui.GetForegroundWindow.return_value = 100
        gui.GetWindowRect.return_value = (0, 0, 1920, 1080)
        gui.GetClassName.return_value = "full-screen"
        monitor = (0, 0, 1920, 1080)
        rect = (300, 240, 508, 466)
        other = lambda h: os.getpid() + 42
        self.assertFalse(visibility._covered(20, rect, monitor, gui, other))
        gui.WindowFromPoint.assert_not_called()
        gui.GetWindowRect.return_value = (0, 0, 1700, 1000)
        gui.WindowFromPoint.return_value = 35
        self.assertTrue(visibility._covered(20, rect, monitor, gui, other))
        gui.WindowFromPoint.side_effect = [35, 20]
        self.assertFalse(visibility._covered(20, rect, monitor, gui, other))
