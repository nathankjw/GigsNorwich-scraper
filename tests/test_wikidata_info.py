import sys
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wikidata_info as w  # noqa: E402


def claim(prop, value, rank="normal", qualifiers=None):
    dv = {"value": {"entity-type": "item", "id": value}, "type": "wikibase-entityid"} if value.startswith("Q") \
        else {"value": value, "type": "string"}
    c = {"mainsnak": {"snaktype": "value", "property": prop, "datavalue": dv}, "type": "statement", "rank": rank}
    if qualifiers:
        c["qualifiers"] = qualifiers
    return c


# Shaped like Wikidata's real answer for Aswad (Q752530).
ASWAD = {"type": "item", "id": "Q752530",
         "descriptions": {"en": {"language": "en", "value": "British reggae band"}},
         "claims": {"P136": [claim("P136", "Q9794")],
                    "P2013": [claim("P2013", "107123780498")],
                    "P2397": [claim("P2397", "UCFcimxcEUSKUVUltHH0lehQ")],
                    "P856": [claim("P856", "http://www.aswadband.com/")],
                    "P2003": [claim("P2003", "old_account", qualifiers={"P582": [{}]}),
                              claim("P2003", "aswadband", rank="preferred")],
                    "P1902": [claim("P1902", "deprecatedid", rank="deprecated")]},
         "sitelinks": {"enwiki": {"site": "enwiki", "title": "Aswad", "badges": []}}}
BEANS = {"type": "item", "id": "Q4876307", "descriptions": {"en": {"value": "singer"}},
         "claims": {}, "sitelinks": {"enwiki": {"title": "Beans on Toast (musician)"}}}


def fake(entities):
    def opener(url):
        q = parse_qs(urlparse(url).query)
        return {"entities": {i: entities.get(i, {"id": i, "missing": ""}) for i in q["ids"][0].split("|")}}
    w.GAP = 0
    return w.Wikidata(opener)


class ParseTests(unittest.TestCase):
    def test_aswad(self):
        r = w.parse(ASWAD, date(2026, 12, 22))
        self.assertEqual(r["desc"], "British reggae band")
        self.assertEqual(r["wikipedia"], "https://en.wikipedia.org/wiki/Aswad")
        self.assertEqual(r["genre_ids"], ["Q9794"])
        links = dict(r["links"])
        self.assertEqual(links["instagram"], "https://www.instagram.com/aswadband/")   # ended account skipped
        self.assertNotIn("spotify", links)                                            # deprecated skipped
        self.assertEqual(links["website"], "http://www.aswadband.com/")
        self.assertEqual(links["youtube"], "https://www.youtube.com/channel/UCFcimxcEUSKUVUltHH0lehQ")

    def test_vague_description_hidden_and_title_spaces(self):
        r = w.parse(BEANS, date(2026, 12, 22))
        self.assertEqual(r["desc"], "")
        self.assertEqual(r["wikipedia"], "https://en.wikipedia.org/wiki/Beans_on_Toast_%28musician%29")


class UpdateTests(unittest.TestCase):
    def test_wanted_only_matched_with_wikidata(self):
        artists = {"aswad": {"mbid": "x", "links": [["wikidata", "https://www.wikidata.org/wiki/Q752530"]]},
                   "aswad2": {"mbid": "y", "links": [["wikidata", "https://www.wikidata.org/wiki/Q752530"]]},
                   "local": {"mbid": "z", "links": [["bandcamp", "https://x.bandcamp.com"]]},
                   "nope": {"mbid": None, "name": "Nope"}}
        self.assertEqual(w.wanted(artists), ["Q752530"])

    def test_update_names_genres_and_skips_fresh(self):
        wd = fake({"Q752530": ASWAD, "Q9794": {"labels": {"en": {"value": "reggae music"}}}})
        cache = {"Q4876307": {"desc": "", "checked": "2026-12-01", "genre_ids": []}}
        st = w.update(["Q752530", "Q4876307", "Q999"], cache, wd, date(2026, 12, 22))
        self.assertEqual(st["looked_up"], 2)                 # Q4876307 still fresh
        self.assertTrue(cache["Q999"]["gone"])
        self.assertEqual(w.genres_of(cache["Q752530"], cache), ["reggae"])


if __name__ == "__main__":
    unittest.main()
