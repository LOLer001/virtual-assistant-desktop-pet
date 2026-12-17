from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from desktop_pet.avatar import STYLES, make_avatar, preview_avatar
from desktop_pet.stickers import STICKER_LIMIT, STICKER_SIZE


class AvatarTests(unittest.TestCase):
    def test_both_characters_have_distinct_opaque_portraits_and_matching_previews(self):
        seen = set()
        for character in ("大肥鱼", "白龙娘"):
            self.assertEqual(make_avatar(character), make_avatar(character, "默认"))
            for style in STYLES:
                with self.subTest(character=character, style=style):
                    png = make_avatar(character, style)
                    self.assertLessEqual(len(png), 2 * 1024 * 1024)
                    thumb = preview_avatar(png)
                    self.assertLessEqual(len(thumb), STICKER_LIMIT)
                    with Image.open(BytesIO(png)) as full, Image.open(BytesIO(thumb)) as small:
                        self.assertEqual((full.format, full.size, full.mode), ("PNG", (512, 512), "RGB"))
                        self.assertEqual((small.format, small.size), ("PNG", (STICKER_SIZE, STICKER_SIZE)))
                        self.assertEqual(small.tobytes(), full.resize(small.size, Image.Resampling.LANCZOS).tobytes())
                        # A missing/empty sprite would leave only the backdrop at face level.
                        center = small.crop((56, 56, 136, 136))
                        self.assertGreater(len(center.getcolors(maxcolors=80 * 80)), 500)
                    seen.add(thumb)
        self.assertEqual(len(seen), 2 * len(STYLES))

    def test_untrusted_character_or_style_is_not_used_as_a_path(self):
        with patch("desktop_pet.avatar.Image.open") as read:
            for character, style in (("../foo", "默认"), ("大肥鱼", "https://example.com/"),
                                     ("白龙娘", "../../other"), ("", "开心")):
                with self.assertRaises(ValueError):
                    make_avatar(character, style)
            read.assert_not_called()

    def test_preview_rejects_invalid_input(self):
        wrong_size = BytesIO()
        Image.new("RGB", (16, 16)).save(wrong_size, format="PNG")
        for image in (b"not a png", b"\x89PNG\r\n\x1a\n", wrong_size.getvalue(), bytes(2_100_000)):
            with self.assertRaises(ValueError):
                preview_avatar(image)
