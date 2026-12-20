import unittest

from desktop_pet.workflows import PUBLIC_WORK, verified_work


_VIDEO_ID = "BV1Demo00007"
_VIDEO_URL = f"https://www.bilibili.com/video/{_VIDEO_ID}"


class VerifiedWorkTests(unittest.TestCase):
    def test_keeps_video_part_url_and_media_evidence(self):
        item = verified_work({
            "id": _VIDEO_ID, "url": f"{_VIDEO_URL}?p=2", "title": "公开作品",
            "part": 2, "cid": 1234, "duration_seconds": 60, "subtitle_excerpt": "上一段没有说到这个细节。",
        })
        self.assertEqual(item["url"], f"{_VIDEO_URL}?p=2")
        self.assertIsNotNone(PUBLIC_WORK.fullmatch(item["url"]))
        self.assertEqual(item["part"], 2)
        self.assertEqual(item["cid"], 1234)
        self.assertEqual(item["duration_seconds"], 60)
        self.assertIn("细节", item["subtitle_excerpt"])

    def test_rejects_mismatched_noncanonical_or_unverified_part_queries(self):
        base = {"id": _VIDEO_ID, "title": "公开作品"}
        for url, part in (
            (f"{_VIDEO_URL}?p=2", None),
            (f"{_VIDEO_URL}?p=2", 3),
            (f"{_VIDEO_URL}?p=1", 1),
            (f"{_VIDEO_URL}?p=02", 2),
            (f"{_VIDEO_URL}?p=2&tracking=true", 2),
            (f"{_VIDEO_URL}?p=2#overlay", 2),
            (f"{_VIDEO_URL}?p=1001", 1001),
            (f"https://www.bilibili.com.example.test/video/{_VIDEO_ID}?p=2", 2),
        ):
            with self.subTest(url=url, part=part):
                self.assertIsNone(verified_work({**base, "url": url, "part": part}))

    def test_article_and_video_without_part_queries_still_validate(self):
        article_url = "https://www.bilibili.com/read/cv1234/"
        article = {"id": "cv1234", "url": article_url, "title": "公开专栏"}
        self.assertEqual(verified_work(article)["url"], article_url)
        self.assertIsNone(verified_work({**article, "url": f"{article_url}?p=2", "part": 2}))
        result = verified_work({"id": _VIDEO_ID, "url": _VIDEO_URL, "title": "公开视频", "part": 1})
        self.assertEqual(result["part"], 1)


if __name__ == "__main__":
    unittest.main()
