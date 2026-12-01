import sys
import time
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import artist_links as al  # noqa: E402

TODAY = date(2026, 12, 1)
RED_SNAPPER = "11111111-1111-1111-1111-111111111111"


def artist(name, mbid, score=100, **kw):
    return {"id": mbid, "name": name, "sort-name": name, "score": score, "type": "Group", **kw}


def url_rel(type_, url, ended=False):
    return {"type": type_, "target-type": "url", "ended": ended, "url": {"resource": url}}


class FakeMB(al.MusicBrainz):
    """Answers from a dict instead of the internet, and doesn't wait between calls."""
    def __init__(self, searches=None, artists=None):
        super().__init__(opener=self._fake)
        self.searches, self.artists, self.calls = searches or {}, artists or {}, []

    def _fake(self, url):
        self.calls.append(url)
        return {}

    def get(self, path, **params):
        self.calls.append(path)
        return {}

    def search(self, name):
        self.calls.append(("search", name))
        return self.searches.get(name, [])

    def artist(self, mbid):
        self.calls.append(("artist", mbid))
        return self.artists[mbid]


class NameTests(unittest.TestCase):
    def test_cleans_up_titles(self):
        cases = {
            "Norwich Jazz Festival: Red Snapper": "Red Snapper",
            "Tom Meighan - The Original Voice of Kasabian": "Tom Meighan",
            "Tiny Little Robots (EP Launch)": "Tiny Little Robots",
            "PERRL Presents: CHUCK RAGAN Plus Special Guests": "CHUCK RAGAN",
            "Tangerine Dream: \"Level\" Tour 2027": "Tangerine Dream",
            "The 9075": "The 9075",
        }
        for title, want in cases.items():
            self.assertEqual(al.act_variants(title), [want], title)

    def test_real_bands_with_eventy_words_are_kept(self):
        for name in ["Pearl Jam", "Culture Club", "Three Dog Night", "Social Distortion", "The Residents"]:
            self.assertEqual(al.act_variants(name), [name])

    def test_events_and_tributes_are_skipped(self):
        for title in ["Open Mic", "Emo Fest", "Chemistry - A Tribute to Rush", "NYE House Party - Two Room",
                      "Flashbang: A play by james lewis", "TBA", "The Fleetwood Mac Songbook"]:
            self.assertEqual(al.act_variants(title), [], title)

    def test_comma_lists_are_split(self):
        self.assertEqual(al.split_acts(["Tba, Uridium, Bloodshot & Atarka"]), ["Tba", "Uridium", "Bloodshot", "Atarka"])
        self.assertEqual(al.split_acts(["Crosby, Stills & Nash"]), ["Crosby, Stills & Nash"])

    def test_names_compare_loosely(self):
        self.assertEqual(al.norm("The Mötley Crüe"), al.norm("motley crue"))
        self.assertEqual(al.norm("Simon & Garfunkel"), al.norm("Simon and Garfunkel"))


class MatchTests(unittest.TestCase):
    def test_one_exact_match_is_used(self):
        a, why = al.pick("Red Snapper", [artist("Red Snapper", RED_SNAPPER), artist("Red Snappers", "x", 92)])
        self.assertEqual(a["id"], RED_SNAPPER)

    def test_two_artists_with_the_same_name_are_left_alone(self):
        a, why = al.pick("Castle", [artist("Castle", "a"), artist("Castle", "b", country="US")])
        self.assertIsNone(a)
        self.assertIn("2 artists", why)

    def test_close_but_not_exact_is_not_a_match(self):
        a, _ = al.pick("Sleep Broken", [artist("Sleep Broken Hearts", "a", 95)])
        self.assertIsNone(a)

    def test_alias_counts_as_exact(self):
        a, _ = al.pick("ADTR", [artist("A Day to Remember", "a", aliases=[{"name": "ADTR"}])])
        self.assertEqual(a["id"], "a")

    def test_split_up_bands_are_skipped(self):
        a, why = al.pick("Old Band", [artist("Old Band", "a", **{"life-span": {"ended": True}})])
        self.assertIsNone(a)

    def test_links_are_sorted_and_old_ones_dropped(self):
        full = {"relations": [
            url_rel("social network", "https://www.instagram.com/redsnapper/"),
            url_rel("bandcamp", "https://redsnapper.bandcamp.com/"),
            url_rel("free streaming", "https://open.spotify.com/artist/abc"),
            url_rel("official homepage", "https://redsnapper.co.uk/"),
            url_rel("social network", "https://twitter.com/redsnapper"),           # not shown
            url_rel("social network", "https://myspace.com/redsnapper", ended=True),
            url_rel("wikidata", "https://www.wikidata.org/wiki/Q123"),
        ]}
        self.assertEqual(al.links_from(full), [
            ["website", "https://redsnapper.co.uk/"],
            ["bandcamp", "https://redsnapper.bandcamp.com/"],
            ["spotify", "https://open.spotify.com/artist/abc"],
            ["instagram", "https://www.instagram.com/redsnapper/"],
            ["wikidata", "https://www.wikidata.org/wiki/Q123"],
        ])


class UpdateTests(unittest.TestCase):
    def run_update(self, acts, cache, mb, overrides=None, deadline=None):
        return al.update(acts, cache, overrides or {}, mb, TODAY,
                         deadline if deadline is not None else time.monotonic() + 60)

    def test_finds_and_saves_links(self):
        mb = FakeMB({"Red Snapper": [artist("Red Snapper", RED_SNAPPER)]},
                    {RED_SNAPPER: {"name": "Red Snapper", "type": "Group",
                                   "relations": [url_rel("bandcamp", "https://rs.bandcamp.com/")]}})
        cache = {}
        stats = self.run_update(["Norwich Jazz Festival: Red Snapper"], cache, mb)
        self.assertEqual(stats["found"], 1)
        self.assertEqual(cache["red snapper"]["mbid"], RED_SNAPPER)
        self.assertEqual(cache["red snapper"]["links"], [["bandcamp", "https://rs.bandcamp.com/"]])

    def test_saved_answers_are_not_looked_up_again_until_due(self):
        cache = {"castle": {"mbid": None, "name": "Castle", "why": "x", "checked": "2026-11-20"}}
        mb = FakeMB()
        self.run_update(["Castle"], cache, mb)
        self.assertEqual(mb.calls, [])
        cache["castle"]["checked"] = "2026-10-01"          # over 30 days ago: try again
        self.run_update(["Castle"], cache, mb)
        self.assertEqual(mb.calls, [("search", "Castle")])

    def test_hand_fixes_win(self):
        mb = FakeMB(artists={"fixed-id": {"id": "fixed-id", "name": "The View", "type": "Group", "relations": []}})
        cache = {"view": {"mbid": None, "name": "The View", "why": "2 artists", "checked": "2026-11-30"}}
        self.run_update(["The View", "Castle"], cache, mb, overrides={"The View": "fixed-id", "Castle": "skip"})
        self.assertEqual(cache["view"]["mbid"], "fixed-id")
        self.assertIsNone(cache["castle"]["mbid"])
        self.assertNotIn(("search", "Castle"), mb.calls)

    def test_stops_at_the_time_limit(self):
        stats = self.run_update(["Band One", "Band Two"], {}, FakeMB(), deadline=0)
        self.assertTrue(stats["stopped_early"])
        self.assertEqual(stats["looked_up"], 0)


if __name__ == "__main__":
    unittest.main()
