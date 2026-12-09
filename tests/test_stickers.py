from io import BytesIO
import unittest

from PIL import Image

from desktop_pet.stickers import STICKER_LIMIT, STICKER_MOODS, STICKER_SIZE, sticker_for


class StickerTests(unittest.TestCase):
    def test_each_character_has_six_distinct_transparent_stickers(self):
        characters = set()
        for host in ("deepseekharness", "codex"):
            for mood in STICKER_MOODS:
                with self.subTest(host=host, mood=mood):
                    sticker = sticker_for(host, mood)
                    self.assertIsInstance(sticker, bytes)
                    self.assertLessEqual(len(sticker), STICKER_LIMIT)
                    with Image.open(BytesIO(sticker)) as image:
                        self.assertEqual(image.format, "PNG")
                        self.assertEqual(image.mode, "RGBA")
                        self.assertEqual(image.size, (STICKER_SIZE, STICKER_SIZE))
                        self.assertEqual(image.getchannel("A").getextrema(), (0, 255))
                    self.assertNotIn(sticker, characters)
                    characters.add(sticker)

    def test_stickers_use_only_configured_hosts_and_moods(self):
        self.assertIsNone(sticker_for("other", "happy"))
        self.assertIsNone(sticker_for("codex", "../../secrets"))
        self.assertIsNone(sticker_for("codex", None))
