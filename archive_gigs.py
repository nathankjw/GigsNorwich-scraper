#!/usr/bin/env python3
"""
Keep a permanent record of every gig the scraper has ever seen.

norwich_gigs.json only holds what venues are listing *now*, so gigs vanish
from it once they've happened. This script copies each day's listings into
scraped_data/gig_archive.json, which is never trimmed:

  * one entry per gig (date + venue + name), merged across days - if a venue
    tweaks a gig's name or drops its price after the night, the archive keeps
    the newest name and the last known price, times, support acts etc.
  * first_seen / last_seen: the first and last day the gig was listed
  * also_listed_as: earlier names, when a listing was swapped for a new one on
    the same night at the same venue (e.g. "Tribute Night" -> the band's name)
  * removed_early: true when the gig stopped being listed while the scraper was
    still seeing other gigs at that venue before the gig's date - usually a
    cancellation or postponement, sometimes a big rename (worth a quick check
    before quoting it)

  * from_sheet: true for gigs that came from Nathan's hand-made Google Sheet
    (Sept 2025 onwards, see import_sheets.py). Gigs only in the sheet have no
    first_seen / last_seen, as the scraper never saw them.
  * from_instagram: true for gigs read off the weekly "Gig List" Instagram
    slides, March - September 2025 (the list is kept in
    scraped_data/sources/instagram_2025.csv). Also no first_seen / last_seen.

  * pages: every web address the gig's own page has had on the site (oldest
    first). A venue renaming a gig changes its address, so the build keeps a
    page at the latest one and forwards the older ones to it (nothing that
    Google has seen ever goes missing)
  * updated: the last day the gig's details actually changed (name, price,
    times...), used for the sitemap's "last modified" dates

Tidying (run on every save, so it also catches new gigs):
  * VENUE_ALIASES: one name per venue (Waterfront Studio -> Waterfront, ...)
  * FESTIVALS: gigs that were part of a multi-venue festival are filed under
    the festival (e.g. "Wild Paths Festival"), with the room they were in
    kept as "stage". A gig counts if it's at one of the festival's one-off
    venues during the festival, or a line-up act at one of its host venues.
  * gigs that become duplicates after this are merged.

Gigs with a date before today are the history; later ones are still upcoming.

Run daily by the workflow, straight after csv_to_json.py:
    python3 archive_gigs.py
One-off fill from the repo's git history (needs the full history checked out):
    python3 archive_gigs.py --from-git
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import unicodedata
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "blogger"))
from build_blogger_page import assign_gig_slugs, gig_key  # noqa: E402  (same page addresses as the site)
DATA = HERE / "scraped_data"
LISTINGS = DATA / "norwich_gigs.json"
ARCHIVE = DATA / "gig_archive.json"

# Fields kept for each gig, in the order they're written.
FIELDS = ("date", "venue", "event_name", "support", "time", "doors", "end", "price",
          "age", "description", "url", "image")


# One name per venue (left: names seen in the scraper / sheet / Instagram).
VENUE_ALIASES = {
    "Waterfront Studio": "Waterfront",
    "The Reindeer": "Reindeer",
    "Lord Mayors": "Lord Mayor's",
}

# Multi-venue festivals: gigs in these are filed under the festival.
FESTIVALS = [
    {
        "name": "Wild Paths Festival",
        "start": "2025-10-14", "end": "2025-10-18",
        "lineup": DATA / "sources" / "wild_paths_2025.txt",   # one act per line
        # Venues only used for the festival (churches, pop-ups...): everything there counts.
        "venues": {"Maids Head", "Octagon Chapel", "St Andrews", "St Laurence",
                   "St Peter Parmentergate", "J Doe & Co", "Bicycle Shop", "Christophe's Crepes",
                   "Hidden Street", "Rumsey Wells", "Cinema City"},
        # Regular venues that hosted festival stages: only line-up acts count.
        "host_venues": {"Voodoos", "Space", "Gonzos"},
    },
]


def canonical_venue(venue: str) -> str:
    venue = (venue or "").strip()
    return VENUE_ALIASES.get(venue, venue)


def norm(text: str) -> str:
    """Lower-case letters and digits only, for comparing names."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def same_gig(a: dict, b: dict, url_counts: dict) -> bool:
    """Two listings on the same date at the same venue: are they one gig?"""
    na, nb = norm(a.get("event_name")), norm(b.get("event_name"))
    if na and na == nb:
        return True
    # A link that belongs to just this one gig (not a venue's general what's-on
    # page shared by all its gigs) is a strong sign it's the same gig, renamed.
    ua, ub = a.get("url") or "", b.get("url") or ""
    if ua and ua == ub and url_counts.get(ua, 0) <= 1:
        return True
    if na and nb and (na in nb or nb in na) and min(len(na), len(nb)) >= 6:
        return True
    return bool(na and nb and SequenceMatcher(None, na, nb).ratio() >= 0.85)


