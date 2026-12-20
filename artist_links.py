"""
Looks up the acts playing upcoming gigs on MusicBrainz (musicbrainz.org, the
free music encyclopedia) and saves their links: website, Bandcamp, Spotify,
Instagram, YouTube and so on. The gig pages show these links and pass them to
Google in the event data.

Output : scraped_data/artists.json            (the saved lookups; kept between runs)
Fixes  : scraped_data/sources/artist_overrides.json
         {"Castle": "skip"}                  -> never link this name
         {"The View": "<MusicBrainz ID>"}     -> always use this artist
         (the ID is the long code in the artist's MusicBrainz address)

Matching is strict on purpose. A local band that shares its name with someone
else should get no links rather than the wrong ones, so a name is only linked
when MusicBrainz has exactly one artist with exactly that name, and that artist
hasn't split up. Anything doubtful is listed at the end of the run so it can be
fixed by hand in the overrides file.

MusicBrainz asks for at most one request a second and a User-Agent that says
who we are, so this goes slowly and saves its progress as it goes. Run with
--max-minutes to cap how long it spends; it picks up where it stopped next time.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTISTS_JSON = ROOT / "scraped_data" / "artists.json"
OVERRIDES_JSON = ROOT / "scraped_data" / "sources" / "artist_overrides.json"
EVENTS_JSON = ROOT / "scraped_data" / "norwich_gigs.json"

API = "https://musicbrainz.org/ws/2"
USER_AGENT = "NorwichGigs/1.0 ( https://www.norwichgigs.com ; norwichgigs@gmail.com )"
GAP = 1.1                      # seconds between requests (MusicBrainz asks for <= 1 a second)
RECHECK_FOUND = 60             # days before a found artist's links are refreshed
RECHECK_MISSING = 30           # days before a name with no match is tried again
MIN_SCORE = 90                 # MusicBrainz's own search score (0-100)

# Titles that aren't gigs by a band at all: never looked up.
NOT_A_GIG = re.compile(
    r"\b(open mic|quiz|karaoke|bingo|cinema|screening|a play|comedy|panto|pantomime|"
    r"workshop|fitness|club ?night|silent disco|tribute|cover band|the sound of|the music of|"
    r"plays the music|in their eyes|closed|life drawing|jazz jam|jam night|jam session|open decks)\b", re.I)
# Words that make one part of a title an event name rather than an act
# ("Norwich Jazz Festival: Red Snapper" -> the act is after the colon).
NOT_AN_ACT = re.compile(
    r"\b(festival|fest|tribute|songbook|party|parties|rave|disco|sessions?|showcase|"
    r"all[- ]dayer|weekender|takeover|special guests?|tba|tbc|guests|celebrating|tour|"
    r"nye|new year'?s eve|christmas|xmas|gathering|residency|special|bash|evening of|"
    r"night of|norwich)\b", re.I)

# Where a link points -> (label shown on the page, icon). In display order.
LINK_KINDS = [
    ("website",    "Website",     "fas fa-globe"),
    ("bandcamp",   "Bandcamp",    "fab fa-bandcamp"),
    ("spotify",    "Spotify",     "fab fa-spotify"),
    ("applemusic", "Apple Music", "fab fa-apple"),
    ("youtube",    "YouTube",     "fab fa-youtube"),
    ("soundcloud", "SoundCloud",  "fab fa-soundcloud"),
    ("instagram",  "Instagram",   "fab fa-instagram"),
    ("tiktok",     "TikTok",      "fab fa-tiktok"),
    ("facebook",   "Facebook",    "fab fa-facebook"),
]
HOSTS = {
    "bandcamp.com": "bandcamp", "open.spotify.com": "spotify", "music.apple.com": "applemusic",
    "youtube.com": "youtube", "soundcloud.com": "soundcloud", "instagram.com": "instagram",
    "tiktok.com": "tiktok", "facebook.com": "facebook", "wikidata.org": "wikidata",
    "en.wikipedia.org": "wikipedia", "discogs.com": "discogs",
}
# Kept for Google (sameAs) but not shown as buttons.
DATA_ONLY = {"wikidata", "wikipedia", "discogs"}


# ── Names ─────────────────────────────────────────────────────────────────────

def norm(name: str) -> str:
    """Compare names loosely: case, accents, "&"/"and", punctuation and a leading "The"."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"^the ", "", s)


