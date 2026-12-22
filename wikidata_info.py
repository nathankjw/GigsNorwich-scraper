"""
Adds a layer from Wikidata (wikidata.org, Wikipedia's free database) on top of
the MusicBrainz artist lookups: a one-line description ("English indie rock
band"), genres, the Wikipedia article, and any links MusicBrainz doesn't have
(Spotify, Bandcamp, Instagram...). No photos.

Only artists that MusicBrainz has already matched AND linked to Wikidata are
looked up, so there's no guessing by name and no risk of a namesake band.

Input  : scraped_data/artists.json          (from artist_links.py)
Output : scraped_data/artist_wikidata.json  (keyed by Wikidata ID, e.g. "Q123"; kept between runs)

Wikidata answers 50 artists per request, so a run takes a few seconds.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTISTS_JSON = ROOT / "scraped_data" / "artists.json"
WIKIDATA_JSON = ROOT / "scraped_data" / "artist_wikidata.json"

API = "https://www.wikidata.org/w/api.php"
USER_AGENT = "NorwichGigs/1.0 ( https://www.norwichgigs.com ; norwichgigs@gmail.com )"
GAP = 1.0                  # seconds between requests
BATCH = 50                 # the most IDs Wikidata takes in one request
RECHECK_DAYS = 60
MAX_GENRES = 3

# Wikidata property -> (link kind as in artist_links.LINK_KINDS, address pattern).
LINK_PROPS = {
    "P856":  ("website",    "{}"),
    "P3283": ("bandcamp",   "https://{}.bandcamp.com/"),
    "P1902": ("spotify",    "https://open.spotify.com/artist/{}"),
    "P2850": ("applemusic", "https://music.apple.com/gb/artist/{}"),
    "P2397": ("youtube",    "https://www.youtube.com/channel/{}"),
    "P3040": ("soundcloud", "https://soundcloud.com/{}"),
    "P2003": ("instagram",  "https://www.instagram.com/{}/"),
    "P7085": ("tiktok",     "https://www.tiktok.com/@{}"),
    "P2013": ("facebook",   "https://www.facebook.com/{}"),
}
GENRE = "P136"
END_TIME = "P582"          # a qualifier saying the account/link is no longer used
# Descriptions too vague to be worth showing.
VAGUE = re.compile(r"^(band|musical group|music group|musician|singer|musical ensemble|group|artist|"
                   r"rock band|musical artist|singer-songwriter|duo)$", re.I)


def qid_from(url: str) -> str | None:
    m = re.search(r"wikidata\.org/(?:wiki|entity)/(Q\d+)", url or "")
    return m.group(1) if m else None


class Wikidata:
    def __init__(self, opener=None):
        self._last = 0.0
        self._open = opener or self._http

    @staticmethod
    def _http(url: str) -> dict:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    def entities(self, ids: list[str], props: str) -> dict:
        wait = self._last + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        q = {"action": "wbgetentities", "ids": "|".join(ids), "props": props, "languages": "en",
             "sitefilter": "enwiki", "format": "json"}
        data = self._open(f"{API}?{urllib.parse.urlencode(q)}")
        if "error" in data:
            raise RuntimeError(f"Wikidata: {data['error'].get('info', data['error'])}")
        return data.get("entities", {})


def _values(claims: dict, prop: str) -> list:
    """Current values of one property, preferred ones first; ended or deprecated ones left out."""
    out = []
    for c in claims.get(prop, []):
        if c.get("rank") == "deprecated" or END_TIME in (c.get("qualifiers") or {}):
            continue
        snak = c.get("mainsnak") or {}
        if snak.get("snaktype") != "value":
            continue
        v = (snak.get("datavalue") or {}).get("value")
        if isinstance(v, dict):
            v = v.get("id")
        if v:
            out.append((c.get("rank") != "preferred", v))
    return [v for _, v in sorted(out, key=lambda x: x[0])]


def parse(entity: dict, today: date) -> dict:
    """One Wikidata item -> what we keep. Genres are IDs here; named later."""
    claims = entity.get("claims") or {}
    desc = ((entity.get("descriptions") or {}).get("en") or {}).get("value", "").strip()
    links = []
    for prop, (kind, pattern) in LINK_PROPS.items():
        vals = _values(claims, prop)
        if vals and isinstance(vals[0], str):
            v = vals[0].strip()
            if kind == "website":
                if not v.startswith("http"):
                    continue
                links.append([kind, v])
            else:
                links.append([kind, pattern.format(urllib.parse.quote(v.lstrip("@"), safe="._-"))])
    title = ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title")
    return {"desc": "" if VAGUE.match(desc) else desc[:120],
            "wikipedia": f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}" if title else "",
            "genre_ids": _values(claims, GENRE)[:MAX_GENRES],
            "links": links, "checked": today.isoformat()}


def wanted(artists: dict) -> list[str]:
    """Wikidata IDs of every matched artist, each once."""
    ids = []
    for a in artists.values():
        if not a.get("mbid"):
            continue
        for kind, url in a.get("links", []):
            q = qid_from(url) if kind == "wikidata" else None
            if q and q not in ids:
                ids.append(q)
    return ids


def update(ids: list[str], cache: dict, wd: Wikidata, today: date) -> dict:
    stats = {"looked_up": 0, "failed": False}
    stale = today - timedelta(days=RECHECK_DAYS)
    todo = [q for q in ids if q not in cache or date.fromisoformat(cache[q]["checked"]) <= stale]
    try:
        for i in range(0, len(todo), BATCH):
            got = wd.entities(todo[i:i + BATCH], "descriptions|claims|sitelinks")
            for q in todo[i:i + BATCH]:
                e = got.get(q) or {}
                if "missing" in e or not e:
                    cache[q] = {"gone": True, "checked": today.isoformat()}
                else:
                    cache[q] = parse(e, today)
                stats["looked_up"] += 1
        # Name the genres ("Q11399" -> "rock music").
        gids = sorted({g for v in cache.values() for g in v.get("genre_ids", [])} - set(cache.get("_genres", {})))
        names = cache.setdefault("_genres", {})
        for i in range(0, len(gids), BATCH):
            got = wd.entities(gids[i:i + BATCH], "labels")
            for g in gids[i:i + BATCH]:
                names[g] = (((got.get(g) or {}).get("labels") or {}).get("en") or {}).get("value", "")
    except (urllib.error.URLError, OSError, ValueError, RuntimeError) as exc:
        print(f"Wikidata problem: {exc} - the rest will be tried next run.", file=sys.stderr)
        stats["failed"] = True
    return stats


def genres_of(entry: dict, cache: dict) -> list[str]:
    """Genre names, tidied: "indie rock music" -> "indie rock"."""
    out = []
    for g in entry.get("genre_ids", []):
        name = re.sub(r"\s+music$", "", (cache.get("_genres") or {}).get(g, "")).strip()
        if name and name.lower() not in (n.lower() for n in out):
            out.append(name)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--today", help="YYYY-MM-DD, for testing")
    args = ap.parse_args()
    today = date.fromisoformat(args.today) if args.today else date.today()
    artists = json.loads(ARTISTS_JSON.read_text(encoding="utf-8")) if ARTISTS_JSON.exists() else {}
    cache = json.loads(WIKIDATA_JSON.read_text(encoding="utf-8")) if WIKIDATA_JSON.exists() else {}
    ids = wanted(artists)
    stats = update(ids, cache, Wikidata(), today)
    WIKIDATA_JSON.write_text(json.dumps(dict(sorted(cache.items())), indent=1, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    have = [cache[q] for q in ids if q in cache and not cache[q].get("gone")]
    print(f"Wikidata: {stats['looked_up']} looked up this run. Of {len(ids)} artists linked to Wikidata, "
          f"{sum(1 for h in have if h.get('desc'))} have a description, "
          f"{sum(1 for h in have if h.get('wikipedia'))} a Wikipedia article, "
          f"{sum(1 for h in have if h.get('genre_ids'))} genres.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