def headliner(name: str) -> tuple[str, str]:
    """('main act', 'whole name') with any "X presents" prefix removed, e.g.
    "Round Midnight presents Yetii + Support" -> ('yetii', 'yetiisupport')."""
    s = re.sub(r"^.*?\bpresents?\b:?\s*", "", (name or "").lower())
    head = re.split(r"\s(?:\+|with|w/?|&|x|feat\.?|ft\.?|[-–])\s|[,(:]", s)[0]
    return norm(head), norm(s)


def same_headliner(a: dict, b: dict) -> bool:
    (ha, wa), (hb, wb) = headliner(a.get("event_name")), headliner(b.get("event_name"))
    return len(ha) >= 4 and len(hb) >= 4 and (wb.startswith(ha) or wa.startswith(hb))


def in_lineup(name: str, lineup: set[str]) -> bool:
    """Is this gig (or one act in it: "A, B + C", "A B2B B") on the line-up?"""
    parts = [name] + re.split(r",|\+|&|\bb2b\b|\bwith\b|\bafterparty\b", name, flags=re.I)
    for part in parts:
        n = norm(part)
        if not n:
            continue
        if n in lineup:
            return True
        for act in lineup:
            if len(act) >= 4 and len(n) >= 4 and (n.startswith(act) or act.startswith(n)):
                return True
            if len(act) >= 5 and SequenceMatcher(None, n, act).ratio() >= 0.85:
                return True
    return False


def _merge(keep: dict, other: dict) -> None:
    """Fold a duplicate into the gig we keep."""
    for k in FIELDS:
        if other.get(k) and not keep.get(k):
            keep[k] = other[k]
    names = keep.setdefault("also_listed_as", [])
    for n in [other.get("event_name", ""), *other.get("also_listed_as", [])]:
        if n and norm(n) != norm(keep["event_name"]) and n not in names:
            names.append(n)
    if not names:
        keep.pop("also_listed_as")
    for k in ("first_seen",):
        if other.get(k) and (not keep.get(k) or other[k] < keep[k]):
            keep[k] = other[k]
    if other.get("last_seen") and (not keep.get("last_seen") or other["last_seen"] > keep["last_seen"]):
        keep["last_seen"] = other["last_seen"]
    for k, v in other.items():
        if k.startswith("from_") and v:
            keep[k] = True
    if other.get("stage") and not keep.get("stage"):
        keep["stage"] = other["stage"]
    for slug in other.get("pages", []):
        if slug not in keep.setdefault("pages", []):
            keep["pages"].append(slug)
    if not keep.get("pages"):
        keep.pop("pages", None)
    if other.get("updated") and other["updated"] > keep.get("updated", ""):
        keep["updated"] = other["updated"]


