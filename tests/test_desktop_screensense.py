"""Regression checks for foreground-only ScreenSense observation and caching."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from desktop_pet import desktop_screensense as screensense


def _frame(marker: str) -> Image.Image:
    frame = Image.new("RGB", (320, 192), "white")
    draw = ImageDraw.Draw(frame)
    draw.text((90, 90), marker, fill="black")
    return frame


def _lines(text: str, lane: str = ""):
    return (screensense.VisualLine(text, .3, .5, .3, .08, lane),)


class ScreenSenseTests(unittest.TestCase):
    def setUp(self):
        self.target = screensense.WindowTarget(12, 320, "demo.exe", "Fixture")
        self.platform = patch.object(screensense, "sys", SimpleNamespace(platform="win32"))
        self.cache = patch.object(screensense, "_cache", None)
        self.platform.start()
        self.cache.start()
        self.addCleanup(self.cache.stop)
        self.addCleanup(self.platform.stop)

    def test_shell_and_focus_gap_need_an_unlocked_interactive_desktop(self):
        with (patch.object(screensense, "_on_user_desktop", return_value=True) as unlocked,
              patch.object(screensense, "win32gui", create=True) as gui):
            gui.GetForegroundWindow.return_value = 0
            self.assertTrue(screensense.on_switch_surface())
            gui.GetForegroundWindow.return_value = 123
            for label in ("Shell_TrayWnd", "WorkerW", "Progman", "MultitaskingViewFrame"):
                gui.GetClassName.return_value = label
                self.assertTrue(screensense.on_switch_surface())
            gui.GetClassName.return_value = "credential-entry"
            self.assertFalse(screensense.on_switch_surface())
            unlocked.return_value = False
            gui.GetForegroundWindow.return_value = 0
            self.assertFalse(screensense.on_switch_surface())

    def test_ocr_pipe_reuses_one_helper_and_resets_after_invalid_output(self):
        reader = screensense._OcrPipe()
        self.addCleanup(reader.close)
        first, second = Mock(), Mock()
        first.poll.return_value = second.poll.return_value = None
        first.stdout.readline.side_effect = [b"[]\n", b"[{}]\n", b"!\n"]
        second.stdout.readline.return_value = b"[]\n"
        with patch.object(reader, "_start", side_effect=[first, second]) as start:
            self.assertEqual(reader.read(b"image-a"), "[]")
            self.assertEqual(reader.read(b"image-b"), "[{}]")
            self.assertEqual(start.call_count, 1)
            self.assertNotEqual(first.stdin.write.call_args_list[0], first.stdin.write.call_args_list[1])
            self.assertIsNone(reader.read(b"unreadable"))
            self.assertIsNone(reader.process)
            first.kill.assert_called_once()
            self.assertEqual(reader.read(b"fresh"), "[]")
            self.assertEqual(start.call_count, 2)
            self.assertNotIn("fresh", repr(vars(reader)))
            reader.close()
            self.assertIsNone(reader.expiry)
            second.kill.assert_called_once()

    def test_ocr_pipe_rejects_a_truncated_response_and_no_input(self):
        reader = screensense._OcrPipe()
        self.addCleanup(reader.close)
        process = Mock()
        process.poll.return_value = None
        process.stdout.readline.return_value = b"["
        with patch.object(reader, "_start", return_value=process) as start:
            self.assertIsNone(reader.read(b""))
            start.assert_not_called()
            self.assertIsNone(reader.read(b"standalone"))
            self.assertIsNone(reader.process)
            process.kill.assert_called_once()

    def test_canvas_preview_excludes_top_and_side_controls_and_is_bounded(self):
        import io
        frame = Image.new("RGB", (1400, 840), "red")
        ImageDraw.Draw(frame).rectangle((160, 125, 1240, 770), fill="blue")
        with Image.open(io.BytesIO(screensense.observation_preview(frame))) as cropped:
            self.assertLessEqual(cropped.width, 656)
            self.assertLessEqual(cropped.height, 512)
            self.assertLess(cropped.getextrema()[0][1], 10)

    def test_motion_outside_text_does_not_invalidate_the_fact_but_a_changed_result_does(self):
        image = Image.new("RGB", (320, 240), "white")
        draw = ImageDraw.Draw(image)
        draw.text((40, 45), "first line", fill="black")
        draw.text((40, 130), "still running", fill="black")
        rows = (screensense.VisualLine("第一处", .12, .18, .2, .05),
                screensense.VisualLine("第二处", .12, .54, .2, .05))
        bands = tuple(r.strip for r in screensense._seal_rows(image, rows))
        self.assertTrue(screensense._same_bands(image, bands))
        self.assertFalse(screensense._same_bands(image, ()))
        self.assertNotIn("第一处", repr(bands))
        changed = image.copy()
        ImageDraw.Draw(changed).rectangle((10, 210, 319, 228), fill="red")
        self.assertTrue(screensense._same_bands(changed, bands))
        self.assertFalse(screensense._same_bands(changed.resize((240, 180)), bands))
        ImageDraw.Draw(changed).text((230, 130), "cancelled", fill="black")
        self.assertTrue(screensense._same_bands(changed, bands[:1]))
        self.assertFalse(screensense._same_bands(changed, bands))

    def test_band_match_still_requires_the_same_active_client(self):
        image = _frame("sample")
        band = screensense._seal_rows(image, _lines("公开段落"))[0].strip
        with (patch.object(screensense, "foreground_target", return_value=self.target) as active,
              patch.object(screensense, "_capture_visible_client", return_value=image)):
            self.assertIsNotNone(screensense.matching_frame(self.target, b"Vdifferent", bands=(band,)))
            self.assertIsNone(screensense.matching_frame(self.target, b"Vdifferent"))
            active.side_effect = [self.target, None]
            self.assertIsNone(screensense.matching_frame(self.target, b"Vdifferent", bands=(band,)))

    def test_messages_do_not_request_an_edit_position(self):
        target = screensense.WindowTarget(12, 18, "weixin.exe", "微信")
        with patch.object(screensense, "_GUI_INFO", create=True) as read:
            self.assertIsNone(screensense._edit_position(target))
            read.assert_not_called()

    def test_fine_probe_rechecks_ocr_for_small_text_changes(self):
        marker_a = _frame("payload A")
        marker_b = _frame("payload B")
        hash_a = screensense._mean_hash(marker_a)
        hash_b = screensense._mean_hash(marker_b)
        self.assertLessEqual(screensense.fingerprint_distance(hash_a, hash_b), 6)
        recognize = Mock(side_effect=[_lines("payload A"), _lines("payload B")])
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", side_effect=[marker_a, marker_a, marker_b]),
              patch.object(screensense, "_read_visual_frame", recognize)):
            first = screensense.observe_window()
            self.assertEqual(first.text, "payload A")
            self.assertIs(screensense.observe_window(), first)
            self.assertEqual(screensense.observe_window().text, "payload B")
        self.assertEqual(recognize.call_count, 2)

    def test_launch_revalidation_reads_fresh_text_even_if_image_probe_matches(self):
        frame = _frame("Fixture")
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", return_value=frame),
              patch.object(screensense, "_read_visual_frame", side_effect=[_lines("first"), _lines("updated")]) as recognize):
            self.assertEqual(screensense.observe_window().text, "first")
            self.assertEqual(screensense.observe_window(fresh=True).text, "updated")
        self.assertEqual(recognize.call_count, 2)

    def test_focus_change_during_capture_skips_ocr(self):
        with (patch.object(screensense, "_active_target", side_effect=[self.target, None]),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_read_visual_frame") as recognize):
            self.assertIsNone(screensense.observe_window())
        recognize.assert_not_called()

    def test_focus_change_during_ocr_discards_result_and_cache(self):
        with (patch.object(screensense, "_active_target", side_effect=[self.target, self.target, None]),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_read_visual_frame", return_value=_lines("fixture text"))):
            self.assertIsNone(screensense.observe_window())
        self.assertIsNone(screensense._cache)

    def test_focus_loss_clears_cached_window_text(self):
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_read_visual_frame", return_value=_lines("fixture text"))):
            observation = screensense.observe_window()
            self.assertEqual(observation.text, "fixture text")
            self.assertNotIn("fixture text", repr(observation))
        with patch.object(screensense, "_active_target", return_value=None):
            self.assertIsNone(screensense.observe_window())
        self.assertIsNone(screensense._cache)

    def test_manual_target_can_be_read_only_while_app_or_pet_is_focused(self):
        gui = Mock()
        with (patch.object(screensense, "win32gui", gui, create=True),
              patch.object(screensense, "_on_user_desktop", return_value=True),
              patch.object(screensense, "_window_target", return_value=self.target) as resolve,
              patch.object(screensense, "_is_own_window", side_effect=lambda window: window == 25)):
            gui.GetForegroundWindow.return_value = 25
            self.assertTrue(screensense.target_is_current(self.target))
            resolve.assert_called_once_with(self.target.window)
            gui.GetForegroundWindow.return_value = 31
            self.assertFalse(screensense.target_is_current(self.target))
            self.assertEqual(resolve.call_count, 1)
            gui.GetForegroundWindow.return_value = self.target.window
            resolve.return_value = screensense.WindowTarget(12, 321, "demo.exe", "Different instance")
            self.assertFalse(screensense.target_is_current(self.target))

    def test_inaccessible_image_uses_visible_text_from_same_pinned_client(self):
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_capture_client", return_value=None) as capture,
              patch.object(screensense, "_read_window_text", return_value="This is a visible paragraph") as read):
            observed = screensense.observe_window(self.target)
        read.assert_called_once_with(self.target, pinned=True)
        capture.assert_not_called()
        self.assertEqual((observed.window_id, observed.text, observed.text_origin), (12, "This is a visible paragraph", "uia"))

    def test_short_control_labels_do_not_preempt_ocr(self):
        body = "这是窗口里显示的完整测试正文"
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_read_window_text", return_value="发送\n设置"),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_read_visual_frame", return_value=_lines(body)),
              patch.object(screensense, "_capture_visible_client") as visible):
            result = screensense.observe_window(self.target)
        self.assertEqual((result.text, result.text_origin), (body, "ocr"))
        visible.assert_not_called()

    def test_visible_screen_fallback_is_manual_only_and_never_reuses_a_screenshot(self):
        body = "客户端屏幕里确实能读到测试正文"
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_read_window_text", return_value="菜单"),
              patch.object(screensense, "_capture_client", return_value=None),
              patch.object(screensense, "_capture_visible_client", return_value=_frame("Fixture")) as visible,
              patch.object(screensense, "_read_visual_frame", return_value=_lines(body))):
            self.assertEqual(screensense.observe_window().text, "菜单")
            visible.assert_not_called()
            self.assertEqual(screensense.observe_window(self.target).text, body)
            visible.assert_called_once()
        self.assertIsNone(screensense._cache)

    def test_visible_client_capture_discards_result_when_occlusion_changes(self):
        view = (0, 0, 100, 60), ((0, 0, 75, 60),)
        occluded = (0, 0, 100, 60), ((0, 0, 70, 60),)
        with (patch.object(screensense, "_physical_coordinates"),
              patch.object(screensense, "_visible_client_view", side_effect=[view, occluded]),
              patch.object(screensense, "_render_gdi", return_value=_frame("Fixture")) as render):
            self.assertIsNone(screensense._capture_visible_client(self.target, lambda: True))
        self.assertEqual(render.call_args.args[:3], (0, 100, 60))

    def test_visible_client_keeps_both_sides_of_pet_without_copying_it(self):
        covering = 85, 65, 140, 145
        boxes = screensense._exclude_overlap((0, 0, 200, 220), covering)
        self.assertCountEqual(boxes, ((0, 0, 200, 65), (0, 145, 200, 220), (0, 65, 85, 145), (140, 65, 200, 145)))
        self.assertFalse(any(screensense._box_intersection(box, covering) for box in boxes))

    def test_wechat_short_visible_messages_take_priority_over_window_toolbar(self):
        target = screensense.WindowTarget(22, 401, "weixin.exe", "微信")
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_read_window_text", return_value="窗口顶部的菜单和其他会话名称") as uia,
              patch.object(screensense, "_capture_visible_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_capture_client") as direct,
              patch.object(screensense, "_read_visual_frame", return_value=_lines("掉线了", "incoming"))):
            result = screensense.observe_window(target, include_image=True)
        self.assertEqual((result.text, result.text_origin, result.visual_lines[0].lane), ("掉线了", "ocr", "incoming"))
        self.assertTrue(result.image.startswith(b"\xff\xd8"))
        self.assertNotIn("掉线了", repr(result))
        self.assertNotIn("image=", repr(result))
        self.assertIsNone(screensense._cache)
        direct.assert_not_called()
        uia.assert_not_called()

    def test_automatic_pass_cannot_return_image_bytes(self):
        with (patch.object(screensense, "_active_target", return_value=self.target),
              patch.object(screensense, "_capture_client", return_value=_frame("Fixture")),
              patch.object(screensense, "_read_visual_frame", return_value=_lines("Visible on this window"))):
            result = screensense.observe_window(include_image=True)
        self.assertIsNone(result.image)

    def test_focus_change_during_accessibility_read_discards_text(self):
        with (patch.object(screensense, "target_is_current", side_effect=[True, False]),
              patch.object(screensense, "_capture_client", return_value=None),
              patch.object(screensense, "_read_window_text", return_value="other text")):
            self.assertIsNone(screensense.observe_window(self.target))

    def test_pinned_window_with_no_readable_contents_keeps_its_verified_title(self):
        with (patch.object(screensense, "target_is_current", return_value=True),
              patch.object(screensense, "_capture_client", return_value=None),
              patch.object(screensense, "_capture_visible_client", return_value=None),
              patch.object(screensense, "_read_window_text", return_value="")):
            observed = screensense.observe_window(self.target)
        self.assertEqual((observed.title, observed.text), ("Fixture", ""))

    def test_dense_ocr_keeps_late_rows_and_splits_real_gutters(self):
        import json
        words = [{"words": [{"text": "正文", "x": 14, "y": 8, "w": 26, "h": 15}]} for _ in range(190)]
        words.append({"words": [{"text": "左区", "x": 20, "y": 60, "w": 28, "h": 13},
                                {"text": "右区", "x": 113, "y": 60, "w": 28, "h": 13}]})
        observed = screensense._ocr_lines(json.dumps(words), Image.new("RGB", (1600, 900)), chat=False)
        self.assertEqual(len(observed), 192)
        self.assertEqual([row.text for row in observed[-2:]], ["左区", "右区"])

    def test_shorter_bubble_crop_cannot_cut_off_the_last_wrapped_line(self):
        row = screensense.VisualLine
        source = (row("第一场演出", .43, .31, .20, .024), row("临时取消了", .43, .35, .21, .024),
                  row("旁边的正文", .74, .30, .16, .035))
        box = row("第一场演出", .40, .28, .33, .13, "incoming")
        with (patch.object(screensense, "_recognize_visual", return_value=source),
              patch.object(screensense, "_chat_bubble_lines", return_value=(box,))):
            result = screensense._read_visual_frame(Image.new("RGB", (200, 100)), chat=True)
        self.assertEqual([v.text for v in result], ["第一场演出\n临时取消了", "旁边的正文"])
        self.assertEqual(result[0].lane, "incoming")

    def test_multi_scale_recheck_is_limited_to_small_message_body(self):
        row = screensense.VisualLine
        centre = row("中间有一行比较小的字", .35, .4, .33, .014)
        lines = (centre, row("左侧栏中不合格的小字", .06, .4, .2, .015),
                 row("输入区尚未发送的一行", .4, .9, .23, .016),
                 row("有颜色的气泡已经重读", .64, .5, .21, .016, "outgoing"))
        frame = Image.new("RGB", (1500, 1000))
        with patch.object(screensense, "check_passage", return_value=[centre.text]) as verify:
            result = screensense._refine_small_rows(frame, lines, None, chat=True)
        self.assertEqual(result, lines)
        verify.assert_called_once_with(frame, (centre,), [centre.text])

    def test_pointer_read_is_scoped_to_verified_foreground_client(self):
        from contextlib import nullcontext
        p = SimpleNamespace(GetForegroundWindow=lambda: 12, GetCursorPos=lambda: (350, 280),
                            WindowFromPoint=lambda _: 17, GetAncestor=lambda h, mode: 12)
        pid = Mock()
        with (patch.object(screensense, "_physical_coordinates", return_value=nullcontext()),
              patch.object(screensense, "_client_box", return_value=(100, 30, 600, 530)),
              patch.object(screensense, "win32gui", p, create=True),
              patch.object(screensense, "win32con", SimpleNamespace(GA_ROOT=2), create=True),
              patch.object(screensense, "win32process", pid, create=True)):
            pid.GetWindowThreadProcessId.return_value = (1, self.target.pid)
            self.assertEqual(screensense._pointer_position(self.target), (.5, .5))
            pid.GetWindowThreadProcessId.return_value = (1, self.target.pid + 1)
            self.assertIsNone(screensense._pointer_position(self.target))
            p.GetForegroundWindow = lambda: 19
            self.assertIsNone(screensense._pointer_position(self.target))

    def test_ocr_keeps_a_sidebar_across_a_large_gutter_separate_from_the_editor(self):
        payload = '[{"words":[{"x":6,"y":120,"w":38,"h":10,"text":"左栏"},' \
                  '{"x":195,"y":120,"w":57,"h":10,"text":"改到第二版了"}]}]'
        lines = screensense._ocr_lines(payload, Image.new("RGB", (400, 300)), chat=False)
        self.assertEqual([row.text for row in lines], ["左栏", "改到第二版了"])

    def test_normalizes_winrt_chinese_word_separators(self):
        self.assertEqual(screensense._clean_text("白 龙 娘 ， 测 试\r\nHello  world", 30),
                         "白龙娘，测试\nHello world")

    def test_wechat_color_boxes_capture_short_lines_in_transcript_order(self):
        frame = Image.new("RGB", (600, 450), (245, 245, 245))
        draw = ImageDraw.Draw(frame)
        draw.rounded_rectangle((460, 80, 540, 118), 6, fill=(157, 242, 159))
        draw.rounded_rectangle((160, 150, 300, 188), 6, fill=(238, 238, 240))
        draw.text((478, 94), "yes", fill=(0, 0, 0))
        draw.text((178, 164), "almost there", fill=(0, 0, 0))
        boxes = screensense._chat_bubble_boxes(frame)
        self.assertEqual([lane for _, lane, _ in boxes], ["outgoing", "incoming"])
        self.assertLess(boxes[0][0][1], boxes[1][0][1])


if __name__ == "__main__":
    unittest.main()
