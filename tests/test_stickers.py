from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from desktop_pet.stickers import (
    STICKER_LIMIT, STICKER_MOODS, STICKER_SIZE, choose_sticker, sticker_for, sticker_mood,
)


class StickerTests(unittest.TestCase):
    def test_each_character_has_twenty_four_distinct_transparent_stickers(self):
        characters = set()
        for host in ("deepseekharness", "codex"):
            for mood in STICKER_MOODS:
                for variant in (0, 1):
                    with self.subTest(host=host, mood=mood, variant=variant):
                        sticker = sticker_for(host, mood, variant=variant)
                        self.assertIsInstance(sticker, bytes)
                        self.assertLessEqual(len(sticker), STICKER_LIMIT)
                        with Image.open(BytesIO(sticker)) as image:
                            self.assertEqual(image.format, "PNG")
                            self.assertEqual(image.mode, "RGBA")
                            self.assertEqual(image.size, (STICKER_SIZE, STICKER_SIZE))
                            self.assertEqual(image.getchannel("A").getextrema(), (0, 255))
                    characters.add(sticker)
        self.assertEqual(len(characters), 48)

    def test_stickers_use_only_configured_hosts_and_moods(self):
        self.assertIsNone(sticker_for("other", "happy"))
        self.assertIsNone(sticker_for("codex", "../../secrets"))
        self.assertIsNone(sticker_for("codex", None))

    def test_desktop_can_play_credited_gifs_and_qq_rotates_png(self):
        with patch("desktop_pet.stickers.choice", side_effect=lambda options: options[-1]):
            name, image = choose_sticker("deepseekharness", "surprised", animated=True)
            self.assertEqual(name, "fish-surprised")
            self.assertAnimated(image)
            name, image = choose_sticker("codex", "love", animated=True)
            self.assertEqual(name, "duo-heart")
            self.assertAnimated(image)
            first = choose_sticker("codex", "love")
            second = choose_sticker("codex", "love", previous=first[0])
            self.assertNotEqual(first[0], second[0])
            self.assertTrue(second[1].startswith(b"\x89PNG"))

    def test_explicit_chinese_reactions_can_be_requested(self):
        self.assertEqual(sticker_mood("发个比心表情包"), "love")
        self.assertEqual(sticker_mood("来一个震惊的表情包"), "surprised")
        self.assertIsNone(sticker_mood("给我张表情包"))

    def assertAnimated(self, data):
        with Image.open(BytesIO(data)) as image:
            self.assertEqual(image.format, "GIF")
            self.assertGreater(image.n_frames, 1)