def act_variants(act: str) -> list[str]:
    """The names worth looking up for one act from a gig title, best first.
    "Tom Meighan - The Original Voice of Kasabian" -> ["Tom Meighan"]
    "Norwich Jazz Festival: Red Snapper"         -> ["Red Snapper"]
    "Tiny Little Robots (EP Launch)"             -> ["Tiny Little Robots"]
    Returns [] for things that aren't acts ("NYE House Party", "Emo Fest")."""
    act = re.sub(r"\s+", " ", act).strip()                         # "Open  mic  night"
    if NOT_A_GIG.search(act):
        return []
    s = re.sub(r"\s*[\(\[][^)\]]*[\)\]]\s*", " ", act).strip()      # (EP Launch), [SOLD OUT]
    s = re.split(r"\s+w/\s+", s, flags=re.I)[0]
    s = re.sub(r"\s+(?:plus|\+|and|with|&)\s+(?:very\s+)?(?:special\s+)?guests?\b.*$", "", s, flags=re.I)
    if ": " in s:
        left, right = s.split(": ", 1)
        left_is_event = NOT_AN_ACT.search(left) or re.search(r"\b(presents?|live)\b", left, re.I)
        s = right if left_is_event and not NOT_AN_ACT.search(right) else left
    s = re.split(r"\s+[-|]\s+", s)[0]
    s = re.sub(r"^.+?\s+presents?\s+", "", s, flags=re.I)
    s = re.sub(r"\s+(live|in concert|(?:19|20)\d\d|'\d\d)$", "", s, flags=re.I).strip(" -,.!")
    if len(norm(s)) < 2 or NOT_AN_ACT.search(s):
        return []
    return [s]


def split_acts(acts: list[str]) -> list[str]:
    """"A, B, C & D" in a title is a list of acts, not one band's name."""
    out = []
    for act in acts:
        if act.count(",") >= 2:
            out += [a.strip() for a in re.split(r",\s*(?:&|and)?\s*|\s+&\s+(?=[^,]*$)", act) if a.strip()]
        else:
            out.append(act)
    return out


def lookup_name(act: str, overrides: dict) -> str | None:
    """The name an act is saved under in artists.json (or None if not looked up)."""
    for key in overrides:
        if norm(key) == norm(act):
            return norm(key)
    v = act_variants(act)
    return norm(v[0]) if v else None


# ── MusicBrainz ───────────────────────────────────────────────────────────────

class MusicBrainz:
    def __init__(self, opener=None):
        self._last = 0.0
        self._open = opener or self._http

    @staticmethod
    def _http(url: str) -> dict:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def get(self, path: str, **params) -> dict:
        url = f"{API}/{path}?{urllib.parse.urlencode({**params, 'fmt': 'json'})}"
        for attempt in range(4):
            wait = self._last + GAP - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                return self._open(url)
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and attempt < 3:     # too fast: back off and retry
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
        raise RuntimeError("unreachable")

    def search(self, name: str) -> list[dict]:
        q = 'artist:"{0}" OR alias:"{0}"'.format(name.replace('"', ""))
        return self.get("artist/", query=q, limit=10).get("artists", [])

    def artist(self, mbid: str) -> dict:
        return self.get(f"artist/{mbid}", inc="url-rels")


def pick(name: str, results: list[dict]) -> tuple[dict | None, str]:
    """The one artist that is clearly this act, or (None, reason)."""
    want = norm(name)
    exact = []
    for a in results:
        if int(a.get("score", 0)) < MIN_SCORE:
            continue
        names = [a.get("name", ""), a.get("sort-name", "")] + [x.get("name", "") for x in a.get("aliases") or []]
        if any(norm(n) == want for n in names if n):
            exact.append(a)
    if not exact:
        return None, "no exact match"
    if len(exact) > 1:
        return None, f"{len(exact)} artists with this name"
    a = exact[0]
    if (a.get("life-span") or {}).get("ended"):
        return None, "that artist has split up or died"
    if a.get("type") not in (None, "Group", "Person"):
        return None, f"not a band or musician ({a.get('type')})"
    return a, ""


def links_from(artist: dict) -> list[list[str]]:
    """[[kind, url], ...] in display order, current links only, one per kind."""
    found: dict[str, str] = {}
    for rel in artist.get("relations") or []:
        if rel.get("ended") or rel.get("target-type") != "url":
            continue
        url = ((rel.get("url") or {}).get("resource") or "").strip()
        if not url.startswith("http"):
            continue
        host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.").removeprefix("m.")
        kind = next((k for h, k in HOSTS.items() if host == h or host.endswith("." + h)), None)
        if kind is None and rel.get("type") == "official homepage":
            kind = "website"
        if kind and kind not in found:
            found[kind] = url
    order = [k for k, _, _ in LINK_KINDS] + sorted(DATA_ONLY)
    return [[k, found[k]] for k in order if k in found]