class Archive:
    def __init__(self, path: Path = ARCHIVE):
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.gigs: list[dict] = data.get("gigs", [])
        # scrape_days: {day: [venues with gigs that day]} - used for removed_early
        self.scrape_days: dict[str, list[str]] = data.get("scrape_days", {})
        self._index: dict[tuple, list[dict]] = {}
        for g in self.gigs:
            self._index.setdefault((g["date"], g["venue"]), []).append(g)

    def add_day(self, day: str, listings: list[dict], pages: bool = True) -> tuple[int, int]:
        """Merge one day's listings in. Returns (new gigs, updated gigs).
        pages: record each gig's page address (the site gives every listed gig a page)."""
        new = updated = 0
        slugs = assign_gig_slugs(listings) if pages else {}
        url_counts: dict[str, int] = {}
        for ev in listings:
            if ev.get("url"):
                url_counts[ev["url"]] = url_counts.get(ev["url"], 0) + 1
        venues = set()
        for ev in listings:
            d, venue = (ev.get("date") or "").strip(), canonical_venue(ev.get("venue"))
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) or not venue or not ev.get("event_name"):
                continue
            venues.add(venue)
            bucket = self._index.setdefault((d, venue), [])
            match = next((g for g in bucket if same_gig(g, ev, url_counts)), None)
            slug = slugs.get(gig_key(ev))
            if match is None:
                gig = {k: ev.get(k, "") for k in FIELDS}
                gig.update(venue=venue, first_seen=day, last_seen=day, updated=day)
                if slug:
                    gig["pages"] = [slug]
                bucket.append(gig)
                self.gigs.append(gig)
                new += 1
                continue
            if slug and slug not in match.setdefault("pages", []):
                match["pages"].append(slug)
            changed = False
            if "last_seen" not in match:          # a sheet-only gig, now scraped too
                match["first_seen"] = match["last_seen"] = day
                changed = True
            later = day >= match["last_seen"]
            for k in FIELDS:
                v = ev.get(k, "")
                if k == "venue":
                    continue        # kept tidy (aliases / festival) - see tidy()
                # Newer listings win; older ones only fill gaps (e.g. a price
                # the venue removed after the night stays in the archive).
                if v and v != match.get(k) and (later or not match.get(k)):
                    match[k] = v
                    changed = True
                    if later:
                        match["updated"] = day
            if day < match["first_seen"]:
                match["first_seen"], changed = day, True
            if day > match["last_seen"]:
                match["last_seen"], changed = day, True
            updated += changed
        if venues:
            self.scrape_days[day] = sorted(set(self.scrape_days.get(day, [])) | venues)
        return new, updated

    def add_external(self, record: dict, source_flag: str = "from_sheet") -> str:
        """Merge one gig from another source (e.g. the old Google Sheet).
        Doesn't count as a scrape. Scraped details win; the record only fills
        gaps, and its name is kept in also_listed_as if different.
        Returns "new", "merged" or "skipped"."""
        d, venue = record.get("date", ""), canonical_venue(record.get("venue"))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) or not venue or not record.get("event_name"):
            return "skipped"
        bucket = self._index.setdefault((d, venue), [])
        match = next((g for g in bucket if same_gig(g, record, {})), None)
        if match is None:   # looser: same main act, e.g. "Sego" / "Sego + PALM"
            match = next((g for g in bucket if not g.get(source_flag) and same_headliner(g, record)), None)
        if match is None:
            gig = {k: record.get(k, "") for k in FIELDS}
            gig["venue"] = venue
            gig[source_flag] = True
            bucket.append(gig)
            self.gigs.append(gig)
            return "new"
        for k in FIELDS:
            if record.get(k) and not match.get(k):
                match[k] = record[k]
        if norm(record["event_name"]) != norm(match["event_name"]):
            names = match.setdefault("also_listed_as", [])
            if record["event_name"] not in names:
                names.append(record["event_name"])
        match[source_flag] = True
        return "merged"

    def merge_renames(self) -> None:
        """A listing that vanished, replaced on the very next scrape by a new one
        for the same night at the same venue, is the same gig renamed."""
        days = sorted(self.scrape_days)
        next_day = {d: days[i + 1] for i, d in enumerate(days[:-1])}
        for bucket in self._index.values():
            for old in sorted((g for g in bucket if "last_seen" in g), key=lambda g: g["last_seen"]):
                if old not in bucket or old["last_seen"] >= old["date"]:
                    continue
                swap = next_day.get(old["last_seen"])
                new = [g for g in bucket if g is not old and g.get("first_seen") == swap]
                if swap is None or len(new) != 1 or swap > old["date"]:
                    continue
                new = new[0]
                for k in FIELDS:
                    if not new.get(k) and old.get(k):
                        new[k] = old[k]
                names = new.setdefault("also_listed_as", [])
                for n in [old["event_name"], *old.get("also_listed_as", [])]:
                    if n not in names and n != new["event_name"]:
                        names.append(n)
                new["first_seen"] = min(new["first_seen"], old["first_seen"])
                new["pages"] = old.get("pages", []) + [p for p in new.get("pages", []) if p not in old.get("pages", [])]
                if not new["pages"]:
                    del new["pages"]
                bucket.remove(old)
                self.gigs.remove(old)

    def mark_removed_early(self) -> None:
        """Flag gigs that disappeared from a venue's listings before the date,
        while that venue was still being scraped successfully."""
        days = sorted(self.scrape_days)
        for g in self.gigs:
            if "last_seen" not in g:
                continue
            later = [d for d in days if g["last_seen"] < d < g["date"]
                     and g["venue"] in self.scrape_days[d]]
            if later:
                g["removed_early"] = True
            else:
                g.pop("removed_early", None)

    def tidy(self) -> None:
        """Apply VENUE_ALIASES and FESTIVALS, then merge any duplicates that
        creates (same night, same venue, same gig)."""
        lineups = {}
        for f in FESTIVALS:
            path = Path(f["lineup"])
            acts = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            lineups[f["name"]] = {norm(a) for a in acts if norm(a)}
        for g in self.gigs:
            g["venue"] = canonical_venue(g["venue"])
            if "also_listed_as" in g:
                g["also_listed_as"] = [n for n in g["also_listed_as"] if norm(n) != norm(g["event_name"])]
                if not g["also_listed_as"]:
                    del g["also_listed_as"]
            for f in FESTIVALS:
                if not (f["start"] <= g["date"] <= f["end"]) or g["venue"] == f["name"]:
                    continue
                names = [g["event_name"], *g.get("also_listed_as", [])]
                if g["venue"] in f["venues"] or (
                        g["venue"] in f["host_venues"]
                        and any(in_lineup(n, lineups[f["name"]]) for n in names)):
                    g["stage"] = g.get("stage") or g["venue"]
                    g["venue"] = f["name"]
        # Re-index and merge duplicates within each night + venue.
        index: dict[tuple, list[dict]] = {}
        kept = []
        # A link shared by several gigs is a venue's what's-on page, not this gig's.
        url_counts: dict[str, int] = {}
        for g in self.gigs:
            if g.get("url"):
                url_counts[g["url"]] = url_counts.get(g["url"], 0) + 1
        for g in sorted(self.gigs, key=lambda g: ("last_seen" not in g, g["date"])):  # scraped first
            bucket = index.setdefault((g["date"], g["venue"]), [])
            # Different festival stages are different sets, even for the same act.
            match = next((k for k in bucket if k.get("stage") == g.get("stage") and same_gig(k, g, url_counts)), None)
            if match:
                _merge(match, g)
            else:
                bucket.append(g)
                kept.append(g)
        self.gigs, self._index = kept, index

    def save(self) -> None:
        # Drop impossible dates, and "gigs" whose whole name is just a year (a
        # scraper misreading "Saturday 2nd January 2027:" - not a real gig name).
        self.gigs = [g for g in self.gigs if real_date(g.get("date"))
                     and not re.fullmatch(r"\s*(19|20)\d\d\s*", g.get("event_name") or "")]
        for g in self.gigs:                       # never keep links to these sites
            if any(h in (g.get("url") or "") for h in BANNED_HOSTS):
                g["url"] = ""
        self.tidy()
        self.merge_renames()
        self.mark_removed_early()
        self.gigs.sort(key=lambda g: (g["date"], g["venue"].lower(), norm(g["event_name"])))
        today = date.today().isoformat()
        out = {
            "about": "Every gig the Norwich Gigs scraper has seen. Gigs dated before "
                     "'updated' have happened. See archive_gigs.py.",
            "updated": today,
            "total_gigs": len(self.gigs),
            "past_gigs": sum(g["date"] < today for g in self.gigs),
            "gigs": self.gigs,
            "scrape_days": dict(sorted(self.scrape_days.items())),
        }
        self.path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


