import json
from concurrent.futures import Future
from collections import deque
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from desktop_pet.overlay import (
    PetOverlay, _advance_walk, _desktop_animations, _DesktopOverlay, _frame_image, _idle_thought,
    _look_direction, _native_animations, _walk_cycle, read_status,
)


class OverlayStatusTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def write_status(self, **fields):
        (self.home / "status.json").write_text(json.dumps(fields), encoding="utf-8")

    def test_blank_and_incomplete_status_initially_shows_waiting(self):
        self.assertEqual(read_status(self.home).activity, "offline")
        (self.home / "status.json").write_text("{", encoding="utf-8")
        self.assertEqual(read_status(self.home).activity, "offline")

    def test_waiting_configuration_uses_chinese_labels(self):
        self.write_status(
            activity="waiting_configuration",
            detail="请先配置连接到 OneBot 的 QQ 号和配对私聊 QQ 号",
        )
        status = read_status(self.home)
        self.assertEqual(status.caption, "等待配置")
        self.assertEqual(status.detail, "请填写机器人 QQ 号和接收私聊的 QQ 号。")

        self.write_status(activity="waiting_configuration", detail="缺少模型密钥 DEEPSEEK_API_KEY")
        self.assertEqual(read_status(self.home).detail, "请先配置模型密钥。")

    def test_unknown_identifier_uses_chinese_fallback(self):
        self.write_status(activity="unexpected_internal_state")
        status = read_status(self.home)
        self.assertEqual(status.activity, "unknown")
        self.assertEqual(status.caption, "状态待确认")

    def test_watching_state_exposes_title_and_work_link(self):
        self.write_status(
            host="deepseekharness", activity="watching", detail="My First Weekend Vlog",
            url="https://www.bilibili.com/video/BV1234567890",
            updated_at="2026-12-09T10:30:00+08:00",
        )
        status = read_status(self.home)
        self.assertEqual(status.pet, "dafeiyu")
        self.assertEqual(status.name, "大肥鱼")
        self.assertEqual(status.caption, "正在看视频")
        self.assertEqual(status.detail, "My First Weekend Vlog")
        self.assertEqual(status.url, "https://www.bilibili.com/video/BV1234567890")
        self.assertTrue(status.updated)

    def test_previous_activity_is_removed_when_service_stops(self):
        self.write_status(
            host="codex", pet="bailong", name="小白", service_pid=1234,
            activity="watching", detail="旧视频", url="https://www.bilibili.com/",
        )
        with patch("desktop_pet.overlay._process_alive", return_value=False):
            status = read_status(self.home)
        self.assertEqual(status.activity, "stopped")
        self.assertEqual(status.name, "小白")
        self.assertNotIn("旧视频", status.detail)
        self.assertEqual(status.url, "")

    def test_unknown_state_keeps_real_caption_and_rejects_non_web_link(self):
        self.write_status(activity="整理工作", detail="一个状态", url="file:///private")
        status = read_status(self.home)
        self.assertEqual(status.caption, "整理工作")
        self.assertEqual(status.url, "")


