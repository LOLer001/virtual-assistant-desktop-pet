from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from desktop_pet import desktop_screensense, storyboard
from desktop_pet.desktop_screensense import VisualLine


def _sheet() -> bytes:
    image = Image.new("RGB", (768, 474), "magenta")
    for slot, color in enumerate(("red", "lime", "blue")):
        left, top = (slot % 2) * 384, (slot // 2) * 237
        image.paste(color, (left, top, left + 384, top + 216))
    with BytesIO() as output:
        image.save(output, "JPEG")
        return output.getvalue()


class StoryboardOcrTests(unittest.TestCase):
    def test_ocr_reads_only_sample_cells_and_maps_text_to_original_times(self):
        def recognize(montage):
            self.assertEqual(montage.size, (768, 1336))
            self.assertEqual(montage.getpixel((380, 440)), (255, 255, 255))
            for y, channel in ((80, 0), (550, 1), (1100, 2)):
                color = montage.getpixel((380, y))
                self.assertEqual(max(color), color[channel])
            height = montage.height
            return (
                VisualLine("可见片名", 0.1, 50 / height, 0.4, 20 / height),
                VisualLine("不应跨帧", 0.1, 420 / height, 0.4, 25 / height),
                VisualLine("第二帧文字", 0.1, 480 / height, 0.4, 20 / height),
                VisualLine("手机号：&#49;23456789", 0.1, 970 / height, 0.4, 20 / height),
                VisualLine("00 卜 《", 0.1, 1030 / height, 0.4, 20 / height),
            )

        with (patch.object(storyboard.sys, "platform", "win32"),
              patch.object(desktop_screensense, "_recognize_visual", side_effect=recognize) as ocr):
            result = storyboard.read_frame_text(_sheet(), (8, 34, 72))
        self.assertEqual(result, "00:08 画面文字：可见片名\n00:34 画面文字：第二帧文字")
        ocr.assert_called_once()

    def test_invalid_jpeg_or_sample_times_skip_ocr(self):
        with (patch.object(storyboard.sys, "platform", "win32"),
              patch.object(desktop_screensense, "_recognize_visual") as ocr):
            for image, timestamps in ((b"bad JPEG", (8, 34, 72)), (_sheet(), (8, 34)),
                                      (_sheet(), (8, 8, 72)), (_sheet(), (True, 34, 72))):
                with self.subTest(timestamps=timestamps):
                    self.assertEqual(storyboard.read_frame_text(image, timestamps), "")
        ocr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