BANNED_HOSTS = ("norfolkgigguide.com",)


def real_date(d) -> bool:
    """False for dates that don't exist, like a venue's "31 September"."""
    try:
        date.fromisoformat(str(d))
        return True
    except ValueError:
        return False


def load_listings(text: str) -> list[dict]:
    data = json.loads(text)
    listings = data if isinstance(data, list) else data.get("events", [])
    return [e for e in listings if real_date(e.get("date"))]


def from_git(archive: Archive) -> None:
    """Replay every saved version of norwich_gigs.json, oldest first."""
    rel = LISTINGS.relative_to(HERE).as_posix()
    log = subprocess.run(["git", "log", "--reverse", "--format=%H %cI", "--", rel],
                         cwd=HERE, capture_output=True, text=True, check=True).stdout
    versions = [line.split() for line in log.splitlines() if line.strip()]
    if not versions:
        sys.exit("No history found - is this a full clone (not --depth 1)?")
    for sha, stamp in versions:
        day = datetime.fromisoformat(stamp).astimezone(timezone.utc).date().isoformat()
        try:
            listings = load_listings(subprocess.run(
                ["git", "show", f"{sha}:{rel}"], cwd=HERE, capture_output=True,
                text=True, check=True).stdout)
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        archive.add_day(day, listings)
    print(f"Replayed {len(versions)} saved versions from git history")