class OverlayAnimationTests(unittest.TestCase):
    def test_loads_codex_v1_and_v2_frames_with_matching_timing(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            for version, extension, height in ((1, "png", 1872), (2, "webp", 2288)):
                with self.subTest(version=version):
                    filename = f"spritesheet.{extension}"
                    manifest = {"spritesheetPath": filename}
                    if version == 2:
                        manifest["spriteVersionNumber"] = 2
                    (folder / "pet.json").write_text(json.dumps(manifest), encoding="utf-8")
                    atlas = Image.new("RGBA", (1536, height))
                    atlas.paste("red", (40, 50, 130, 180))
                    atlas.paste("blue", (232, 50, 322, 180))
                    atlas.paste("yellow", (40, 258, 130, 388))
                    atlas.paste("orange", (232, 258, 322, 388))
                    atlas.paste("green", (40, 466, 130, 596))
                    if version == 2:
                        atlas.paste("red", (40, 208 * 9 + 50, 130, 208 * 9 + 180))
                        atlas.paste("blue", (40, 208 * 10 + 50, 130, 208 * 10 + 180))
                    atlas.save(folder / filename)

                    actions = _desktop_animations(folder, 172, Image)
                    self.assertEqual(len(actions["idle"].frames), 2)
                    self.assertEqual(actions["idle"].index(0.27, 1), 0)
                    self.assertEqual(actions["idle"].index(0.30, 1), 1)
                    self.assertEqual(actions["idle"].index(0.40, 1), 0)
                    self.assertNotEqual(actions["running-left"].frames[0].tobytes(),
                                        actions["running-right"].frames[0].tobytes())
                    if version == 2:
                        self.assertNotEqual(actions["look-0"].frames[0].tobytes(), actions["look-8"].frames[0].tobytes())
                    else:
                        self.assertNotIn("look-0", actions)

    def test_native_atlas_uses_declared_frame_ids_directions_and_durations(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            animation = {"frames": [["feet", 2], ["feet", 7]], "times": [30, 42.5], "loop": True}
            manifest = {
                "version": 4, "atlases": {"feet": {"columns": 2, "frames": [7, 2]}},
                "clips": {"right": animation, "left": animation, "think": {**animation, "loop": False, "hold": True}},
            }
            (folder / "manifest.v4.json").write_text(json.dumps(manifest), encoding="utf-8")
            tiles = Image.new("RGBA", (384, 192))
            tiles.paste("red", (30, 44, 48, 100))
            tiles.paste("blue", (232, 44, 268, 100))
            tiles.save(folder / "feet-192.webp", lossless=True)

            actions = _native_animations(folder, 208, Image)
            right, left = actions["walk-right"], actions["walk-left"]
            self.assertEqual(right.ends_ms, (30, 72.5))
            self.assertEqual(right.frames[0].getbbox(), (40, 60, 76, 116))
            self.assertEqual(left.frames[0].getbbox(), (116, 60, 152, 116))
            self.assertEqual(right.index(0.1, 1), 0)
            self.assertEqual(actions["native-think"].index(1, 1), 1)
            self.assertTrue(actions["native-think"].hold)

    def test_look_direction_starts_up_and_proceeds_clockwise(self):
        vectors = [(0, -80), (33, -80), (80, 0), (0, 80), (-80, 0), (-33, -80)]
        self.assertEqual([_look_direction(*vector) for vector in vectors], [0, 1, 4, 8, 12, 15])
        self.assertIsNone(_look_direction(10, 3))
        self.assertIsNone(_look_direction(1000, 0))

    def test_busy_pose_and_movement_take_priority_over_ambient_expression(self):
        overlay = PetOverlay.__new__(PetOverlay)
        overlay.status = Mock(activity="watching")
        overlay.animations = {"native-peek": Mock()}
        overlay.drag = overlay.bubble = overlay.desktop = None
        overlay.idle_motion = ("native-dance", 99)
        overlay._travel_step = Mock(return_value=None)
        overlay._idle_pose = Mock(return_value="native-dance")

        self.assertEqual(overlay._activity_pose(0.03, 20), ("native-peek", 1.0))
        self.assertIsNone(overlay.idle_motion)
        overlay.status.activity = "idle"
        overlay.bubble = Mock()
        self.assertEqual(overlay._activity_pose(0.03, 21), ("idle", 1.0))
        overlay.bubble = None
        overlay._travel_step.return_value = ("walk-left", 1.0)
        self.assertEqual(overlay._activity_pose(0.03, 22), ("walk-left", 1.0))
        overlay._idle_pose.assert_not_called()

    def test_rejects_atlas_path_outside_the_character_directory(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "pet.json").write_text('{"spritesheetPath":"../spritesheet.webp"}', encoding="utf-8")
            self.assertEqual(_desktop_animations(folder, 172, Image), {})

    def test_custom_walk_uses_every_pose_and_mirrors_for_left_travel(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "walk-cycle.webp"
            atlas = Image.new("RGBA", (1536, 208))
            for index in range(8):
                x = index * 192 + 30 + index
                atlas.paste("blue", (x, 35, x + 40, 193))
            atlas.save(path, lossless=True)

            actions = _walk_cycle(folder, 172, Image)
            right, left = actions["walk-right"], actions["walk-left"]
            self.assertEqual(len({frame.tobytes() for frame in right.frames}), 8)
            self.assertEqual(right.ends_ms[-1], 880)
            for left_frame, right_frame in zip(left.frames, right.frames):
                self.assertEqual(left_frame.tobytes(), right_frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes())

            atlas.paste((0, 0, 0, 0), (0, 0, 192, 208))
            atlas.save(path, lossless=True)
            self.assertEqual(_walk_cycle(folder, 172, Image), {})

    def test_custom_run_cycle_uses_a_distinct_faster_gait(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            atlas = Image.new("RGBA", (1536, 208))
            for index in range(8):
                x = index * 192 + 30 + index
                atlas.paste("blue", (x, 35, x + 40, 193))
            atlas.save(folder / "run-cycle.webp", lossless=True)

            actions = _walk_cycle(folder, 172, Image, running=True)
            self.assertEqual(set(actions), {"running-left", "running-right"})
            self.assertEqual(actions["running-right"].ends_ms[-1], 720)
            self.assertEqual(_walk_cycle(folder, 172, Image), {})

    def test_shipped_gaits_have_distinct_ground_contact_and_settle_on_landings(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        walk = _walk_cycle(folder, 172, Image)["walk-right"]
        run = _walk_cycle(folder, 172, Image, running=True)["running-right"]
        walk_feet = [frame.getchannel("A").getbbox()[3] for frame in walk.frames]
        run_feet = [frame.getchannel("A").getbbox()[3] for frame in run.frames]
        self.assertLessEqual(max(walk_feet) - min(walk_feet), 1)
        self.assertEqual(run.gait.airborne, (3, 7))
        self.assertTrue(all(run_feet[pose] < max(walk_feet) - 10 for pose in run.gait.airborne))
        for animation, desired in ((walk, 160), (run, 360)):
            gait = animation.gait
            stop = gait.stop_after(desired, desired)
            self.assertIsNotNone(stop)
            self.assertLessEqual(gait.distance(stop), desired)
            self.assertIn(animation.index(stop, 1), (1, 5))
            self.assertAlmostEqual(gait.distance(gait.cycle_seconds * 2), gait.anchors[-1] * 2)
        self.assertGreater(run.gait.distance(0.8), walk.gait.distance(0.8) * 1.7)

    def test_shipped_walk_has_no_transparent_slit_at_the_far_shoulder(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        frames = _walk_cycle(folder, PetOverlay.ART, Image)["walk-right"].frames
        for number, frame in enumerate(frames, start=1):
            # At the desktop rendering scale, this band crosses the upper sleeve and bodice.
            shoulder = frame.getchannel("A").crop((83, 96, 123, 116))
            pixels = shoulder.load()
            split_rows = 0
            for y in range(shoulder.height):
                solid = [x for x in range(shoulder.width) if pixels[x, y] >= 128]
                split = any(right - left > 1 for left, right in zip(solid, solid[1:]))
                split_rows = split_rows + 1 if split else 0
                self.assertLess(split_rows, 3, f"walk frame {number} shows a gap above the forearm")

    def test_shipped_walk_preserves_the_pose_outside_the_visible_far_palm(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        with Image.open(folder / "walk-cycle.webp") as sheet:
            protected = sheet.convert("RGBA")
        # Each pose matches babc05f outside the exposed palm tip.
        for index in range(2, 7):
            x = index * 192
            protected.paste((0, 0, 0, 0), (x + 133, 143, x + 148, 153))
        self.assertEqual(sha256(protected.tobytes()).hexdigest(),
                         "9a40ee4bbcbeb532c892d82af637b11660f5a4f53ebedfe1503f1b191895ca80")

    def test_shipped_walk_balances_visible_palm_sizes_and_keeps_opposing_sweeps(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        walk = _walk_cycle(folder, PetOverlay.ART, Image)["walk-right"]

        def palm(pixels, box, red_green, green_blue):
            left, top, right, bottom = box
            remaining = set()
            for y in range(top, bottom):
                for x in range(left, right):
                    red, green, blue, alpha = pixels[x, y]
                    if alpha >= 160 and red >= 150 and red - green >= red_green and green - blue >= green_blue:
                        remaining.add((x, y))
            largest = []
            # Isolate the main patch of skin from similarly colored dress trim.
            while remaining:
                region = [remaining.pop()]
                queue = deque(region)
                while queue:
                    x, y = queue.popleft()
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            neighbor = x + dx, y + dy
                            if neighbor in remaining:
                                remaining.remove(neighbor)
                                region.append(neighbor)
                                queue.append(neighbor)
                if len(region) > len(largest):
                    largest = region
            self.assertTrue(largest, "Both palms should be visible in these frames")
            return largest

        hands = []
        for index, frame in enumerate(walk.frames[2:7], start=2):
            pixels = frame.load()
            outer = palm(pixels, (63, 111, 100, 133), 12, 3)
            # The original far palm has a paler skin tone than the outside hand.
            inner = palm(pixels, (109, 115, 126, 124), 8, 2)
            if index in (3, 4, 5):
                self.assertGreaterEqual(len(inner), len(outer) * 0.4, f"walk frame {index + 1} has a tiny far palm")
                self.assertLessEqual(len(inner), len(outer) * 0.75, f"walk frame {index + 1} has an oversized far palm")
            hem = max(x for x in range(107, 133) for y in range(126, 134) if pixels[x, y][3] >= 128)
            self.assertLessEqual(max(x for x, _ in inner), hem + 2)
            hands.append((sum(x for x, _ in outer) / len(outer),
                          sum(x for x, _ in inner) / len(inner)))
        for number, ((outer, inner), (next_outer, next_inner)) in enumerate(zip(hands, hands[1:]), start=3):
            self.assertLess((next_outer - outer) * (next_inner - inner), 0,
                            f"walk frames {number} and {number + 1} must show opposite wrist sweeps")

    def test_shipped_walk_restores_the_historical_far_cuff_sequence(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        walk = _walk_cycle(folder, PetOverlay.ART, Image)["walk-right"]
        exposed = []
        for frame in walk.frames:
            pixels = frame.load()
            palm = 0
            for y in range(115, 124):
                for x in range(109, 126):
                    red, green, blue, alpha = pixels[x, y]
                    if alpha >= 160 and red >= 150 and red - green >= 12 and green - blue >= 3:
                        palm += 1
            exposed.append(palm)

        # In 4cbdfb8 the far hand emerges on pose 3, then slips behind the skirt on pose 8.
        self.assertEqual([exposed[index] for index in (0, 1, 7)], [0, 0, 0])
        self.assertGreaterEqual(min(exposed[2:7]), 1)
        peak = max(exposed[3:6])
        self.assertGreaterEqual(min(exposed[3:6]), 4)
        self.assertLess(max(exposed[2], exposed[6]), peak)

    def test_shipped_walk_far_palm_rounds_into_the_cuff(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        walk = _walk_cycle(folder, PetOverlay.ART, Image)["walk-right"]
        for number, frame in enumerate(walk.frames[3:6], start=4):
            alpha = frame.getchannel("A").load()
            # Check the palm contour after the Windows sprite's transparency threshold.
            edge = [max(x for x in range(106, 126) if alpha[x, y] >= 128) for y in range(117, 124)]
            self.assertLessEqual(max(abs(b - a) for a, b in zip(edge, edge[1:])), 1,
                                 f"walk frame {number} shows a pointed tip on the palm")

    def test_shipped_walk_far_sleeve_runs_straight_from_the_rear_shoulder(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        with Image.open(folder / "walk-cycle.webp") as sheet:
            alpha = sheet.convert("RGBA").getchannel("A").load()
            for index in range(2, 7):
                offset = index * 192
                edge = [max(x for x in range(121, 157) if alpha[offset + x, y] >= 128)
                        for y in range(124, 143)]
                if index in (3, 4, 5):
                    self.assertLessEqual(max(edge[:5]), 131, f"walk frame {index + 1} has a forward shoulder")
                sleeve_edge = edge[7:]
                self.assertLessEqual(max(b - a for a, b in zip(sleeve_edge, sleeve_edge[1:])), 1,
                                     f"walk frame {index + 1} shows a kink above the cuff")

    def test_shipped_walk_inner_sleeve_edge_keeps_its_navy_color(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        walk = _walk_cycle(folder, PetOverlay.ART, Image)["walk-right"]
        for number, frame in enumerate(walk.frames, start=1):
            pixels = frame.load()
            pale_rows = 0
            # Sample the outside edge above the cuff, where light apron pixels used to show through.
            for y in range(107, 113):
                edge = max((x for x in range(108, 130) if pixels[x, y][3] >= 128), default=0)
                if edge and pixels[edge, y][0] >= 140:
                    pale_rows += 1
            self.assertLess(pale_rows, 2, f"walk frame {number} shows a pale fringe on the sleeve")

    def test_shipped_walk_renders_original_upper_body_positions_at_original_cadence(self):
        folder = Path(__file__).resolve().parents[1] / "desktop_pet" / "assets" / "dafeiyu"
        walk = _walk_cycle(folder, PetOverlay.ART, Image)["walk-right"]
        self.assertEqual(walk.ends_ms, tuple(range(110, 881, 110)))
        with Image.open(folder / "walk-cycle.webp") as sheet:
            for index, rendered in enumerate(walk.frames):
                source = sheet.crop((192 * index, 0, 192 * (index + 1), 208))
                native = _frame_image(source, PetOverlay.ART, Image)
                box = (0, 0, native.width, 103)
                self.assertEqual(rendered.crop(box).tobytes(), native.crop(box).tobytes(),
                                 f"walk frame {index + 1} shifts or stretches its shoulders")

    def test_rice_variety_occurs_independently_of_other_idle_actions(self):
        overlay = PetOverlay.__new__(PetOverlay)
        overlay.status = Mock(pet="dafeiyu")
        overlay.hovered = False
        overlay.idle_motion = None
        overlay.next_idle_motion = 0
        overlay.last_idle_motion = "native-eat"
        overlay.desktop = Mock()
        overlay.animations = {pose: Mock(ends_ms=(1100,))
                              for pose in ("native-eat", "native-meal-break", "native-stretch")}

        with patch("desktop_pet.overlay.random", return_value=0.39):
            self.assertEqual(overlay._idle_pose(100), "native-meal-break")
            self.assertEqual(overlay._idle_pose(100.3), "native-meal-break")
            overlay.desktop.record_rice.assert_called_once_with()
        with patch("desktop_pet.overlay.random", return_value=0.41):
            self.assertEqual(overlay._idle_pose(130), "native-stretch")

    def test_automatic_travel_waits_until_rice_animation_finishes(self):
        overlay = PetOverlay.__new__(PetOverlay)
        overlay.desktop = overlay.drag = overlay.bubble = None
        overlay.manual_travel = False
        overlay.travel_target = None
        overlay.next_roam = 100
        overlay.idle_motion = ("native-eat", 105)
        overlay._can_roam = Mock(return_value=True)
        overlay._start_travel = Mock()
        overlay.next_pace = "walk"

        self.assertIsNone(overlay._travel_step(104, 0.01))
        overlay._start_travel.assert_not_called()
        self.assertIsNone(overlay._travel_step(106, 0.01))
        overlay._start_travel.assert_called_once_with("walk")

    def test_fractional_travel_never_crosses_its_destination(self):
        self.assertEqual(_advance_walk(10, 0.25, 0.0), (0, 0.25))
        self.assertEqual(_advance_walk(10, 0.75, 0.25), (1, 0.0))
        self.assertEqual(_advance_walk(-2, 8.0, 0.25), (-2, 0.0))

    def test_moves_real_window_position_at_two_speeds_and_pauses_on_hover(self):
        overlay = PetOverlay.__new__(PetOverlay)
        overlay.animations = {"running-left": Mock(), "running-right": Mock()}
        overlay.root = Mock()
        overlay.root.winfo_x.return_value = 240
        overlay.root.winfo_y.return_value = 130
        overlay.roam_enabled = Mock()
        overlay.roam_enabled.get.return_value = True
        overlay.status = Mock(activity="idle")
        overlay.drag = overlay.bubble = overlay.desktop = None
        overlay.hovered = overlay.manual_travel = False
        overlay.travel_target = 440
        overlay.travel_direction = "right"
        overlay.travel_remainder = 0.0
        overlay.travel_pace = "walk"

        with patch("desktop_pet.overlay._place") as place:
            self.assertEqual(overlay._travel_step(123, 0.1), ("running-right", 0.78))
            place.assert_called_with(overlay.root, 246, 130)
            overlay.travel_pace = "run"
            self.assertEqual(overlay._travel_step(124, 0.1), ("running-right", 1.25))
            place.assert_called_with(overlay.root, 251, 130)
            overlay.hovered = True
            self.assertIsNone(overlay._travel_step(125, 0.1))
            self.assertIsNone(overlay.travel_target)
            self.assertEqual(place.call_count, 2)


class DesktopNoticeTests(unittest.TestCase):
    def setUp(self):
        self.desktop = _DesktopOverlay.__new__(_DesktopOverlay)
        self.desktop.root = Mock()
        self.desktop.controller = Mock()
        self.desktop.journal = Mock()
        self.desktop._ready = Mock(return_value=True)
        self.desktop._show_thought = Mock(return_value=True)
        self.desktop._submit = Mock()
        self.desktop._hide_thought = Mock()
        self.desktop.intent = None
        self.desktop.manual_at = None
        self.desktop.manual_target = None
        self.desktop.menu_target = None
        self.desktop.retry_observation = False
        self.desktop.manual_retry = False
        self.desktop.pet = Mock()
        self.desktop.job = None
        self.desktop.closed = False
        self.desktop.manager = None
        self.desktop.epoch = 0
        self.desktop.next_check = 900
        self.desktop.next_notice = 900
        self.desktop.next_idle_thought = 900
        self.desktop.journal_writes = deque()
        self.desktop.thought = Mock()
        self.desktop.expires_at = 900
        self.nudge = Mock(text="我想用计算器验算一下。", app_id="calculator", source_window=0)
        self.future = Future()
        self.future.set_result(self.nudge)

    def test_launch_waits_for_visible_announcement_and_can_be_cancelled(self):
        self.desktop._complete("observe", self.future, 100)
        self.desktop._show_thought.assert_called_once_with(self.nudge.text, cancellable=True)
        self.assertEqual(self.desktop.intent, (self.nudge, 102.2))
        with patch("desktop_pet.overlay.monotonic", return_value=102):
            self.desktop._tick()
        self.desktop._submit.assert_not_called()
        self.desktop.cancel()
        with patch("desktop_pet.overlay.monotonic", return_value=103):
            self.desktop._tick()
        self.desktop._submit.assert_not_called()

    def test_visible_intent_submits_one_launch_after_the_delay(self):
        self.desktop._complete("observe", self.future, 100)
        with patch("desktop_pet.overlay.monotonic", return_value=103):
            self.desktop._tick()
            self.desktop._tick()
        self.desktop._submit.assert_called_once_with("finish", self.desktop._finish_launch, self.nudge)

    def test_manual_observation_never_turns_into_a_launch(self):
        self.desktop.manual_target = Mock()
        with patch("desktop_pet.overlay.desktop_screensense.target_is_current", return_value=True):
            self.desktop._complete("manual", self.future, 100)
        self.assertIsNone(self.desktop.intent)
        self.desktop._show_thought.assert_called_once_with(self.nudge.text, cancellable=False)

    def test_pending_automatic_bubble_disappears_on_window_switch(self):
        self.nudge.source_window = 34
        with patch("desktop_pet.overlay.desktop_screensense.window_is_current", return_value=False):
            self.desktop._complete("observe", self.future, 100)
        self.desktop._show_thought.assert_not_called()
        self.assertIsNone(self.desktop.intent)

    def test_context_menu_pins_the_preceding_foreground_window(self):
        app = Mock()
        self.desktop.thought = None
        with (patch("desktop_pet.overlay.monotonic", return_value=100),
              patch("desktop_pet.overlay.desktop_screensense.foreground_target", side_effect=[app, None])):
            self.desktop.prepare_menu()
            self.desktop.observe_now()
        with patch("desktop_pet.overlay.monotonic", return_value=101):
            self.desktop._tick()
        self.desktop._submit.assert_called_once_with("manual", self.desktop.controller.observe, force=True, target=app)

    def test_context_menu_does_not_reuse_target_after_another_window_takes_focus(self):
        self.desktop.menu_target = Mock()
        self.desktop.thought = None
        with (patch("desktop_pet.overlay.monotonic", return_value=100),
              patch("desktop_pet.overlay.desktop_screensense.foreground_target", return_value=None)):
            self.desktop.prepare_menu()
            self.desktop.observe_now()
        with (patch("desktop_pet.overlay.monotonic", return_value=101),
              patch("desktop_pet.overlay.desktop_screensense.foreground_target", return_value=None)):
            self.desktop._tick()
        self.desktop._submit.assert_not_called()
        self.desktop._show_thought.assert_called_once()
        self.assertTrue(self.desktop.retry_observation)

    def test_click_after_failed_observation_retargets_instead_of_showing_status(self):
        overlay = PetOverlay.__new__(PetOverlay)
        overlay.desktop = self.desktop
        overlay.bubble = None
        overlay.dragged = False
        overlay._show_bubble = Mock()
        self.desktop.retry_observation = True
        self.desktop.thought = None
        target = Mock()
        with (patch("desktop_pet.overlay.desktop_screensense.foreground_target", return_value=target),
              patch("desktop_pet.overlay.monotonic", return_value=101)):
            overlay._release(None)
        with patch("desktop_pet.overlay.monotonic", return_value=102):
            self.desktop._tick()
        overlay._show_bubble.assert_not_called()
        self.desktop._submit.assert_called_once_with("manual", self.desktop.controller.observe, force=True, target=target)

    def test_losing_the_foreground_twice_releases_click_retry(self):
        self.desktop.manual_retry = True
        self.desktop.manual_target = Mock()
        with patch("desktop_pet.overlay.desktop_screensense.target_is_current", return_value=False):
            self.desktop._complete("manual", self.future, 100)
        self.assertFalse(self.desktop.retry_observation)
        self.assertFalse(self.desktop.manual_retry)
        self.assertNotIn("再点", self.desktop._show_thought.call_args.args[0])

    def test_auto_observation_runs_when_both_observation_and_journal_are_due(self):
        self.desktop.thought = None
        self.desktop.next_check = 100
        self.desktop.next_notice = 100
        with patch("desktop_pet.overlay.monotonic", return_value=101):
            self.desktop._tick()
        self.desktop._submit.assert_called_once_with("observe", self.desktop.controller.observe)

    def test_bilibili_thought_carries_its_verified_link_and_own_mood(self):
        self.desktop.thought = None
        event = {"id": 42, "text": "这个镜头转得漂亮。", "url": "https://www.bilibili.com/video/BV14oa961ELQ/",
                 "mood": "happy"}
        self.desktop._present_notice(event, None, 100)
        self.desktop._show_thought.assert_called_once_with(event["text"], url=event["url"], mood="happy")
        self.assertEqual(list(self.desktop.journal_writes), [(self.desktop.journal.mark_bubble, (42,), {})])
        self.desktop.journal_writes.clear()
        self.desktop._show_thought.reset_mock(return_value=True)
        self.desktop._show_thought.return_value = False
        self.desktop._present_notice({**event, "url": "https://example.com/video/BV14oa961ELQ/"}, None, 111)
        self.desktop._show_thought.assert_called_once_with(event["text"], url="", mood="happy")
        self.assertFalse(self.desktop.journal_writes)

    def test_only_records_trusted_app_description_after_actual_launch(self):
        nudge = Mock(app_id="from-catalog", text="私密窗口内容")
        self.desktop.controller.finish.return_value = "我打开了隐私应用啦。"
        self.desktop._finish_launch(nudge)
        self.desktop.journal.record.assert_called_once_with("desktop", "app_opened", "我刚才打开了一个允许使用的软件。")
        self.desktop.journal.record.reset_mock()
        self.desktop.controller.finish.return_value = "刚才没能打开应用。"
        self.desktop._finish_launch(nudge)
        self.desktop.journal.record.assert_not_called()

    def test_idle_thought_uses_saved_tone_without_repeating_previous_line(self):
        from desktop_pet.overlay import _IDLE_THOUGHTS

        first = _idle_thought("dafeiyu", {"tone_preset": "温柔", "tone": "冷淡"}, "")
        second = _idle_thought("dafeiyu", {"tone_preset": "温柔"}, first[0])
        self.assertNotEqual(first[0], second[0])
        self.assertIn(first, _IDLE_THOUGHTS["gentle"])
        self.assertIn(second, _IDLE_THOUGHTS["gentle"])


if __name__ == "__main__":
    unittest.main()