def record(a: dict, full: dict, today: date) -> dict:
    return {"mbid": a["id"], "name": full.get("name") or a.get("name", ""),
            "type": full.get("type") or a.get("type") or "",
            "country": full.get("country") or a.get("country") or "",
            "links": links_from(full), "checked": today.isoformat()}


# ── The run ───────────────────────────────────────────────────────────────────

def upcoming_acts(events: list[dict], today: date) -> list[str]:
    sys.path.insert(0, str(ROOT / "gig_pages"))
    from build_gig_pages import clean_name, title_acts, support_acts  # noqa: E402
    acts, seen = [], set()
    for e in sorted(events, key=lambda e: e.get("date", "")):
        if e.get("date", "") < today.isoformat():
            continue
        name, _, _ = clean_name(e.get("event_name", ""))
        for act in split_acts(title_acts(name) + support_acts(e)):
            if norm(act) not in seen:
                seen.add(norm(act))
                acts.append(act)
    return acts


def due(entry: dict | None, today: date) -> bool:
    if not entry:
        return True
    days = RECHECK_FOUND if entry.get("mbid") else RECHECK_MISSING
    return date.fromisoformat(entry["checked"]) <= today - timedelta(days=days)


def update(acts: list[str], cache: dict, overrides: dict, mb: MusicBrainz, today: date,
           deadline: float, save=lambda: None) -> dict:
    stats = {"looked_up": 0, "found": 0, "doubtful": [], "stopped_early": False}
    over = {norm(k): v for k, v in overrides.items()}
    for act in acts:
        key = lookup_name(act, overrides)
        if key is None:
            continue
        forced = over.get(key)
        if forced == "skip":
            cache[key] = {"mbid": None, "name": act, "why": "skipped by hand", "checked": today.isoformat()}
            continue
        entry = cache.get(key)
        if forced and entry and entry.get("mbid") != forced:
            entry = None                                  # a new hand fix: look it up again
        if not due(entry, today):
            continue
        if time.monotonic() > deadline:
            stats["stopped_early"] = True
            break
        stats["looked_up"] += 1
        try:
            if forced:
                full = mb.artist(forced)
                cache[key] = record(full, full, today)
            else:
                name = act_variants(act)[0]
                a, why = pick(name, mb.search(name))
                if a is None:
                    cache[key] = {"mbid": None, "name": name, "why": why, "checked": today.isoformat()}
                    if "artists with this name" in why or "split up" in why:
                        stats["doubtful"].append(f"{name}: {why}")
                else:
                    cache[key] = record(a, mb.artist(a["id"]), today)
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"  MusicBrainz problem looking up {act!r}: {e}", file=sys.stderr)
            continue
        if cache[key].get("mbid"):
            stats["found"] += 1
        if stats["looked_up"] % 20 == 0:
            save()
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--max-minutes", type=float, default=6)
    ap.add_argument("--today", help="YYYY-MM-DD, for testing")
    args = ap.parse_args()
    today = date.fromisoformat(args.today) if args.today else date.today()

    cache = json.loads(ARTISTS_JSON.read_text(encoding="utf-8")) if ARTISTS_JSON.exists() else {}
    overrides = json.loads(OVERRIDES_JSON.read_text(encoding="utf-8")) if OVERRIDES_JSON.exists() else {}
    overrides = {k: v for k, v in overrides.items() if not k.startswith("_")}

    def save():
        ARTISTS_JSON.write_text(json.dumps(dict(sorted(cache.items())), indent=1, ensure_ascii=False) + "\n",
                                encoding="utf-8")

    acts = upcoming_acts(json.loads(EVENTS_JSON.read_text(encoding="utf-8")), today)
    stats = update(acts, cache, overrides, MusicBrainz(), today,
                   time.monotonic() + args.max_minutes * 60, save)
    save()
    linked = sum(1 for a in acts if (k := lookup_name(a, overrides)) and (cache.get(k) or {}).get("mbid"))
    print(f"Artist links: {stats['looked_up']} looked up this run, {stats['found']} found. "
          f"{linked} of {len(acts)} upcoming acts now have links.")
    if stats["stopped_early"]:
        print("Stopped at the time limit; the rest will be looked up next run.")
    if stats["doubtful"]:
        print("Not linked because the name is ambiguous (fix in scraped_data/sources/artist_overrides.json):")
        for line in stats["doubtful"]:
            print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