def pages_from_git(archive: Archive, since: str) -> int:
    """Attach page addresses (and change dates) from every saved listing since
    `since` (when gig pages went live), without touching anything else."""
    rel = LISTINGS.relative_to(HERE).as_posix()
    log = subprocess.run(["git", "log", "--reverse", f"--since={since}", "--format=%H %cI", "--", rel],
                         cwd=HERE, capture_output=True, text=True, check=True).stdout
    n = 0
    last_seen_content: dict[str, tuple] = {}   # page address -> details last seen
    changed_on: dict[str, str] = {}            # page address -> day the details last changed
    for line in log.splitlines():
        sha, stamp = line.split()
        day = datetime.fromisoformat(stamp).astimezone(timezone.utc).date().isoformat()
        try:
            listings = load_listings(subprocess.run(["git", "show", f"{sha}:{rel}"], cwd=HERE,
                                                    capture_output=True, text=True, check=True).stdout)
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        archive.add_day(day, listings)
        slugs = assign_gig_slugs(listings)
        for ev in listings:
            slug = slugs.get(gig_key(ev))
            content = tuple(str(ev.get(k, "")) for k in FIELDS)
            if slug and last_seen_content.get(slug) != content:
                last_seen_content[slug] = content
                changed_on[slug] = day
        n += 1
    for g in archive.gigs:
        days = [changed_on[p] for p in g.get("pages", []) if p in changed_on]
        if days:
            g["updated"] = max(days + ([g["updated"]] if g.get("updated") else []))
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from-git", action="store_true", help="fill from the repo's git history first")
    ap.add_argument("--pages-since", metavar="DATE", help="one-off: add page addresses from git history since DATE")
    args = ap.parse_args()
    archive = Archive()
    before = len(archive.gigs)
    if args.from_git:
        from_git(archive)
    if args.pages_since:
        print(f"Replayed {pages_from_git(archive, args.pages_since)} saved listings for page addresses")
    if LISTINGS.exists():
        new, updated = archive.add_day(date.today().isoformat(), load_listings(LISTINGS.read_text(encoding="utf-8")))
        print(f"Today's listings: {new} new gig(s), {updated} updated")
    archive.save()
    today = date.today().isoformat()
    print(f"🗂️  Archive: {len(archive.gigs)} gigs ({len(archive.gigs) - before} added), "
          f"{sum(g['date'] < today for g in archive.gigs)} in the past -> {ARCHIVE.relative_to(HERE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
