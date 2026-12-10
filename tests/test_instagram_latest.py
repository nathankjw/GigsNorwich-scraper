import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import instagram_latest as il  # noqa: E402


def post(**kw):
    base = {"id": "1", "timestamp": "2026-12-08T18:00:00+0000", "permalink": "https://www.instagram.com/p/ABC/",
            "mediaType": "IMAGE", "mediaUrl": "https://x/orig.jpg",
            "sizes": {"medium": {"mediaUrl": "https://x/medium.webp", "width": 700, "height": 875}},
            "caption": "This week in Norwich! #gigs #norwich", "prunedCaption": "This week in Norwich!"}
    return {**base, **kw}


class LatestPostTests(unittest.TestCase):
    def test_newest_post_is_used(self):
        feed = {"posts": [post(id="1", timestamp="2026-12-01T10:00:00+0000", permalink="https://i/p/OLD/"),
                          post(id="2", timestamp="2026-12-08T18:00:00+0000", permalink="https://i/p/NEW/")]}
        p = il.latest_post("https://feed", fetch=lambda u: feed)
        self.assertEqual(p["url"], "https://i/p/NEW/")
        self.assertEqual((p["image"], p["width"], p["height"]), ("https://x/medium.webp", 700, 875))
        self.assertEqual(p["caption"], "This week in Norwich!")
        self.assertEqual(p["date"], "2026-12-08")

    def test_carousels_and_reels_are_marked(self):
        self.assertEqual(il.latest_post("f", fetch=lambda u: {"posts": [post(mediaType="CAROUSEL_ALBUM")]})["type"], "carousel")
        reel = post(mediaType="VIDEO", isReel=True, sizes={}, thumbnailUrl="https://x/thumb.jpg", mediaUrl=None)
        p = il.latest_post("f", fetch=lambda u: {"posts": [reel]})
        self.assertEqual((p["type"], p["image"]), ("reel", "https://x/thumb.jpg"))

    def test_no_address_or_a_failed_fetch_means_no_box(self):
        self.assertIsNone(il.latest_post(""))
        def broken(u):
            raise OSError("down")
        self.assertIsNone(il.latest_post("f", fetch=broken))
        self.assertIsNone(il.latest_post("f", fetch=lambda u: {"posts": []}))

    def test_long_captions_are_cut_at_a_word(self):
        c = il.short_caption("word " * 60 + "#tag", limit=40)
        self.assertTrue(c.endswith("…") and len(c) <= 41 and "#" not in c)


if __name__ == "__main__":
    unittest.main()
