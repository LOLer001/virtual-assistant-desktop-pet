import unittest

from desktop_pet.bubble_surface import BUBBLE_INSET, _panel_image


class BubbleSurfaceImageTests(unittest.TestCase):
    def test_rounded_stroke_has_transparent_and_partially_covered_corners(self):
        image = _panel_image(272, 96, "#182132", "#7185a1")
        self.assertEqual(image.mode, "RGBa")
        for x, y in ((0, 0), (271, 0), (0, 95), (271, 95)):
            self.assertEqual(image.getpixel((x, y)), (0, 0, 0, 0))

        alpha = image.getchannel("a")
        coverage = set(alpha.crop((0, 0, 18, 18)).tobytes())
        self.assertGreater(len(coverage - {0, 255}), 4)

    def test_outline_runs_along_every_side_and_covers_the_content_rectangle(self):
        width, height = 272, 96
        image = _panel_image(width, height, "#182132", "#7185a1")
        for point in ((width // 2, 0), (width // 2, height - 1), (0, height // 2), (width - 1, height // 2)):
            self.assertEqual(image.getpixel(point), (113, 133, 161, 255))

        left, top = BUBBLE_INSET, BUBBLE_INSET
        right, bottom = width - BUBBLE_INSET - 1, height - BUBBLE_INSET - 1
        for point in ((left, top), (right, top), (left, bottom), (right, bottom)):
            self.assertEqual(image.getpixel(point), (24, 33, 50, 255))
