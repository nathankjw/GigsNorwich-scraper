#!/usr/bin/env python3
"""
Norwich Gigs — Headless Scraper 

Install deps (once):
    pip install requests beautifulsoup4 selenium webdriver-manager lxml python-dateutil

Usage:
    python3 scrape_headless.py
"""

import csv
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from difflib import SequenceMatcher
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

# ── Optional scraping imports (checked at runtime) ───────────────────────────
try:
    import requests
    from bs4 import BeautifulSoup
    REQUESTS_OK = True
except ImportError:
    REQUESTS_OK = False

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from webdriver_manager.chrome import ChromeDriverManager
    SELENIUM_OK = True
except ImportError:
    SELENIUM_OK = False

try:
    from dateutil.parser import parse as dateutil_parse
    DATEUTIL_OK = True
except ImportError:
    DATEUTIL_OK = False


# ═══════════════════════════════════════════════════════════════════════════════
# VERSION
# ═══════════════════════════════════════════════════════════════════════════════

APP_VERSION      = "1.4"
APP_VERSION_DATE = "2026-09-19"  # date this scraper build was last updated

# ═══════════════════════════════════════════════════════════════════════════════
# SHARED HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

DEFAULT_ALIASES: dict[str, str] = {
    "Gonzo's Tea Room":        "Gonzos",
    "Gonzos Tea Room":         "Gonzos",
    "Voodoo Daddy's Showroom": "Voodoos",
    "The Holloway":            "Holloway",
    # Space — known name variants collapse to "Space"
    "Space Studios Norwich":   "Space",
    "Space Studios":           "Space",
    "Norwich Arts Centre":     "Arts Centre",
    "Nick Rayns LCR":          "LCR",
    # Waterfront — known name variants collapse to "Waterfront"
    "Waterfront Studio":       "Waterfront",
    "The Waterfront":          "Waterfront",
    "Norwich Waterfront":      "Waterfront",
    # Epic — known name variants collapse to "Epic"
    "Epic Studios":            "Epic",
    "Epic Studios Norwich":    "Epic",
    "The Brickmakers - Norwich": "Brickmakers",
    "Madder Market Theatre":     "Maddermarket",
    "The Halls":                 "The Halls",
    "The Hangar":                 "Hangar",
    "The Hangar Norwich":         "Hangar",
    "Revolución de Cuba Norwich": "Revolucion de Cuba",
    "Revolucion de Cuba Norwich": "Revolucion de Cuba",
    "The Church Piano Bar":       "The Church",
    "Next Door, Norwich":         "Next Door",
}

# Default venue → ticket-link URL, used by the HTML Export tab to build
# "Get Tickets" buttons. Keys should match the short display names produced
# by DEFAULT_ALIASES above.
DEFAULT_VENUE_LINKS: dict[str, str] = {
    "Waterfront":   "https://www.ueaticketbookings.co.uk/adrian-flux-waterfront/",
    "Epic":         "https://epic-tv.com/events",
    "LCR":          "https://www.ueaticketbookings.co.uk/uea-lcr/",
    "Voodoos":      "https://www.voodoodaddysshowroom.co.uk/events/",
    "Gonzos":       "https://www.fatsoma.com/p/gonzostworoom",
    "Holloway":     "https://thehollowaynorwich.com/events",
    "Yalm":         "https://www.yalm.co.uk/events",
    "Arts Centre":  "https://norwichartscentre.co.uk/event/category/music/",
    "Brickmakers":  "https://brickmakersnorwich.co.uk/",
    "Space":        "https://www.spacestudiosnorwich.com/",
    "Last Pub":     "https://www.instagram.com/lastpubstanding/?hl=en",
    "HMV":          "https://www.instagram.com/hmv_norwich/?hl=en",
    "Dead Wax":     "https://www.deadwaxnorwich.pub/whats-on",
    "First Draft":  "https://www.firstdraftkitchen.com/",
    "Maddermarket": "https://ing.maddermarket.co.uk/Events",
    "The Halls":    "https://www.norwich.gov.uk/thehalls/whats",
    "Hangar":       "https://fixr.co/venue/the-hangar-norwich-26779",
    "Revolucion de Cuba": "https://www.revoluciondecuba.com/events/?location=Norwich&type=Live+Music",
    "Next Door":    "https://www.fatsoma.com/p/next-door/events",
    "The Church":   "https://www.thechurchpianobar.co.uk/calendar",
}


def ordinal(n: int) -> str:
    if 11 <= n <= 13:
        return f"{n}th"
    return f"{n}{['th','st','nd','rd','th'][min(n % 10, 4)]}"


def format_date(date_str: str) -> str | None:
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
        return f"{dt.strftime('%b')} {ordinal(dt.day)}"
    except ValueError:
        return None


def shorten_venue(venue: str, aliases: dict) -> str:
    return aliases.get(venue.strip(), venue.strip())


# Substrings that mark an "image" URL as a tracking pixel / icon rather than
# a real poster (e.g. Facebook's noscript pixel on Revolución de Cuba pages).
_BAD_IMAGE_BITS = ("facebook.com/tr", "doubleclick", "/pixel", "favicon")


def _is_usable_image(url: str | None) -> bool:
    """Reject empty values, data: URIs and known tracking pixels."""
    if not url or url.startswith("data:"):
        return False
    low = url.lower()
    return not any(bit in low for bit in _BAD_IMAGE_BITS)


def _best_image_src(img_tag) -> str | None:
    """
    Pull the most useful image URL off an <img> tag, in priority order.

    Lots of the sites this scraper hits lazy-load images (the real URL
    sits in data-src/data-lazy-src/srcset while `src` holds a placeholder
    pixel or is missing entirely), so checking `src` alone silently misses
    most posters on those sites. This just tries the common lazy-load
    attributes first, then falls back to `src`, then the first URL out of
    `srcset` (srcset is "url1 1x, url2 2x" or "url1 100w, url2 300w" —
    we just want the first URL before any descriptor).

    Tracking pixels and data: URIs are rejected via _is_usable_image().
    """
    if img_tag is None:
        return None
    for attr in ("data-src", "data-lazy-src", "data-original", "src"):
        val = img_tag.get(attr)
        if _is_usable_image(val):
            return val
    srcset = img_tag.get("srcset") or img_tag.get("data-srcset")
    if srcset:
        first = srcset.split(",")[0].strip().split(" ")[0].strip()
        if _is_usable_image(first):
            return first
    return None


def _resolve_image_url(image_url: str | None, base_url: str) -> str | None:
    """Turn a possibly-relative image URL into an absolute one."""
    if not image_url:
        return None
    return urljoin(base_url, image_url)


# ── og:image fallback ─────────────────────────────────────────────────────────

# Hosts whose event pages don't carry a per-event og:image worth fetching.
_NO_OG_HOSTS = ("instagram.com", "norfolkgigguide.com", "lpsnorwich.co.uk")


def fetch_og_image(session, page_url: str, cache: dict, log) -> str | None:
    """Return the og:image (or twitter:image) of a page, cached per URL."""
    if page_url in cache:
        return cache[page_url]
    result = None
    try:
        resp = session.get(page_url, timeout=15)
        if resp.ok:
            soup = BeautifulSoup(resp.text, "lxml")
            for attrs in ({"property": "og:image"},
                          {"property": "og:image:secure_url"},
                          {"name": "twitter:image"}):
                tag = soup.find("meta", attrs=attrs)
                if tag and tag.get("content"):
                    candidate = urljoin(page_url, tag["content"].strip())
                    if _is_usable_image(candidate):
                        result = candidate
                        break
    except Exception as e:
        log(f"  ⚠  og:image fetch failed for {page_url}: {e}", "warn")
    cache[page_url] = result
    return result


def backfill_images_from_og(events: list[dict], session, log,
                            max_fetches: int = 80,
                            generic_threshold: int = 3) -> None:
    """
    For upcoming events with no poster, fetch the event's own page and use
    its og:image. Skips generic venue landing pages (no per-event poster
    there) and discards any image that turns up on `generic_threshold` or
    more backfilled events, since that's a site-wide default/logo rather
    than a poster.
    """
    if session is None:
        return

    generic_urls = set(DEFAULT_VENUE_LINKS.values())
    today = datetime.now().strftime("%Y-%m-%d")
    cache: dict[str, str | None] = {}
    fetched = 0
    filled: list[dict] = []

    for e in events:
        if e.get("image"):
            continue
        url = (e.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        parsed = urlparse(url)
        if (parsed.path in ("", "/") or url in generic_urls
                or any(h in parsed.netloc for h in _NO_OG_HOSTS)):
            continue
        if e.get("date", "") < today:
            continue

        if url not in cache:
            if fetched >= max_fetches:
                break
            fetched += 1
            time.sleep(0.5)

        img = fetch_og_image(session, url, cache, log)
        if img:
            e["image"] = img
            filled.append(e)

    counts = Counter(e["image"] for e in filled)
    dropped = 0
    for e in filled:
        if counts[e["image"]] >= generic_threshold:
            e["image"] = None
            dropped += 1

    log(f"  🖼  og:image backfill: {len(filled) - dropped} poster(s) added"
        f"{f', {dropped} generic image(s) discarded' if dropped else ''}", "dim")


# Phrases (case-insensitive) that flag an event for removal.
_FILTER_PHRASES = re.compile(
    r"\b(film\s+screening|Keyring|Book\s+Launch|Q\s+&\s+A|screening|bingo|quiz|cribbage|family\s+rave|clothes|comedy|Zine|KARAOKE|podcast|ADHD|poetry\s+night|josh\s+pugh|inspires|jury|fightmare|abreast|freakshow|ed\s+byrne|john\s+lydon|hollie\s+mcnish| cancelled|Book\s+Festival|darts|Gig\s+List\s+Book|cinema|jewellery\s+making|private\s+event)\b",
    re.IGNORECASE,
)
# Norwich-area phone numbers: 01603 followed by digits (with optional spaces/hyphens)
_FILTER_PHONE = re.compile(r"01603[\s\-]?\d")


def _normalise_for_match(name: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace for fuzzy matching."""
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def dedupe_events(events: list[dict], threshold: float = 0.6) -> list[dict]:
    """
    Remove duplicate events that share the same venue + date and have a
    similar title. This is needed because some venues (e.g. Brickmakers)
    are scraped from more than one source, so the same gig can come
    through twice with slightly different title formatting (e.g.
    "Battle Of The Bands" vs "Brickmakers Battle Of The Bands").

    Keeps the first occurrence of each duplicate group. If the kept event
    has no image but a later duplicate does, the image is borrowed across
    before the duplicate is dropped — so a gig scraped first from a
    source with no posters (e.g. the Norfolk Gig Guide) doesn't lose out
    on a poster that a second source (e.g. the venue's own site) had.
    """
    kept: list[dict] = []
    seen: list[tuple[str, str, str]] = []  # (venue, date, normalised title)

    for e in events:
        venue = e.get("venue", "").strip()
        date  = e.get("date", "").strip()
        title = _normalise_for_match(e.get("event_name", ""))

        is_dup = False
        for idx, (s_venue, s_date, s_title) in enumerate(seen):
            if s_venue != venue or s_date != date:
                continue
            if s_title == title or SequenceMatcher(None, s_title, title).ratio() >= threshold:
                is_dup = True
                if not kept[idx].get("image") and e.get("image"):
                    kept[idx]["image"] = e["image"]
                if not kept[idx].get("price") and e.get("price"):
                    kept[idx]["price"] = e["price"]
                break

        if is_dup:
            continue

        seen.append((venue, date, title))
        kept.append(e)

    return kept


def should_filter_event(event_name: str) -> bool:
    """Return True if the event should be excluded from output."""
    if _FILTER_PHRASES.search(event_name):
        return True
    if _FILTER_PHONE.search(event_name):
        return True
    return False


_LOWER_WORDS = {"a","an","the","and","or","but","for","nor","so","yet",
                "at","by","in","of","on","to","up","as","is","it","vs","vs."}


def normalise_title(name: str) -> str:
    """
    Normalise event name capitalisation.
    If the name is ALL CAPS (>85% uppercase letters), converts to title case
    with common small words (a, the, of, …) kept lowercase mid-phrase.
    Mixed-case names are returned unchanged.
    """
    alpha = [c for c in name if c.isalpha()]
    if not alpha:
        return name
    if sum(1 for c in alpha if c.isupper()) / len(alpha) <= 0.85:
        return name   # already mixed case — leave it alone

    words = name.split()
    result = []
    for i, word in enumerate(words):
        titled = word.capitalize()
        if i > 0 and word.lower() in _LOWER_WORDS:
            prev = result[-1] if result else ""
            if not prev.endswith((":", "-")):
                titled = word.lower()
        result.append(titled)
    return " ".join(result)

# ── Price extraction ──────────────────────────────────────────────────────────

_PRICE_AMOUNT = re.compile(r"£\s?(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?)")
_FREE_RE = re.compile(
    r"\bfree\s+(entry|admission|event|gig|show)\b|\bentry\s+(is\s+)?free\b|\bfree\s+to\s+enter\b",
    re.IGNORECASE,
)
# Lines on an event page that are likely to be talking about the ticket price.
_PRICE_LINE_KEYWORDS = re.compile(
    r"ticket|admission|entry|price|advance|adv\b|on\s+the\s+door|door|from\s+£",
    re.IGNORECASE,
)


def _fmt_price(v: float) -> str:
    return f"£{v:.0f}" if float(v).is_integer() else f"£{v:.2f}"


def _extract_price(text: str | None, allow_free: bool = True) -> str | None:
    """
    Turn free text into a short price label: "£12", "£10.50", "£10-£15",
    or "Free". Returns None if nothing price-like is found (the website
    then shows "Check website").
    """
    if not text:
        return None
    amounts = [float(m.replace(",", "")) for m in _PRICE_AMOUNT.findall(text)]
    amounts = [a for a in amounts if a <= 500]
    positive = [a for a in amounts if a > 0]
    if positive:
        lo, hi = min(positive), max(positive)
        return _fmt_price(lo) if lo == hi else f"{_fmt_price(lo)}-{_fmt_price(hi)}"
    if allow_free and (amounts or _FREE_RE.search(text)):   # "£0" or "free entry"
        return "Free"
    return None


def _price_from_offers(offers, allow_free: bool = True) -> str | None:
    """schema.org `offers` (dict or list) → price label, GBP only."""
    if isinstance(offers, dict):
        offers = [offers]
    if not isinstance(offers, list):
        return None
    vals: list[float] = []
    for o in offers:
        if not isinstance(o, dict):
            continue
        cur = (o.get("priceCurrency") or "GBP").upper()
        if cur != "GBP":
            continue
        for key in ("price", "lowPrice", "highPrice"):
            try:
                vals.append(float(str(o.get(key)).replace(",", "")))
            except (TypeError, ValueError):
                pass
    if not vals:
        return None
    positive = [v for v in vals if v > 0]
    if not positive:
        return "Free" if allow_free else None
    lo, hi = min(positive), max(positive)
    return _fmt_price(lo) if lo == hi else f"{_fmt_price(lo)}-{_fmt_price(hi)}"


def _iter_ld_nodes(data):
    """Yield every dict inside a JSON-LD blob (handles lists and @graph)."""
    if isinstance(data, list):
        for item in data:
            yield from _iter_ld_nodes(item)
    elif isinstance(data, dict):
        yield data
        if "@graph" in data:
            yield from _iter_ld_nodes(data["@graph"])

def fetch_page_price(session, page_url: str, cache: dict, log) -> str | None:
    """
    Look for a price on an event's own page. Order of preference:
      1. UEA ticket-box events → dedicated fetch (see fetch_uea_price)
      2. JSON-LD `offers` (structured, most reliable)
      3. A short line of visible text that mentions tickets/entry/price
         AND contains a £ amount or "free entry"
    Cached per URL.
    """
    if page_url in cache:
        return cache[page_url]
    result = None

    if "ueaticketbookings.co.uk/event/" in page_url:
        result = fetch_uea_price(session, page_url, log)
        if result:
            cache[page_url] = result
            return result
        # otherwise fall through to the JSON-LD / visible-text checks below

    try:
        resp = session.get(page_url, timeout=15)
        if resp.ok:
            soup = BeautifulSoup(resp.text, "lxml")

            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    data = json.loads(script.string or "")
                except Exception:
                    continue
                for node in _iter_ld_nodes(data):
                    if "offers" in node:
                        result = _price_from_offers(node["offers"], allow_free=False)
                        if result:
                            break
                if result:
                    break

            if not result:
                for t in soup(["script", "style", "noscript"]):
                    t.decompose()
                for line in soup.get_text("\n").split("\n"):
                    line = " ".join(line.split())
                    if 3 < len(line) <= 160 and _PRICE_LINE_KEYWORDS.search(line):
                        result = _extract_price(line, allow_free=False)
                        if result:
                            break
        
    except Exception as e:
        log(f"  ⚠  price fetch failed for {page_url}: {e}", "warn")
    cache[page_url] = result
    return result

    if ("voodoodaddysshowroom.co.uk/event/" in page_url
            or "fatsoma.com/e/" in page_url):
        result = fetch_fatsoma_linked_price(session, page_url, log)
        cache[page_url] = result
        return result
                
# ── UEA ticket-box prices (Waterfront / LCR) ─────────────────────────────────
# The price isn't on the event page. Its "Book tickets" button goes to
# /book/?show=<EventInstanceId><letters>, which just frames a Spektrix page:
#   tickets.ueaticketbookings.co.uk/.../ChooseSeats.aspx?EventInstanceId=<id>
# and THAT page has lines like "General Admission: @ £27.75 (inc. £2.75 cmsn)".

# True  = show what people actually pay (fee included, e.g. £27.75)
# False = show the face value without the booking fee (e.g. £25)
UEA_PRICE_INCLUDES_FEE = True

_UEA_TICKETS_URL = ("https://tickets.ueaticketbookings.co.uk/ueastudentsunion/"
                    "website/ChooseSeats.aspx?resize=true&EventInstanceId={}")

# Browser-like headers: the ticket site may refuse unknown scrapers.
_UEA_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
    "Referer": "https://www.ueaticketbookings.co.uk/",
}

_UEA_PRICE_RE = re.compile(
    r"@\s*£\s*(\d+(?:\.\d{1,2})?)"
    r"(?:\s*\(\s*inc\.?\s*£\s*(\d+(?:\.\d{1,2})?)\s*(?:cmsn|commission|fee)[^)]*\))?",
    re.IGNORECASE,
)
_UEA_FEE_PAREN_RE = re.compile(r"\([^)]*(?:cmsn|commission|fee)[^)]*\)", re.IGNORECASE)

# Diagnostics: log at most 3 examples of each kind of failure, so the run
# log shows WHY prices are missing without flooding it.
_UEA_NOTES: dict[str, int] = {}


def _uea_note(log, kind: str, msg: str) -> None:
    if _UEA_NOTES.get(kind, 0) < 3:
        _UEA_NOTES[kind] = _UEA_NOTES.get(kind, 0) + 1
        log(f"  ℹ  UEA price [{kind}]: {msg}", "warn")


def fetch_uea_price(session, event_page_url: str, log) -> str | None:
    """
    UEA ticket-box event page -> "Book tickets" link -> Spektrix
    ChooseSeats page -> price lines like "@ £27.75 (inc. £2.75 cmsn)".
    Never raises: any failure is logged (max 3 per kind) and returns None.
    """
    try:
        resp = session.get(event_page_url, timeout=20, headers=_UEA_HEADERS)
        if not resp.ok:
            _uea_note(log, "event-http", f"HTTP {resp.status_code} for {event_page_url}")
            return None

        # Find the EventInstanceId in the /book/?show=<id><letters> link.
        m = re.search(r"/book/\?show=(\d+)", resp.text)
        if not m:
            hints = sorted(set(re.findall(
                r"[^\s\"'<>]*(?:show=|EventInstanceId|spektrix|/book/)[^\s\"'<>]*",
                resp.text)))[:5]
            _uea_note(log, "no-book-link",
                      f"{event_page_url} len={len(resp.text)} hints={hints}")
            return None

        time.sleep(0.3)
        tix = session.get(_UEA_TICKETS_URL.format(m.group(1)),
                          timeout=20, headers=_UEA_HEADERS)
        if not tix.ok:
            _uea_note(log, "tickets-http",
                      f"HTTP {tix.status_code} instance {m.group(1)} "
                      f"server={tix.headers.get('server')!r} "
                      f"cf-ray={tix.headers.get('cf-ray')!r} "
                      f"body={tix.text[:150]!r}")
            return None

        text = BeautifulSoup(tix.text, "lxml").get_text(" ", strip=True)

        amounts: list[float] = []
        for base, fee in _UEA_PRICE_RE.findall(text):
            v = float(base)
            # The regex's "@ £X" figure is already the total when a fee is
            # shown "inc."; subtract the fee for face value if wanted.
            if fee and not UEA_PRICE_INCLUDES_FEE:
                v -= float(fee)
            amounts.append(v)

        if not amounts:
            _uea_note(log, "no-price", f"{event_page_url} - page text starts: {text[:200]!r}")
            return None

        lo, hi = min(amounts), max(amounts)
        return _fmt_price(lo) if lo == hi else f"{_fmt_price(lo)}-{_fmt_price(hi)}"

    except Exception as e:
        _uea_note(log, "exception", f"{event_page_url}: {e}")
        return None

# ── Fatsoma-backed venues

# ── Fatsoma-backed venues (Voodoo Daddy's) ───────────────────────────────────
# Voodoo's own event pages carry no price. Their title links to a Fatsoma
# page (fatsoma.com/e/...) listing tickets like:
#   "General Admission  £14.00 + £1.54 booking fee"
# Uses the same UEA_PRICE_INCLUDES_FEE switch as the UEA block, so both
# venues show prices the same way.

_FATSOMA_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
}
_FATSOMA_ROW_RE = re.compile(
    r"£\s*(\d+(?:\.\d{1,2})?)\s*\+\s*£\s*(\d+(?:\.\d{1,2})?)\s*booking\s*fee",
    re.IGNORECASE,
)


def _fatsoma_price_from_page(session, url: str, log) -> str | None:
    resp = session.get(url, timeout=20, headers=_FATSOMA_HEADERS)
    if not resp.ok:
        _uea_note(log, "fatsoma-http", f"HTTP {resp.status_code} for {url}")
        return None
    soup = BeautifulSoup(resp.text, "lxml")
    text = soup.get_text(" ", strip=True)

    amounts: list[float] = []
    for base, fee in _FATSOMA_ROW_RE.findall(text):
        v = float(base)
        if UEA_PRICE_INCLUDES_FEE:
            v += float(fee)
        amounts.append(v)

    if not amounts:
        # Fallback: structured data on the page, if there is any.
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except Exception:
                continue
            for node in _iter_ld_nodes(data):
                if "offers" in node:
                    label = _price_from_offers(node["offers"])
                    if label:
                        return label
        _uea_note(log, "fatsoma-no-price", f"{url} — page text starts: {text[:200]!r}")
        return None

    lo, hi = min(amounts), max(amounts)
    return _fmt_price(lo) if lo == hi else f"{_fmt_price(lo)}-{_fmt_price(hi)}"


def fetch_fatsoma_linked_price(session, page_url: str, log) -> str | None:
    """Voodoo's event page → its Fatsoma link → price."""
    try:
        if "fatsoma.com/e/" in page_url:
            return _fatsoma_price_from_page(session, page_url, log)
        resp = session.get(page_url, timeout=20, headers=_FATSOMA_HEADERS)
        if not resp.ok:
            _uea_note(log, "fatsoma-http", f"HTTP {resp.status_code} for {page_url}")
            return None
        m = re.search(r"https://www\.fatsoma\.com/e/[A-Za-z0-9]+(?:/[^\s\"'<>]*)?", resp.text)
        if not m:
            _uea_note(log, "fatsoma-no-link", f"no Fatsoma link on {page_url}")
            return None
        time.sleep(0.3)
        return _fatsoma_price_from_page(session, html.unescape(m.group(0)), log)
    except Exception as e:
        _uea_note(log, "fatsoma-exception", f"{page_url}: {e}")
    return None

# Venues whose gigs are also sold through UEA/Spektrix, so the cache can price them.
UEA_TICKETED_VENUES = ("epic", "brickmakers", "dead wax", "voodoo", "arts centre")


def load_uea_price_cache() -> list[dict]:
    p = Path(__file__).parent / "scraped_data" / "uea_prices.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def lookup_uea_price(event: dict, cache: list[dict]) -> str | None:
    date = event.get("date", "")
    title = _normalise_for_match(event.get("event_name", ""))
    best, best_r = None, 0.0
    for c in cache:
        if c.get("date") != date:
            continue
        r = SequenceMatcher(None, title, _normalise_for_match(c.get("name", ""))).ratio()
        if r > best_r:
            best, best_r = c, r
    return best["price"] if best and best_r >= 0.75 else None


_EPIC_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept-Language": "en-GB,en;q=0.9",
}
_EPIC_SKIP_TICKETS = re.compile(r"access|companion|carer|wheelchair", re.I)


def fetch_epic_universe_price(session, event_url: str, log) -> str | None:
    """
    Epic Studios event page -> Universe event code (data-target-id) ->
    widget page, whose embedded data lists each ticket type with its price.
    Prices there are all-in (all_in_pricing is true). Never raises.
    """
    try:
        r = None
        for _ in range(2):
            r = session.get(event_url, timeout=20, headers=_EPIC_HEADERS)
            if r.ok:
                break
            time.sleep(1)
        if r is None or not r.ok:
            _uea_note(log, "epic-http", f"HTTP {getattr(r, 'status_code', '?')} for {event_url}")
            return None

        m = re.search(r'data-target-id="([^"]+)"', r.text)
        if not m:
            return None   # no Universe widget on this page

        time.sleep(0.3)
        w = session.get(f"https://widgets.universe.com/{m.group(1)}",
                        timeout=20, headers=_EPIC_HEADERS)
        if not w.ok:
            _uea_note(log, "epic-widget-http", f"HTTP {w.status_code} for {m.group(1)}")
            return None

        soup = BeautifulSoup(w.text, "lxml")
        chunks = []
        for sc in soup.find_all("script"):
            for mm in re.finditer(r'self\.__next_f\.push\(\[1,"(.*)"\]\)', sc.string or "", re.S):
                try:
                    chunks.append(json.loads('"' + mm.group(1) + '"'))
                except Exception:
                    pass
        data = "".join(chunks)

        tickets = re.findall(
            r'"name":"([^"]*)","price":(\d+(?:\.\d+)?),[^{}]*?"state":"active","type":"Rate"',
            data)
        main = [float(p) for n, p in tickets
                if not _EPIC_SKIP_TICKETS.search(n) and float(p) > 0]
        if not main:
            main = [float(p) for n, p in tickets if float(p) > 0]
        if not main:
            _uea_note(log, "epic-no-price",
                      f"{m.group(1)}: widget has {len(tickets)} ticket(s), none priced")
            return None

        lo, hi = min(main), max(main)
        return _fmt_price(lo) if lo == hi else f"{_fmt_price(lo)}-{_fmt_price(hi)}"
    except Exception as e:
        _uea_note(log, "epic-exception", f"{event_url}: {e}")
        return None


def backfill_prices(events: list[dict], session, log, max_fetches: int = 400) -> None:
    """
    For upcoming events that still have no price, visit the event's own page
    and try to find one. Skips generic venue landing pages (they'd show
    whichever price happens to be first on the page).
    """
    if session is None:
        return

    generic_urls = set(DEFAULT_VENUE_LINKS.values())
    today = datetime.now().strftime("%Y-%m-%d")
    cache: dict[str, str | None] = {}
    uea_cache = load_uea_price_cache()
    fetched = filled = 0

    for e in events:
        venue_l = (e.get("venue") or "").lower()
        if ("ueaticketbookings.co.uk" in (e.get("url") or "")
                or (not e.get("price")
                    and any(k in venue_l for k in UEA_TICKETED_VENUES))):
            cached = lookup_uea_price(e, uea_cache)
            if cached:
                e["price"] = cached
                filled += 1
                continue
        if e.get("price"):
            continue
        url = (e.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        parsed = urlparse(url)
        if (parsed.path in ("", "/") or url in generic_urls
                or any(h in parsed.netloc for h in _NO_OG_HOSTS)):
            continue
        if e.get("date", "") < today:
            continue

        if url not in cache:
            if fetched >= max_fetches:
                break
            fetched += 1
            time.sleep(0.5)

        if "epic-tv.com/events/event/" in url:
            if url not in cache:
                cache[url] = fetch_epic_universe_price(session, url, log)
            price = cache[url]
        else:
            price = fetch_page_price(session, url, cache, log)
        if price:
            e["price"] = price
            filled += 1

    log(f"  £  price backfill: {filled} price(s) found from event pages", "dim")






# ═══════════════════════════════════════════════════════════════════════════════
# SCRAPER ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

OUTPUT_DIR     = Path.home() / "norwich-scraper" / "scraped_data"
CSV_FILE       = OUTPUT_DIR / "norwich_gigs.csv"
CSV_FIELDS     = ["venue", "event_name", "date", "url", "image", "price"]   # <- add "price"
CSV_FLAT_FILE  = OUTPUT_DIR / "norwich_gigs_flat.csv"

# Repo-relative path to the CSV already committed from a previous run. This
# is different from CSV_FILE below (where *this* run writes its own fresh
# output, under the home directory) — see run_all_scrapers() for how the
# two get merged. Assumes the script runs with its cwd at the repo root,
# which is how the GitHub Actions workflow invokes it (after
# actions/checkout, before copying the home-dir output back into
# scraped_data/).
PREV_CSV_FILE = Path("scraped_data") / "norwich_gigs.csv"

def _setup_driver():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1280,900")
    opts.add_argument(
        "user-agent=Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 Chrome/120 Safari/537.36"
    )
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=opts)


def _strip_ordinal(text: str) -> str:
    """23rd → 23, 1st → 1, etc."""
    return re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text, flags=re.IGNORECASE)


def _parse_date(text: str) -> str | None:
    """Try to turn a human date string into YYYY-MM-DD."""
    if not DATEUTIL_OK or not text:
        return None
    cleaned = _strip_ordinal(text.strip())
    year    = datetime.now().year
    for candidate in [cleaned, f"{cleaned} {year}"]:
        try:
            dt = dateutil_parse(candidate, dayfirst=True, fuzzy=True)
            if abs(dt.year - year) <= 1:
                return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
    return None

# ─────────────────────────────────────────────────────────────────────────────
# REPLACE RANGE
#   Delete everything in scrape_headless.py from the line
#       # ── Individual venue scrapers ──...
#   down to (but NOT including) the line
#       def load_manual_events(log) -> list[dict]:
#   then paste everything below this comment block in its place.
#
# REQUIRES the price helpers (_extract_price, _price_from_offers, etc.) to
# already be pasted into the file (Part 1, no. 2 from earlier), and `import json`.
# ─────────────────────────────────────────────────────────────────────────────

# ── Individual venue scrapers ─────────────────────────────────────────────────

def scrape_space_studios(driver, log) -> list[dict]:
    """
    Space Studios Norwich — Wix repeater cards (Selenium).

    URL : https://www.spacestudiosnorwich.com  (front page has current events)
    The site has no fixed URL structure for "next month" pages — the team
    running it spins up a new Wix page with an unpredictable slug each month
    (e.g. "copy-of-august-events") and links to it from the front page.

    What changed / why this was rewritten:
      * The front page now has TWO links to other listing pages: a
        "More Events" link near the top (which currently points at an OLD
        month's page) and a "Next Month" link at the bottom of the list.
        The old code only matched the labels "more events" / "month", so it
        (a) followed "More Events" into the stale page and (b) never
        recognised "Next Month", so it never reached the upcoming month.
      * Now every on-site link whose text looks like a month-navigation
        link ("More Events", "Next Month", "Month", "October Events", …) is
        queued and followed (breadth-first), with a visited set and a page
        cap so it can't loop.
      * Events already in the past are dropped (following the stale
        "More Events" page would otherwise add a whole old month).
      * Year is rolled forward when a date without a year lands well in the
        past (e.g. "Friday 2nd January" scraped in December).

    Typical card structure inside div/li[role="listitem"]:
        h2/h3       → event title
        h4 / p      → room, date, ticket label, genre (order can vary)
        img         → poster (often lazy-loaded, see _best_image_src)

    Date is found position-independently: whichever heading/paragraph
    contains an ordinal day number (1st, 2nd … 31st) is treated as the date.

    Price: pulled from the card's text (e.g. "Free Entry", "£10").
    """
    VENUE     = "Space Studios Norwich"
    URL       = "https://www.spacestudiosnorwich.com"
    MAX_PAGES = 8   # safety cap: front page + up to 7 follow-on pages

    log(f"\n{chr(9472)*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{chr(9472)*48}", "dim")

    _ORDINAL = re.compile(r"\d{1,2}(st|nd|rd|th)", re.I)
    _MONTH   = re.compile(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b",
        re.I,
    )
    # Link text that means "go to another month's listing page".
    _NEXT_LINK_RE = re.compile(
        r"^(more events|next month|month|"
        r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(?:events|listings))$",
        re.I,
    )
    _SITE_HOST = urlparse(URL).netloc.lower().replace("www.", "")

    def _norm(u: str) -> str:
        """Comparable form of a URL (ignores www., trailing slash, #fragment, ?query)."""
        p = urlparse(u)
        return f"{p.netloc.lower().replace('www.', '')}{p.path.rstrip('/')}"

    _WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    _WEEKDAY_RE = re.compile(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\b", re.I)

    def _resolve_year(raw_date: str, date_str: str, title: str) -> str:
        """
        The site prints dates with no year ("Wednesday 2nd September"), and
        Space copy/paste old pages, so a page's dates can belong to a
        different year than the one we assume. The weekday name in the text
        settles it: pick whichever of last/this/next year makes that
        weekday match the day+month, and take the one nearest today.

        If the weekday is missing, or matches in NO nearby year (i.e. the
        site's weekday and date disagree — a typo on their side), keep the
        date as scraped and log a warning so it can be checked by hand
        rather than silently "fixing" it.
        """
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return date_str

        m = _WEEKDAY_RE.search(raw_date)
        if not m:
            return date_str
        wd = _WEEKDAYS[m.group(1).lower()]

        now = datetime.now()

        def _matches(y):
            try:
                return datetime(y, dt.month, dt.day).weekday() == wd
            except ValueError:   # e.g. 29 Feb in a non-leap year
                return False

        # Preference order: this year, then next year (Dec → Jan rollover),
        # and only then last year.
        if _matches(now.year):
            return datetime(now.year, dt.month, dt.day).strftime("%Y-%m-%d")
        if _matches(now.year + 1):
            fixed = datetime(now.year + 1, dt.month, dt.day).strftime("%Y-%m-%d")
            log(f"  ℹ  Year set to {now.year + 1} for '{title}' (weekday match)", "dim")
            return fixed
        if _matches(now.year - 1):
            # Weekday only fits LAST year: either a stale page from last
            # year, or (more likely, since Space build pages by copying
            # old ones) a weekday they forgot to update. Losing a real gig
            # is worse than showing one with a wrong weekday, so keep the
            # date as scraped and flag it for a manual check.
            log(f"  ⚠  '{title}': '{raw_date}' — weekday only fits last year; "
                f"keeping {date_str}, please check", "warn")
            return date_str

        log(f"  ⚠  Weekday/date mismatch on site for '{title}': "
            f"'{raw_date}' — keeping {date_str}, please check", "warn")
        return date_str

    def _parse_cards(soup, page_url):
        """Parse every event card on the page, return list of event dicts."""
        cards = (
            soup.find_all("div", attrs={"role": "listitem"})
            or soup.find_all("li",  attrs={"role": "listitem"})
            or soup.find_all(attrs={"role": "listitem"})
        )
        log(f"  Found {len(cards)} card(s)", "dim")

        # Diagnostic: log heading structure of first card so layout changes are visible
        if cards:
            first = cards[0]
            headings = [(t.name, " ".join(t.get_text().split())[:60])
                        for t in first.find_all(["h1","h2","h3","h4","h5","p"])
                        if t.get_text(strip=True)]
            log(f"  ℹ  First card headings: {headings}", "dim")

        page_events = []
        for card in cards:
            try:
                # Title — prefer h3, fall back to h2, then h4
                title = ""
                for tag in ("h3", "h2", "h4"):
                    el = card.find(tag)
                    if el:
                        title = " ".join(el.get_text().split()).strip()
                        if title:
                            break
                if not title:
                    continue

                # Date — first h4/h5/p/span containing an ordinal AND a month
                raw_date = ""
                for el in card.find_all(["h4", "h5", "p", "span"]):
                    txt = " ".join(el.get_text().split())
                    if _ORDINAL.search(txt) and _MONTH.search(txt):
                        raw_date = txt
                        break
                # Fallback: ordinal alone (e.g. "Friday 1st")
                if not raw_date:
                    for el in card.find_all(["h4", "h5", "p", "span"]):
                        txt = " ".join(el.get_text().split())
                        if _ORDINAL.search(txt):
                            raw_date = txt
                            break

                if not raw_date:
                    log(f"  ⚠  No date element for: {title}", "warn")
                    continue

                had_year = bool(re.search(r"\d{4}", raw_date))
                if not had_year:
                    raw_date += f" {datetime.now().year}"

                date_str = _parse_date(raw_date)
                if not date_str:
                    log(f"  ⚠  Could not parse date '{raw_date}' for: {title}", "warn")
                    continue
                if not had_year:
                    date_str = _resolve_year(raw_date, date_str, title)

                # Ticket URL — prefer ticket-looking links, else any link.
                # Fall back to the site root (NOT the month sub-page) so
                # cards with no link (e.g. "Free Entry") get a stable URL.
                event_url = URL
                for a_tag in card.find_all("a", href=True):
                    href = a_tag["href"]
                    if re.search(r"ticket|book|event|wix", href, re.I):
                        event_url = href
                        break
                    event_url = href

                image_url = _resolve_image_url(_best_image_src(card.find("img")), page_url)
                price = _extract_price(card.get_text(" ", strip=True))

                page_events.append({
                    "venue":      VENUE,
                    "event_name": title,
                    "date":       date_str,
                    "url":        event_url,
                    "image":      image_url,
                    "price":      price,
                })

            except Exception as e:
                log(f"  ⚠  Card error: {e}", "warn")

        return page_events

    def _find_next_pages(soup, current_url):
        """Return every on-site 'More Events' / 'Next Month' / 'Month' style link."""
        found = []
        for a_tag in soup.find_all("a", href=True):
            label = " ".join(a_tag.get_text().split()).strip()
            if not label or not _NEXT_LINK_RE.match(label):
                continue
            next_url = urljoin(current_url, a_tag["href"])
            if urlparse(next_url).netloc.lower().replace("www.", "") != _SITE_HOST:
                continue   # ignore off-site links
            found.append((label, next_url))
        # "More Events" is the link Space most often leaves pointing at an
        # old page, so try the other kinds ("Next Month" etc.) first.
        found.sort(key=lambda lu: lu[0].lower() == "more events")
        return found

    events: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()   # (event_name, date) — dedupe across pages
    today_str = datetime.now().strftime("%Y-%m-%d")
    queue: list[str] = [URL]
    queued: set[str] = {_norm(URL)}
    pages_done = 0
    skipped_past = 0

    try:
        while queue and pages_done < MAX_PAGES:
            current_url = queue.pop(0)
            pages_done += 1
            log(f"  → Page {pages_done}: {current_url}", "dim")

            driver.get(current_url)

            # Wait for any of: listitem div, listitem li, or just an h3/h2 heading —
            # whichever Wix is currently rendering.
            for css in ('[role="listitem"]', 'h3', 'h2'):
                try:
                    WebDriverWait(driver, 15).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, css))
                    )
                    log(f"  ✓  Page ready (matched '{css}')", "dim")
                    break
                except Exception:
                    pass
            time.sleep(3)   # extra settle time for Wix JS hydration

            # Scroll to the bottom so any lazy-rendered cards / the
            # "Next Month" link (which sits below the list) are in the DOM.
            for _ in range(4):
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                time.sleep(1)

            soup = BeautifulSoup(driver.page_source, "lxml")
            page_events = _parse_cards(soup, current_url)

            new_on_page = 0
            for ev in page_events:
                if ev["date"] < today_str:
                    skipped_past += 1
                    continue
                key = (ev["event_name"].strip().lower(), ev["date"])
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                events.append(ev)
                new_on_page += 1
                log(f"  ✓  {ev['date']}  {ev['event_name']}", "ok")

            log(f"  → {new_on_page} new upcoming event(s) on this page "
                f"({len(page_events)} card(s) total)", "dim")
            if page_events:
                dates = sorted(ev["date"] for ev in page_events)
                log(f"  ℹ  Dates on this page span {dates[0]} → {dates[-1]}", "dim")
            if new_on_page == 0:
                log(f"  ⚠  Nothing new/upcoming on {current_url} — stale or "
                    f"already-seen page?", "warn")

            # Queue every month-navigation link we haven't seen yet
            candidates = _find_next_pages(soup, current_url)
            log(f"  ℹ  Month links on page: "
                f"{[(l, u.rsplit('/', 1)[-1]) for l, u in candidates] or 'none'}", "dim")
            for label, next_url in candidates:
                key = _norm(next_url)
                if key in queued:
                    continue
                queued.add(key)
                queue.append(next_url)
                log(f"  ↪  Queued '{label}' → {next_url}", "dim")

        if queue:
            log(f"  ⚠  Page cap ({MAX_PAGES}) reached with {len(queue)} link(s) unvisited", "warn")

    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    if skipped_past:
        log(f"  –  Skipped {skipped_past} past event(s)", "dim")
    log(f"  → {len(events)} event(s) total", "dim")
    return events

def scrape_norwich_arts_centre(session, log) -> list[dict]:
    """
    Norwich Arts Centre — custom-theme events grid (no longer The Events
    Calendar / tribe-events markup — that was swapped out on the venue's
    site at some point; see git history for the old class-based version
    this replaced).

    Page 1 : https://norwichartscentre.co.uk/event/category/music/
    Page N : https://norwichartscentre.co.uk/event/category/music/page/N/
    Stops on HTTP 404, a WordPress redirect back to base URL, or a page
    that yields no *new* event URLs (belt-and-braces in case pagination
    behaviour also changed).

    New markup has no distinctive card/date class names. What's reliable:
      - every event has an <a href="…/event/<slug>/…"> — appears twice per
        card (once wrapping the thumbnail, once as the h3 title link)
      - a plain text date line somewhere in the card, e.g.
        "Fri 28 Aug 2026 @ 8:00 PM"

    Strategy: collect all /event/ links, dedupe by resolved URL, walk up
    from each anchor to find its card container, pull the title from a
    heading (or the anchor text if none), and regex-search the container's
    text for a date line. This keys off URL shape + plain text rather than
    CSS classes, so it should be more resilient to future markup/styling
    changes than matching specific classes. The poster image is the same
    thumbnail that wraps the /event/ link — pulled from whichever anchor's
    <img> is found first, since one of the two duplicate anchors per card
    is always the image link.

    Price: taken from the card text if it shows one; otherwise the price
    backfill visits the event page later.
    """
    BASE  = "https://norwichartscentre.co.uk/event/category/music/"
    VENUE = "Norwich Arts Centre"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    # Anchored + excludes /event/category/... — the old unanchored version
    # of this pattern also matched the genre filter sidebar links
    # (/event/category/folk/ etc.), which polluted results with bogus
    # "events" and duplicate entries carrying the wrong (category-archive)
    # URL.
    _EVENT_HREF = re.compile(r"/event/(?!category/)[a-z0-9\-]+/?(?:$|[?#])", re.I)
    _DATE_LINE = re.compile(
        r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+\d{1,2}\s+"
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}"
        r"(\s*@\s*\d{1,2}[:.]\d{2}\s*[APap][Mm])?",
        re.IGNORECASE,
    )

    events = []
    page = 1
    seen_urls: set[str] = set()

    while True:
        url = BASE if page == 1 else f"{BASE}page/{page}/"
        log(f"  Page {page}…", "dim")
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code == 404:
                log(f"  404 — no more pages", "dim")
                break
            if page > 1 and resp.url.rstrip("/") == BASE.rstrip("/"):
                log(f"  Redirected to base — done", "dim")
                break
            soup = BeautifulSoup(resp.text, "lxml")
        except Exception as e:
            log(f"  ✗  Page {page} failed: {e}", "err")
            break

        links = soup.find_all("a", href=_EVENT_HREF)

        # Dedupe by resolved URL — thumbnail + title anchors point at the
        # same event. Keep every anchor per URL (not just the first) since
        # we need to check both for an <img> when hunting for the poster.
        by_url: dict[str, list] = {}
        for a in links:
            full_url = urljoin(url, a["href"])
            by_url.setdefault(full_url, []).append(a)

        if not by_url:
            log(f"  No event links on page {page} — done", "dim")
            break

        new_this_page = [u for u in by_url if u not in seen_urls]
        if not new_this_page:
            log(f"  No new events on page {page} — done", "dim")
            break

        log(f"  Found {len(by_url)} event link(s) ({len(new_this_page)} new)", "dim")

        for event_url, a_tags in by_url.items():
            if event_url in seen_urls:
                continue
            seen_urls.add(event_url)
            a_tag = a_tags[0]
            try:
                # Walk up to find a card-ish container that holds both the
                # title and the date text.
                container = a_tag
                card = None
                for _ in range(6):
                    container = container.find_parent(["article", "div", "li"])
                    if container is None:
                        break
                    if container.find(["h2", "h3", "h4"]) and _DATE_LINE.search(
                        container.get_text(" ", strip=True)
                    ):
                        card = container
                        break
                if card is None:
                    # Fall back to whatever the nearest reasonable ancestor was
                    card = container or a_tag

                # Title — prefer a heading inside the card, else the anchor text
                title = ""
                heading = card.find(["h2", "h3", "h4"])
                if heading:
                    title = " ".join(heading.get_text().split())
                if not title:
                    title = " ".join(a_tag.get_text().split())
                if not title:
                    log(f"  ⚠  No title for {event_url}", "warn")
                    continue

                card_text = card.get_text(" ", strip=True)
                m = _DATE_LINE.search(card_text)
                if not m:
                    log(f"  ⚠  No date found for: {title}", "warn")
                    continue

                raw_date = m.group(0)
                date_str = _parse_date(raw_date)
                if not date_str:
                    log(f"  ⚠  Could not parse date '{raw_date}' for: {title}", "warn")
                    continue

                # Poster — check both duplicate anchors for the thumbnail
                # <img> before falling back to any <img> in the card.
                img_tag = None
                for a in a_tags:
                    img_tag = a.find("img")
                    if img_tag:
                        break
                if img_tag is None:
                    img_tag = card.find("img")
                image_url = _resolve_image_url(_best_image_src(img_tag), event_url)

                price = _extract_price(card_text)

                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": event_url,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception as e:
                log(f"  ⚠  Card error ({event_url}): {e}", "warn")

        page += 1
        if page > 20:
            log("  ⚠  Reached page limit (20) — stopping", "warn")
            break
        time.sleep(1)

    log(f"  → {len(events)} event(s)", "dim")
    return events


# Venue display names as they appear on ueaticketbookings.co.uk event
# cards. Ordered longest-first so a more specific name wins over a
# shorter one it starts with when regex-matching card text (otherwise
# "The Adrian Flux Waterfront" would match inside "...Waterfront Studio"
# cards too, since alternation tries options in listed order and stops at
# the first one that matches at a given position).
_UEA_VENUE_NAMES = [
    "The Adrian Flux Waterfront Studio",
    "The Adrian Flux Waterfront",
    "The Nick Rayns LCR, UEA",
    "Voodoo Daddys Showroom",
    "Norwich Arts Centre",
    "Food Museum, Stowmarket",
    "The Brickmakers",
    "Epic Studios",
    "Dead Wax",
]
_UEA_VENUE_RE = re.compile("|".join(re.escape(v) for v in _UEA_VENUE_NAMES))

_UEA_DATE_RE = re.compile(
    r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+\d{1,2}\s+"
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{4}\b",
    re.IGNORECASE,
)

_UEA_EVENT_HREF = re.compile(r"/event/[a-z0-9\-]+/?(?:$|[?#])", re.I)

# Matches any wp-content/uploads image URL (absolute or relative), including
# double extensions like ".jpg.webp" and URLs inside srcset / style="url(...)".
_UEA_IMG_RE = re.compile(
    r"[^\s\"'()<>,]*?/wp-content/uploads/[^\s\"'()<>,]+?"
    r"\.(?:jpe?g|png|webp|gif)(?:\.webp)?",
    re.IGNORECASE,
)
_UEA_IMG_SKIP = ("logo", "icon", "favicon", "placeholder")


def _uea_find_poster(a_tags, card, event_url, page_url) -> str | None:
    """
    Find the poster for one UEA event card. Searches the raw HTML of, in
    order: the event's anchors, the card, then up to 3 ancestors (only while
    every event link inside the ancestor still points at THIS event, so we
    never grab a neighbouring card's image).
    """
    scopes = list(a_tags)
    if card is not None:
        scopes.append(card)
        node = card
        for _ in range(3):
            node = node.parent
            if node is None or getattr(node, "name", None) in (None, "body", "html"):
                break
            hrefs = {urljoin(page_url, a["href"])
                     for a in node.find_all("a", href=_UEA_EVENT_HREF)}
            if hrefs and hrefs != {event_url}:
                break
            scopes.append(node)

    for scope in scopes:
        for m in _UEA_IMG_RE.finditer(str(scope)):
            candidate = m.group(0)
            if any(bit in candidate.lower() for bit in _UEA_IMG_SKIP):
                continue
            return urljoin(page_url, candidate)
    return None


def _scrape_uea_whats_on(session, log,
                          base_url="https://www.ueaticketbookings.co.uk/whats-on/",
                          max_pages=25) -> list[dict]:
    """
    Shared crawler for ueaticketbookings.co.uk's "What's On" listing.

    This used to be filterable server-side per venue via a
    ?_sfm_venue=<Venue+Name> query param, which scrape_waterfront and
    scrape_lcr each used with their own venue value. That no longer works:
    fetching the listing with the old venue value, with the venue's
    current slug (taken from the site's own venue-filter links, e.g.
    ?_sfm_venue=Waterfront), and with no venue param at all, all return
    the identical unfiltered listing — every venue mixed together. The
    facet filtering is presumably applied client-side via JS now, which a
    plain GET never triggers, so there's no URL-based way left to ask the
    site for just one venue's events.

    So instead this fetches the single combined, paginated listing once
    and tags every event with whichever known venue name
    (_UEA_VENUE_NAMES) appears on its card — scrape_waterfront/scrape_lcr
    then just filter this combined list down to the venue(s) they want.
    Each event card is, in order:

        <a href=".../event/<slug>/">          thumbnail image link (contains the poster <img>)
        "<Weekday> <day> <Month> <year>"       date line, e.g. "Sat 29 August 2026"
        "<venue name>"                         one of _UEA_VENUE_NAMES
        #### <title>                           event title (h4)
        ###### <subtitle>                      optional subtitle (h6)
        <a href="...same event url...">CTA</a> "Book tickets" / "Selling fast" / etc.

    Posters are located by _uea_find_poster(), which searches the raw HTML
    for any /wp-content/uploads/ image URL rather than relying on <img>
    tag structure.

    Price: taken from the card text if it shows one; otherwise the price
    backfill visits the event page later (the UEA event pages carry
    structured ticket data).

    Returns {"venue", "event_name", "date", "url", "image", "price"} dicts,
    where "venue" is the full name as printed on the card (not yet run
    through DEFAULT_ALIASES).
    """
    events = []
    page = 1
    seen_urls: set[str] = set()

    while page <= max_pages:
        url = base_url if page == 1 else f"{base_url}?sf_paged={page}"
        log(f"  Page {page}…", "dim")
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code == 404:
                log(f"  404 — no more pages", "dim")
                break
            soup = BeautifulSoup(resp.text, "lxml")
        except Exception as e:
            log(f"  ✗  Page {page} failed: {e}", "err")
            break

        links = soup.find_all("a", href=_UEA_EVENT_HREF)
        by_url: dict[str, list] = {}
        for a in links:
            full_url = urljoin(url, a["href"])
            by_url.setdefault(full_url, []).append(a)

        if not by_url:
            log(f"  No event links on page {page} — done", "dim")
            break

        new_this_page = [u for u in by_url if u not in seen_urls]
        if not new_this_page:
            log(f"  No new events on page {page} — done", "dim")
            break

        log(f"  Found {len(by_url)} event link(s) ({len(new_this_page)} new)", "dim")

        for event_url, a_tags in by_url.items():
            if event_url in seen_urls:
                continue
            seen_urls.add(event_url)
            a_tag = a_tags[0]
            try:
                # Walk up to find a card-ish container with a heading, a
                # date, and a known venue name all present together.
                container = a_tag
                card = None
                for _ in range(6):
                    container = container.find_parent(["article", "div", "li"])
                    if container is None:
                        break
                    text = container.get_text(" ", strip=True)
                    if (container.find(["h4", "h3", "h2"])
                            and _UEA_DATE_RE.search(text)
                            and _UEA_VENUE_RE.search(text)):
                        card = container
                        break
                if card is None:
                    card = container or a_tag

                heading = card.find(["h4", "h3", "h2"])
                title = " ".join(heading.get_text().split()) if heading else ""
                if not title:
                    title = " ".join(a_tag.get_text().split())
                if not title:
                    log(f"  ⚠  No title for {event_url}", "warn")
                    continue

                card_text = card.get_text(" ", strip=True)

                date_m = _UEA_DATE_RE.search(card_text)
                if not date_m:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue
                date_str = _parse_date(date_m.group(0))
                if not date_str:
                    log(f"  ⚠  Could not parse date '{date_m.group(0)}' for: {title}", "warn")
                    continue

                venue_m = _UEA_VENUE_RE.search(card_text)
                if not venue_m:
                    log(f"  ⚠  No recognised venue name for: {title}", "warn")
                    continue
                venue_name = venue_m.group(0)

                image_url = _uea_find_poster(a_tags, card, event_url, url)
                if not image_url:
                    # Old approach as a last resort
                    img_tag = None
                    for a in a_tags:
                        img_tag = a.find("img")
                        if img_tag:
                            break
                    if img_tag is None:
                        img_tag = card.find("img")
                    image_url = _resolve_image_url(_best_image_src(img_tag), event_url)
                if not image_url:
                    log(f"  ⚠  No poster found for: {title}", "warn")

                price = _extract_price(card_text, allow_free=False)

                events.append({"venue": venue_name, "event_name": title,
                               "date": date_str, "url": event_url,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  [{venue_name}]  {title}", "ok")
            except Exception as e:
                log(f"  ⚠  Card error ({event_url}): {e}", "warn")

        page += 1
        time.sleep(1)

    return events


def scrape_waterfront(session, log) -> list[dict]:
    """
    Waterfront + Waterfront Studio — ueaticketbookings.co.uk.

    Pulls the combined listing via _scrape_uea_whats_on() (see that
    function's docstring for why the old per-venue ?_sfm_venue= filtering
    no longer works) and keeps only cards tagged with one of the two
    Waterfront venue names, same output shape as before.

    Note: scrape_lcr() also calls _scrape_uea_whats_on() independently, so
    the listing gets fetched twice per full run (once per venue group).
    That's a bit wasteful but keeps this function self-contained and
    matches the rest of this file's one-function-per-venue structure.
    """
    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping Waterfront (UEA ticket bookings)", "plain")
    log(f"{'─'*48}", "dim")

    all_events = _scrape_uea_whats_on(session, log)

    rename = {
        "The Adrian Flux Waterfront":       "Waterfront",
        "The Adrian Flux Waterfront Studio": "Waterfront Studio",
    }
    events = [
        {**e, "venue": rename[e["venue"]]}
        for e in all_events
        if e["venue"] in rename
    ]

    log(f"  → {len(events)} Waterfront event(s)", "dim")
    return events


def scrape_lcr(session, log) -> list[dict]:
    """
    Nick Rayns LCR — ueaticketbookings.co.uk.

    Same combined-listing approach as scrape_waterfront() — see
    _scrape_uea_whats_on() for why the old ?_sfm_venue= filtering broke.
    """
    VENUE = "Nick Rayns LCR"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    all_events = _scrape_uea_whats_on(session, log)

    events = [
        {**e, "venue": VENUE}
        for e in all_events
        if e["venue"] == "The Nick Rayns LCR, UEA"
    ]

    log(f"  → {len(events)} LCR event(s)", "dim")
    return events


def scrape_gonzos(driver, log) -> list[dict]:
    """Gonzo's Tea Room on Fatsoma."""
    return _scrape_fatsoma_profile(driver, log, "Gonzo's Tea Room",
                                   "https://www.fatsoma.com/p/gonzostworoom/events")


def scrape_next_door(driver, log) -> list[dict]:
    """Next Door — hidden cocktail bar with jazz and DJs ("selectors"), on Fatsoma."""
    return _scrape_fatsoma_profile(driver, log, "Next Door",
                                   "https://www.fatsoma.com/p/next-door/events")


def _scrape_fatsoma_profile(driver, log, VENUE: str, BASE_URL: str) -> list[dict]:
    """
    A venue's Fatsoma page — Fatsoma (Selenium + incremental JSON-LD harvesting).

    Fatsoma client-side renders most events, AND uses virtual scrolling that
    removes off-screen DOM nodes. Two-stage strategy:

    1. After each scroll step, grab driver.page_source and parse every
       <script type="application/ld+json"> block for Event objects.
    2. Accumulate results in a seen-URL dict so removed-from-DOM cards are
       not lost.

    Paginates via ?page=N until a page yields zero new events.

    Poster images come for free here: JSON-LD Event objects almost always
    carry an "image" field (a string, or occasionally a list of strings —
    handled below by just taking the first entry in that case).

    Prices come from the same JSON-LD block: the Event's "offers" field is
    read by _price_from_offers().
    """
    import json as _json

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE} (Fatsoma)", "plain")
    log(f"{'─'*48}", "dim")

    def _harvest_page_source(html: str, seen: dict) -> int:
        """Parse JSON-LD Event blocks from html; add new ones to seen{url→event}.
        Returns count of newly added events."""
        added = 0
        soup = BeautifulSoup(html, "lxml")
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = _json.loads(script.string or "")
            except Exception:
                continue
            if data.get("@type") != "Event":
                continue
            name      = (data.get("name") or "").strip()
            start_iso = data.get("startDate", "")
            event_url = (data.get("url") or "").strip()
            if not name or not start_iso or not event_url:
                continue
            if event_url in seen:
                continue
            date_str = start_iso[:10]          # "2026-05-22T22:…" → "2026-05-22"

            raw_image = data.get("image")
            if isinstance(raw_image, list):
                image_url = raw_image[0] if raw_image else None
            elif isinstance(raw_image, dict):
                # Occasionally an ImageObject {"@type": "ImageObject", "url": "..."}
                image_url = raw_image.get("url")
            else:
                image_url = raw_image or None

            seen[event_url] = {
                "venue":      VENUE,
                "event_name": name,
                "date":       date_str,
                "url":        event_url,
                "image":      image_url,
                "price":      _price_from_offers(data.get("offers")),
            }
            added += 1
        return added

    all_seen: dict = {}   # url → event dict, persists across pages
    page = 1

    while True:
        url = BASE_URL if page == 1 else f"{BASE_URL}?page={page}"
        log(f"  Loading page {page}…", "dim")

        try:
            driver.get(url)
            WebDriverWait(driver, 15).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, 'div[data-theme="event-card"]')
                )
            )
            time.sleep(1.5)
        except Exception:
            log(f"  No cards on page {page} — done paginating", "dim")
            break

        # Harvest initial load
        before = len(all_seen)
        _harvest_page_source(driver.page_source, all_seen)
        log(f"  After initial load: {len(all_seen) - before} new event(s)", "dim")

        # Scroll incrementally, harvesting after each step
        no_new_scrolls = 0
        for scroll_n in range(30):   # safety cap
            driver.execute_script("window.scrollBy(0, 800);")
            time.sleep(1.0)
            newly_added = _harvest_page_source(driver.page_source, all_seen)
            if newly_added:
                log(f"  Scroll {scroll_n+1}: +{newly_added} event(s) (total {len(all_seen)})", "dim")
                no_new_scrolls = 0
            else:
                no_new_scrolls += 1
                if no_new_scrolls >= 3:
                    # Three consecutive scrolls with nothing new → bottom of page
                    break

        found_on_page = len(all_seen) - before
        log(f"  → {found_on_page} new event(s) on page {page}", "dim")

        if found_on_page == 0:
            log(f"  No new events on page {page} — done paginating", "dim")
            break

        page += 1
        if page > 10:
            log("  ⚠  Reached page limit (10) — stopping", "warn")
            break

        time.sleep(1)

    events = list(all_seen.values())
    for ev in events:
        log(f"  ✓  {ev['date']}  {ev['event_name']}", "ok")
    log(f"  → {len(events)} {VENUE} event(s) total", "dim")
    return events


def scrape_voodoos(session, log) -> list[dict]:
    """
    Voodoo Daddy's Showroom — Fatsoma card layout.
    """
    URL   = "https://www.voodoodaddysshowroom.co.uk/events/"
    VENUE = "Voodoo Daddy's Showroom"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        resp = session.get(URL, timeout=15)
        soup = BeautifulSoup(resp.text, "lxml")
        cards = soup.find_all("div", class_="card__wrapper")
        log(f"  Found {len(cards)} card(s)", "dim")
        for card in cards:
            try:
                h3 = card.find("h3", class_="card__heading")
                if not h3:
                    continue
                a = h3.find("a")
                title = a.get_text(strip=True) if a else h3.get_text(strip=True)
                link  = a["href"] if a and a.get("href") else ""
                if not title:
                    continue
                de  = card.find("span", class_="meta--date")
                raw = de.get_text(strip=True) if de else ""
                date_str = _parse_date(raw) if raw else None
                if not date_str:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue
                image_url = _resolve_image_url(_best_image_src(card.find("img")), URL)
                price = _extract_price(card.get_text(" ", strip=True))
                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": link,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception:
                continue
    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} event(s)", "dim")
    return events


def scrape_holloway(driver, log) -> list[dict]:
    """
    The Holloway — Vue.js rendered, requires Selenium.
    """
    URL   = "https://thehollowaynorwich.com/events"
    VENUE = "The Holloway"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        driver.get(URL)
        time.sleep(5)
        soup  = BeautifulSoup(driver.page_source, "lxml")
        cards = soup.find_all("div", class_="event-card")
        log(f"  Found {len(cards)} card(s)", "dim")
        for card in cards:
            try:
                h3    = card.find("h3")
                title = h3.get_text(strip=True) if h3 else ""
                if not title:
                    continue
                de   = card.find("p", class_="date")
                raw  = de.get_text(strip=True) if de else ""
                date_str = _parse_date(raw) if raw else None
                if not date_str:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue
                image_url = _resolve_image_url(_best_image_src(card.find("img")), URL)
                price = _extract_price(card.get_text(" ", strip=True))
                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": URL,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception:
                continue
    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} event(s)", "dim")
    return events


def scrape_epic_studios(driver, log) -> list[dict]:
    """
    Epic Studios — event links on epic-tv.com (Selenium).
    """
    URL   = "https://epic-tv.com/events"
    VENUE = "Epic Studios"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        driver.get(URL)
        time.sleep(4)
        soup  = BeautifulSoup(driver.page_source, "lxml")
        links = soup.find_all("a", href=re.compile(r"/events/event/"))
        log(f"  Found {len(links)} event link(s)", "dim")
        for a in links:
            try:
                h3    = a.find("h3")
                title = h3.get_text(strip=True) if h3 else ""
                if not title:
                    continue
                sm   = a.find("small")
                raw  = sm.get_text(strip=True) if sm else ""
                date_str = _parse_date(raw) if raw else None
                if not date_str:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue
                link = a.get("href", "")
                if link and not link.startswith("http"):
                    link = "https://epic-tv.com" + link
                image_url = _resolve_image_url(_best_image_src(a.find("img")), link)
                price = _extract_price(a.get_text(" ", strip=True))
                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": link,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception:
                continue
    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} event(s)", "dim")
    return events


def scrape_dead_wax(session, log) -> list[dict]:
    """
    Dead Wax — Squarespace eventlist (static HTML, requests).
    URL: https://www.deadwaxnorwich.pub/whats-on
    Each event is an <article class="eventlist-event"> with:
        h1.eventlist-title > a  → title + link
        time.event-date         → datetime attr (ISO) or text fallback
        img (eventlist-column-thumbnail) → poster, usually Squarespace-CDN
                                            and often lazy-loaded via
                                            data-src (see _best_image_src)
    """
    VENUE = "Dead Wax"
    URL   = "https://www.deadwaxnorwich.pub/whats-on"

    log(f"\n{chr(9472)*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{chr(9472)*48}", "dim")

    events = []
    try:
        resp = session.get(URL, timeout=15)
        resp.raise_for_status()
        soup     = BeautifulSoup(resp.content, "lxml")
        articles = soup.find_all("article", class_="eventlist-event")
        log(f"  Found {len(articles)} article(s)", "dim")

        for art in articles:
            try:
                title_el = art.find("h1", class_="eventlist-title")
                if not title_el:
                    continue
                a_el  = title_el.find("a")
                title = " ".join((a_el or title_el).get_text().split())
                link  = urljoin(URL, a_el["href"]) if a_el and a_el.get("href") else URL
                if not title:
                    continue

                date_el  = art.find("time", class_="event-date")
                raw_date = ""
                if date_el:
                    raw_date = (date_el.get("datetime")
                                or " ".join(date_el.get_text().split()))
                date_str = _parse_date(raw_date) if raw_date else None
                if not date_str:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue

                image_url = _resolve_image_url(_best_image_src(art.find("img")), link)
                price = _extract_price(art.get_text(" ", strip=True))

                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": link,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception as e:
                log(f"  ⚠  Article error: {e}", "warn")

    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} Dead Wax event(s)", "dim")
    return events


def scrape_brickmakers_gig_guide(session, log) -> list[dict]:
    """
    Norfolk Gig Guide — scrape all pages and return only Brickmakers gigs.

    Page structure:
        div.gig_bg
          div.large-4 col 0 → act name   (h3 > a)
          div.large-4 col 1 → date       (h3 text, e.g. "Wednesday 20 May 2026")
          div.large-4 col 2 → venue      (h3 > a)

    This listing site is text-only — no per-gig artwork anywhere in
    gig_bg — so "image" is always left as None here. dedupe_events() will
    backfill it from scrape_brickmakers_website() if that source has a
    poster for the same date/act. The same goes for "price": the listing
    has no prices, so it's left as None and borrowed from the website
    scrape by dedupe_events() where available.

    Stops paginating when a page returns no gig_bg divs.
    """
    VENUE      = "The Brickmakers - Norwich"
    BASE_URL   = "https://www.norfolkgigguide.com/"
    VENUE_SLUG = "The+Brickmakers+-+Norwich"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping Norfolk Gig Guide → {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    page   = 1

    while True:
        url = f"{BASE_URL}?pg={page}&searchList=&searchFor="
        log(f"  Fetching page {page}…", "dim")

        try:
            resp = session.get(url, timeout=15)
            resp.raise_for_status()
        except Exception as e:
            log(f"  ✗  Page {page} failed: {e}", "err")
            break

        soup = BeautifulSoup(resp.text, "lxml")
        gigs = soup.select("div.gig_bg")

        if not gigs:
            log(f"  No gigs on page {page} — done paginating", "dim")
            break

        found_on_page = 0
        for gig in gigs:
            cols = gig.select("div.large-4.columns")
            if len(cols) < 3:
                continue

            # Venue — third column
            venue_tag = cols[2].select_one("h3 a")
            if not venue_tag:
                continue
            venue_name = venue_tag.get_text(strip=True)
            if "brickmakers" not in venue_name.lower():
                continue

            # Act name — first column
            act_tag  = cols[0].select_one("h3 a")
            act_name = act_tag.get_text(strip=True) if act_tag else cols[0].get_text(strip=True)

            # Date — second column h3 text ("Wednesday 20 May 2026")
            date_tag = cols[1].select_one("h3")
            date_str = _parse_date(date_tag.get_text(strip=True)) if date_tag else None

            if not date_str:
                log(f"  ⚠  No date for: {act_name}", "warn")
                continue

            # Detail URL — link on the act name
            act_href = act_tag["href"] if act_tag and act_tag.get("href") else ""
            event_url = BASE_URL.rstrip("/") + act_href if act_href.startswith("/") else act_href or BASE_URL

            events.append({
                "venue":      VENUE,
                "event_name": act_name,
                "date":       date_str,
                "url":        event_url,
                "image":      None,
                "price":      None,
            })
            log(f"  ✓  {date_str}  {act_name}", "ok")
            found_on_page += 1

        log(f"  → {found_on_page} Brickmakers gig(s) on page {page}", "dim")
        page += 1

        # Safety cap — gig guide unlikely to exceed 20 pages of upcoming events
        if page > 20:
            log("  ⚠  Reached page limit (20) — stopping", "warn")
            break

        time.sleep(0.5)   # be polite between requests

    log(f"  → {len(events)} Brickmakers gig(s) total", "dim")
    return events


def scrape_brickmakers_website(driver, log) -> list[dict]:
    """
    The Brickmakers — direct scrape from their own website (Selenium).
    URL: https://brickmakersnorwich.co.uk/home/brickmakers/brickmakers-gigs/

    Each gig lives in a div.wp-block-media-text__content block, which is
    the *text* half of a WordPress "media + text" block — the image half
    is a sibling div.wp-block-media-text__media containing the poster
    <img>, not inside .content itself. So the poster is fetched from the
    text block's parent (the outer wp-block-media-text wrapper), not from
    inside content.

    The first <p> inside .content holds the event info in <strong> tags:

        Variation A (separate strongs):
            <strong>Wed 3rd June:</strong>
            <strong>ACT NAME</strong>
            <strong>8pm</strong>

        Variation B (date:title in one strong):
            <strong>Sat 13th June:Brickmakers Battle Of The Bands</strong>
            <strong>8pm</strong>

    Junk titles (FREE ENTRY, TICKETS HERE, phone numbers, etc.) are skipped.

    Price: taken from the whole text block (e.g. "Entry £5", "FREE ENTRY").
    """
    VENUE = "The Brickmakers - Norwich"
    URL   = "https://brickmakersnorwich.co.uk/home/brickmakers/brickmakers-gigs/"

    # Strings that are not act names
    _JUNK = re.compile(
        r"^(free\s+entry|tickets?\s+(here|available|on\s+sale)|doors?\s+\d|"
        r"\d{5}[\s\-]?\d+|cask\s+master|£\d|\d+\s*(am|pm)$|^uk$|"
        r"entry\s+£|no\s+entry|\+\s+support)",
        re.IGNORECASE,
    )

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping Brickmakers (website)", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        driver.get(URL)
        try:
            WebDriverWait(driver, 15).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div.wp-block-media-text__content")
                )
            )
        except Exception:
            pass
        time.sleep(3)

        soup   = BeautifulSoup(driver.page_source, "lxml")
        blocks = soup.find_all("div", class_="wp-block-media-text__content")
        log(f"  Found {len(blocks)} content block(s)", "dim")

        for block in blocks:
            try:
                first_p = block.find("p")
                if not first_p:
                    continue
                strongs = [s.get_text(strip=True)
                           for s in first_p.find_all("strong")
                           if s.get_text(strip=True)]
                if not strongs:
                    continue

                date_str = None
                title    = None

                for i, s in enumerate(strongs):
                    # Variation B: "Date:Title" fused in one strong
                    if ":" in s:
                        parts          = s.split(":", 1)
                        date_candidate = parts[0].strip()
                        title_candidate = parts[1].strip() if len(parts) > 1 else ""
                        parsed = _parse_date(date_candidate)
                        if parsed:
                            date_str = parsed
                            if title_candidate and not _JUNK.match(title_candidate):
                                title = title_candidate
                            else:
                                # Title must come from a later strong
                                for s2 in strongs[i + 1:]:
                                    if re.fullmatch(
                                            r"\d{1,2}[\.:]*\d{0,2}\s*(am|pm)?",
                                            s2, re.IGNORECASE):
                                        continue
                                    if not _JUNK.match(s2):
                                        title = s2
                                        break
                            break
                    else:
                        # Variation A: pure date string (may end with colon)
                        parsed = _parse_date(s.rstrip(":"))
                        if parsed:
                            date_str = parsed
                            for s2 in strongs[i + 1:]:
                                if re.fullmatch(
                                        r"\d{1,2}[\.:]*\d{0,2}\s*(am|pm)?",
                                        s2, re.IGNORECASE):
                                    continue
                                if not _JUNK.match(s2):
                                    title = s2
                                    break
                            break

                if not date_str or not title:
                    if date_str:  # date found but no usable title — silently skip
                        pass
                    else:
                        log(f"  ⚠  Could not parse block: {strongs[:3]}", "warn")
                    continue

                # Poster — sibling .wp-block-media-text__media div, under
                # the shared wp-block-media-text parent wrapper.
                image_url = None
                wrapper = block.find_parent(class_=re.compile(r"wp-block-media-text\b"))
                if wrapper:
                    media_div = wrapper.find(class_="wp-block-media-text__media")
                    if media_div:
                        image_url = _resolve_image_url(_best_image_src(media_div.find("img")), URL)

                price = _extract_price(block.get_text(" ", strip=True))

                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": URL,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")

            except Exception as e:
                log(f"  ⚠  Block error: {e}", "warn")

    except Exception as e:
        log(f"  ✗  Brickmakers website failed: {e}", "err")

    log(f"  → {len(events)} Brickmakers website event(s)", "dim")
    return events

# Music-related keywords used to filter Madder Market and The Halls
_MUSIC_KEYWORDS = re.compile(
    r"\b(tribute|band|live\s+music|music|concert|gig|singer|quartet|"
    r"orchestra|choir|jazz|blues|rock|folk|acoustic|duo|ensemble|"
    r"recital|symphony|philharmonic|swing|soul|reggae|pop|punk|metal|"
    r"country|classical|string|brass|violin|piano|guitar|drum|"
    r"vocalist|songwriter|covers|disco|funk|latin|afrobeat|afro|"
    r"hip.?hop|r&b|rnb|electronic|ambient|indie|alternative|"
    r"flamenco|tango|cabaret|burlesque|beatles|bowie|elvis|"
    r"tour|live\s+show|evening\s+of|night\s+of|sounds\s+of|"
    r"songs\s+of|music\s+of|hits\s+of|the\s+music\s+of|"
    r"motown|abba|queen|fleetwood\s+mac|dire\s+straits|"
    r"sixties|seventies|eighties|nineties|noughties|"
    r"in\s+concert|unplugged|a\s*cappella|gospel|opera|ukulele|"
    r"years\s+of|decades\s+of|experience|floyd|elton|bee\s+gees|"
    r"showband|big\s+band|singalong|sing-along)\b",
    re.IGNORECASE,
)


def _is_music_event(text: str) -> bool:
    """Return True if the event text (title, or title + description) looks
    like a music/tribute act. Pass in as much surrounding text as is
    available — many tribute acts are just a band name (e.g. "The
    Counterfeit Sixties") with no obvious music keyword in the title alone,
    so callers should include any short description/subtitle text too."""
    return bool(_MUSIC_KEYWORDS.search(text))


# Phrases identifying non-gig posts (recurring deals/classes) that show up
# mixed in with real events on Revolución de Cuba's Norwich listing.
_NON_GIG = re.compile(
    r"\b(salsa\s+class(es)?|cuban\s+salsa|tapas|happy\s+hour|brunch|"
    r"lunch\s+deal|industria|good\s+sunday|good\s+time)\b",
    re.IGNORECASE,
)


def scrape_madder_market(driver, log) -> list[dict]:
    """
    Madder Market Theatre — Spektrix booking system (Selenium).
    URL: https://booking.maddermarket.co.uk/Events

    Only include events whose title matches music-related keywords
    (tribute, band, music, concert, etc.) to filter out plays/comedy.

    Card structure (MUI):
        h2.MuiTypography-root  → event title
        p  (first date-like)   → date text (e.g. "Fri 05 June 2026")
        a[href*="EventId"]     → "More Info" link
        img (MuiCardMedia-ish) → poster, usually a Spektrix-hosted asset
    """
    VENUE    = "Madder Market Theatre"
    BASE_URL = "https://booking.maddermarket.co.uk"
    URL      = f"{BASE_URL}/Events"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        driver.get(URL)
        # Wait for MUI card grid to load
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, "div.MuiCard-root, div.EventItem")
            )
        )
        time.sleep(3)

        # Scroll to load any lazy-rendered cards
        for _ in range(5):
            driver.execute_script("window.scrollBy(0, 800);")
            time.sleep(1)

        soup  = BeautifulSoup(driver.page_source, "lxml")
        cards = soup.find_all("div", class_=re.compile(r"MuiCard-root|EventItem", re.I))
        log(f"  Found {len(cards)} card(s)", "dim")

        for card in cards:
            try:
                # Title — h2 inside the card
                h2 = card.find("h2")
                if not h2:
                    continue
                title = " ".join(h2.get_text().split())
                if not title:
                    continue

                # Filter: only keep music-related events. Match against the
                # whole card's text (title + any subtitle/description), not
                # just the title — lots of tribute acts are just a band name
                # ("The Counterfeit Sixties", "Legends of Motown") with no
                # music keyword in the title itself.
                card_text = card.get_text(" ", strip=True)
                if not _is_music_event(card_text):
                    log(f"  –  Skipped (non-music): {title}", "dim")
                    continue

                # Date — <p style="text-transform: capitalize;"> contains "Fri 05 June 2026"
                # Fall back to any <p> with a month name if the style attribute isn't present.
                date_str = None
                for p in card.find_all("p"):
                    style = p.get("style", "")
                    raw   = p.get_text(strip=True)
                    if "text-transform" in style and re.search(
                            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b", raw, re.I):
                        date_str = _parse_date(raw)
                        if date_str:
                            break
                if not date_str:
                    for p in card.find_all("p"):
                        raw = p.get_text(strip=True)
                        if re.search(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b", raw, re.I):
                            date_str = _parse_date(raw)
                            if date_str:
                                break
                if not date_str:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue

                # Link — "More Info" or "Book Now" anchor
                link = URL
                a_tag = card.find("a", href=re.compile(r"EventId", re.I))
                if a_tag:
                    href = a_tag.get("href", "")
                    link = href if href.startswith("http") else BASE_URL + href

                image_url = _resolve_image_url(_best_image_src(card.find("img")), link)
                price = _extract_price(card_text)

                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": link,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception as e:
                log(f"  ⚠  Card error: {e}", "warn")

    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} Madder Market music event(s)", "dim")
    return events


def scrape_the_halls(session, log) -> list[dict]:
    """
    The Halls Norwich — Norwich City Council events listing (static HTML).
    URL: https://www.norwich.gov.uk/thehalls/whats

    Each event is an <article class="box-link ..."> with:
        div.box-link__title > a  → event title + relative URL
        div.field (plain text)   → date text (e.g. "Thursday 6 August 2026")
        img                      → thumbnail, usually elsewhere in the
                                    article rather than inside the title div

    Only events with music-related keywords in the title are kept.
    """
    VENUE    = "The Halls"
    BASE_URL = "https://www.norwich.gov.uk"
    URL      = f"{BASE_URL}/thehalls/whats"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        resp = session.get(URL, timeout=15)
        resp.raise_for_status()
        soup     = BeautifulSoup(resp.text, "lxml")
        articles = soup.find_all("article", class_=re.compile(r"box-link", re.I))
        log(f"  Found {len(articles)} article(s)", "dim")

        for art in articles:
            try:
                # Title + link
                title_div = art.find("div", class_="box-link__title")
                if not title_div:
                    continue
                a_tag = title_div.find("a", href=True)
                if not a_tag:
                    continue
                title = " ".join(a_tag.get_text().split())
                href  = a_tag["href"]
                link  = href if href.startswith("http") else BASE_URL + href
                if not title:
                    continue

                # Filter: only keep music-related events. Match against the
                # whole article's text, not just the title (see Madder
                # Market scraper for why).
                article_text = art.get_text(" ", strip=True)
                if not _is_music_event(article_text):
                    log(f"  –  Skipped (non-music): {title}", "dim")
                    continue

                # Date — div.field--name-localgov-text-plain contains "Saturday 6 June 2026\n7.30pm"
                date_str = None
                date_field = art.find("div", class_=re.compile(r"field--name-localgov-text-plain", re.I))
                if date_field:
                    # getText with separator so <br> becomes a space; take first line (the date)
                    raw = date_field.get_text(" ", strip=True)
                    # raw may be "Saturday 6 June 2026 7.30pm" — dateutil handles trailing time fine
                    date_str = _parse_date(raw)
                if not date_str:
                    # Fallback: any div whose class contains "field" and has a day/month word
                    for field in art.find_all("div", class_=re.compile(r"field", re.I)):
                        raw = field.get_text(" ", strip=True)
                        if re.search(r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
                                     r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b", raw, re.I):
                            date_str = _parse_date(raw)
                            if date_str:
                                break
                if not date_str:
                    log(f"  ⚠  No date for: {title}", "warn")
                    continue

                image_url = _resolve_image_url(_best_image_src(art.find("img")), link)
                price = _extract_price(article_text)

                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": link,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception as e:
                log(f"  ⚠  Article error: {e}", "warn")

    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} The Halls event(s)", "dim")
    return events


def scrape_hangar_fixr(session, log) -> list[dict]:
    """
    The Hangar (Norwich) — fixr.co venue page (server-rendered Next.js).
    URL: https://fixr.co/venue/the-hangar-norwich-26779

    Fixr's venue page is server-rendered, so a plain requests.get() returns
    the full event list without needing Selenium. Each event is a single
    <a href="/event/..."> card, but Fixr doesn't mark up title/date/venue
    as separate elements in any stable way — the card's combined text just
    concatenates the event title (it appears twice back-to-back, once from
    an image alt attribute and once from a heading), then a
    "Weekday D Month" date, then "<Venue>, <Town>". So instead of relying
    on specific child tags, this pulls everything from the anchor's full
    text via regex, which should survive minor markup changes. The poster
    is the anchor's own <img>, same one whose alt text duplicates the title.
    """
    VENUE = "The Hangar"
    URL   = "https://fixr.co/venue/the-hangar-norwich-26779"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE} (Fixr)", "plain")
    log(f"{'─'*48}", "dim")

    _DATE_RE = re.compile(
        r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+\d{1,2}\s+"
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b",
        re.IGNORECASE,
    )

    events = []
    try:
        resp = session.get(URL, timeout=15)
        resp.raise_for_status()
        soup  = BeautifulSoup(resp.text, "lxml")
        links = soup.find_all("a", href=re.compile(r"/event/"))
        log(f"  Found {len(links)} event link(s)", "dim")

        seen_urls = set()
        for a_tag in links:
            try:
                href = a_tag["href"]
                link = href if href.startswith("http") else urljoin(URL, href)
                if link in seen_urls:
                    continue

                text = " ".join(a_tag.get_text(" ", strip=True).split())
                if not text:
                    continue

                m = _DATE_RE.search(text)
                if not m:
                    log(f"  ⚠  No date found in card text: {text[:60]}", "warn")
                    continue

                raw_date   = m.group(0)
                title_part = text[:m.start()].strip()
                if not title_part:
                    continue

                # Title is typically duplicated back-to-back in the card's
                # combined text (once from an <img alt>, once from a
                # heading), e.g. "Some Gig Title Some Gig Title" — collapse
                # that down to a single "Some Gig Title".
                dup_match = re.match(r"^(.+?)\s+\1$", title_part)
                title = dup_match.group(1).strip() if dup_match else title_part.strip()

                if not title:
                    continue

                date_str = _parse_date(raw_date)
                if not date_str:
                    log(f"  ⚠  Could not parse date '{raw_date}' for: {title}", "warn")
                    continue

                image_url = _resolve_image_url(_best_image_src(a_tag.find("img")), link)
                price = _extract_price(text)

                seen_urls.add(link)
                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": link,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")
            except Exception as e:
                log(f"  ⚠  Card error: {e}", "warn")

    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} {VENUE} event(s)", "dim")
    return events


def scrape_revolucion_de_cuba(session, log) -> list[dict]:
    """
    Revolución de Cuba, Norwich — live music/DJ nights (requests + regex).
    URL: https://www.revoluciondecuba.com/events/?location=Norwich&type=Live+Music

    Two quirks this scraper works around:

    1. The ?location=/?type= query params only drive client-side JS
       filtering — a plain requests.get() ignores them and returns every
       event across every Revolución de Cuba bar in the country. So this
       scraper fetches the whole listing, then keeps only "View Event"
       links whose URL contains "/events/norwich/" (the location is baked
       into the URL itself, so this is reliable regardless of the page's
       CSS/JS).

    2. The listing page never shows a date at all — only the event's own
       page does, as a heading like "From 28th Aug 2026 to 30th Aug 2026".
       For a single one-off event that's just the one day repeated; for a
       recurring event (checked directly: a "Barney Holmes!" event whose
       description still lists four dates going back to April) that
       heading only shows the *next upcoming* date — the site itself does
       the "what's coming up" filtering, so this scraper just takes the
       first date in that range and doesn't need to parse the recurring
       schedule out of the description text. This does mean one extra
       page fetch per Norwich event, but there are usually only a
       handful — and since the poster is only ever findable on that same
       detail page, we were fetching it anyway.

    Poster: the page's og:image meta tag is preferred (the old "first
    <img> before the date heading" approach was picking up Facebook's
    tracking pixel, https://www.facebook.com/tr?...). The old hero-image
    search is kept as a fallback, and _best_image_src() now rejects
    tracking pixels.

    Price: the description paragraph on the detail page is checked for a
    £ amount or "free entry". If none is found the price backfill (which
    reads the event page's structured data) gets a second go, and after
    that the website shows "Check website".

    The listing also mixes in non-gig posts under "Norwich" (weekly salsa
    classes, the Sunday tapas deal, Happy Hour, etc.) which aren't really
    "live music" in the way this site cares about. Unlike the Madder
    Market/The Halls scrapers, this doesn't require a music-keyword match
    to keep an event — RDC gig titles are often just an artist name
    ("Barney Holmes!", "Mambo Kings") with no music-related word anywhere
    on the page, so requiring one would drop real gigs. Instead it
    excludes by matching known non-gig phrases (salsa class, tapas, happy
    hour, etc.) and keeps everything else.
    """
    VENUE = "Revolucion de Cuba"
    LISTING_URL = "https://www.revoluciondecuba.com/events/?location=Norwich&type=Live+Music"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        resp = session.get(LISTING_URL, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        norwich_links = soup.find_all("a", href=re.compile(r"/events/norwich/\d+/"))
        # De-duplicate by resolved URL — a card can contain more than one
        # anchor pointing at the same event (e.g. the image is often also
        # a link).
        by_url = {}
        for a in norwich_links:
            url = urljoin(LISTING_URL, a["href"])
            by_url.setdefault(url, a)
        log(f"  Found {len(by_url)} Norwich event link(s) on the listing page", "dim")

        for event_url, a_tag in by_url.items():
            try:
                # Title — nearest heading above the "View Event" link, within its card.
                title = ""
                container = a_tag
                for _ in range(5):
                    container = container.find_parent(["article", "div", "li"])
                    if container is None:
                        break
                    heading = container.find(["h1", "h2", "h3", "h4", "h5"])
                    if heading and heading.get_text(strip=True):
                        title = heading.get_text(strip=True)
                        break
                if not title:
                    log(f"  ⚠  Could not find a title for {event_url}", "warn")
                    continue

                # The date (and the poster) only live on the event's own page.
                detail_resp = session.get(event_url, timeout=15)
                detail_soup = BeautifulSoup(detail_resp.text, "lxml")

                date_tag = None
                for tag in detail_soup.find_all(["h4", "h5", "h6"]):
                    if re.search(r"\bfrom\b.*\bto\b", tag.get_text(strip=True), re.IGNORECASE):
                        date_tag = tag
                        break
                if not date_tag:
                    log(f"  ⚠  No date range found for: {title}", "warn")
                    continue

                m = re.search(r"from\s+(.+?)\s+to\s+", date_tag.get_text(strip=True), re.IGNORECASE)
                date_str = _parse_date(m.group(1).strip()) if m else None
                if not date_str:
                    log(f"  ⚠  Could not parse date '{date_tag.get_text(strip=True)}' for: {title}", "warn")
                    continue

                # Description — the paragraph right after the date heading.
                desc_tag = date_tag.find_next("p")
                description = desc_tag.get_text(" ", strip=True) if desc_tag else ""
                combined = f"{title} {description}"

                if _NON_GIG.search(combined):
                    log(f"  –  Skipped (deal/class, not a gig): {title}", "dim")
                    continue

                # Poster — prefer the page's og:image (already-fetched soup,
                # so no extra request). Fall back to the first <img> before
                # the date heading (the hero banner), then any image at all;
                # _best_image_src() rejects tracking pixels.
                image_url = None
                og = detail_soup.find("meta", attrs={"property": "og:image"})
                if og and og.get("content"):
                    candidate = urljoin(event_url, og["content"].strip())
                    if _is_usable_image(candidate):
                        image_url = candidate

                if not image_url:
                    hero_img = None
                    for img in detail_soup.find_all("img"):
                        if not _is_usable_image(_best_image_src(img)):
                            continue
                        if img.sourceline is not None and date_tag.sourceline is not None \
                                and img.sourceline < date_tag.sourceline:
                            hero_img = img
                            break
                    if hero_img is None:
                        for img in detail_soup.find_all("img"):
                            if _is_usable_image(_best_image_src(img)):
                                hero_img = img
                                break
                    image_url = _resolve_image_url(_best_image_src(hero_img), event_url)

                # Price — only look in the description paragraph, never the
                # whole page (the page footer/menu is full of unrelated £
                # amounts). None if there isn't one; the backfill or the
                # site's "Check website" text covers that.
                price = _extract_price(description)

                events.append({"venue": VENUE, "event_name": title,
                               "date": date_str, "url": event_url,
                               "image": image_url, "price": price})
                log(f"  ✓  {date_str}  {title}", "ok")

                time.sleep(0.5)  # be polite between per-event detail-page requests

            except Exception as e:
                log(f"  ⚠  Event error ({event_url}): {e}", "warn")

    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} {VENUE} event(s)", "dim")
    return events

_CHURCH_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_CHURCH_DATE = re.compile(
    r"\b(?:mon|tues?|wednes|wed|thurs?|fri|satur|sat|sun)(?:day)?\b[\s,*]*"
    r"(?:(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})|([a-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?)\b", re.I)
# Calendar entries that aren't gigs: drinks offers, private parties, closures.
_CHURCH_NOT_A_GIG = re.compile(
    r"\d+\s*% off|\boff all\b|\boffer\b|happy hour|birthday party|private (?:party|hire|event|function)|"
    r"\bclosed\b|room hire", re.I)


def _church_date(m, today) -> str | None:
    day = m.group(1) or m.group(4)
    month = _CHURCH_MONTHS.get((m.group(2) or m.group(3) or "")[:3].lower())
    if not month:
        return None
    # The calendar has no years: take the date's next occurrence, allowing
    # for entries from the last few weeks that haven't been taken down yet.
    from datetime import date as _date
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            d = _date(year, month, int(day))
        except ValueError:
            continue
        if (d - today).days >= -45:
            return d.isoformat()
    return None


def parse_church_calendar(html: str, today) -> list[dict]:
    """The Church Piano Bar's calendar is one long list: a date heading
    ("Wednesday december 9th", "SUNDAY DECEMBER 13th - 7-8pm"), then the
    act as a heading, then a description. No years, links or pictures."""
    soup = BeautifulSoup(html, "lxml")
    block_tags = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li")
    blocks = []
    for el in soup.find_all(block_tags):
        if el.find_parent(block_tags):
            continue
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip(" *")
        if text:
            blocks.append(text)
    is_date = lambda t: len(t) <= 60 and _CHURCH_DATE.search(t)  # noqa: E731
    events, i = [], 0
    while i < len(blocks):
        m = is_date(blocks[i])
        if not m:
            i += 1
            continue
        date_str = _church_date(m, today)
        j, title = i + 1, ""
        while j < len(blocks) and not is_date(blocks[j]):
            if not title and blocks[j].upper() not in ("PLUS", "PLUS:"):
                title = blocks[j]
            j += 1
        details = " ".join(blocks[i:j])
        i = j
        if not date_str or not title or len(title) > 120 or _CHURCH_NOT_A_GIG.search(title):
            continue
        events.append({"date": date_str, "event_name": title, "details": details})
    return events


def scrape_church_piano_bar(session, log) -> list[dict]:
    """
    The Church Piano Bar — piano bar in St Michael-at-Plea, Redwell Street
    (BaseKit site, static HTML; see parse_church_calendar).
    """
    from datetime import date as _date
    URL   = "https://www.thechurchpianobar.co.uk/calendar"
    VENUE = "The Church Piano Bar"

    log(f"\n{'─'*48}", "dim")
    log(f"  Scraping {VENUE}", "plain")
    log(f"{'─'*48}", "dim")

    events = []
    try:
        resp = None
        for attempt in range(3):               # the site sometimes answers 503 at first
            resp = session.get(URL, timeout=20)
            if resp.status_code == 200:
                break
            time.sleep(3 * (attempt + 1))
        if resp is None or resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code if resp is not None else '?'}")
        for e in parse_church_calendar(resp.text, _date.today()):
            events.append({"venue": VENUE, "event_name": e["event_name"], "date": e["date"],
                           "url": URL, "image": None, "price": _extract_price(e["details"])})
            log(f"  ✓  {e['date']}  {e['event_name']}", "ok")
    except Exception as e:
        log(f"  ✗  {VENUE} failed: {e}", "err")

    log(f"  → {len(events)} event(s)", "dim")
    return events


def load_manual_events(log) -> list[dict]:
    """
    Load hand-added events from manual_events.csv, which lives in the same
    repo folder as this script (alongside add_manual_event.py). This file
    is never written to by the scraper — only appended to by
    add_manual_event.py — so entries persist across every daily run.

    An optional "image" column is supported (add_manual_event.py can be
    extended to prompt for a poster URL); if the column is absent or a
    row's cell is blank, "image" is just left as None, same as any other
    scraper that couldn't find one.

    Events whose date has already passed are silently dropped here, so
    nobody needs to come back and delete old entries by hand.

    Rows are tagged with "_manual": True so the keyword filter further
    down (screening/bingo/quiz/etc.) skips them — an event someone
    deliberately typed in shouldn't get auto-filtered because its title
    happens to contain one of those words. They still go through the
    normal duplicate check, in case a manually-added event later shows up
    from a scraper too.
    """
    manual_file = Path(__file__).parent / "manual_events.csv"

    log(f"\n{'─'*48}", "dim")
    log(f"  Loading manual events", "plain")
    log(f"{'─'*48}", "dim")

    if not manual_file.exists():
        log(f"  No manual_events.csv found — skipping", "dim")
        return []

    today = datetime.now().strftime("%Y-%m-%d")
    events = []
    try:
        with open(manual_file, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                venue      = (row.get("venue") or "").strip()
                event_name = (row.get("event_name") or "").strip()
                date       = (row.get("date") or "").strip()
                url        = (row.get("url") or "").strip()
                image      = (row.get("image") or "").strip() or None
                price      = (row.get("price") or "").strip() or None
                if not venue or not event_name or not date:
                    log(f"  ⚠  Skipping incomplete row: {row}", "warn")
                    continue

                if date < today:
                    log(f"  –  Skipping past event: {date}  {event_name}", "dim")
                    continue

                events.append({
                    "venue":      venue,
                    "event_name": event_name,
                    "date":       date,
                    "url":        url,
                    "image":      image,
                    "_manual":    True,
                })
                log(f"  ✓  {date}  {venue} — {event_name}", "ok")

    except Exception as e:
        log(f"  ✗  Failed to read manual_events.csv: {e}", "err")

    log(f"  → {len(events)} manual event(s)", "dim")
    return events


def load_previous_events(path: Path, log) -> list[dict]:
    """Read yesterday's already-committed CSV, if present, so a venue that
    scrapes 0 events today can fall back to its last-known listing instead
    of vanishing from the output entirely."""
    if not path.exists():
        log(f"  No previous CSV found at {path} — nothing to fall back on", "dim")
        return []

    events = []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                venue      = (row.get("venue") or "").strip()
                event_name = (row.get("event_name") or "").strip()
                date       = (row.get("date") or "").strip()
                url        = (row.get("url") or "").strip()
                image      = (row.get("image") or "").strip() or None
                price      = (row.get("price") or "").strip() or None
                if venue and event_name and date:
                    events.append({"venue": venue, "event_name": event_name,
                                    "date": date, "url": url, "image": image,
                                    "price": price})
                if venue and event_name and date:
                    events.append({"venue": venue, "event_name": event_name,
                                    "date": date, "url": url, "image": image})
    except Exception as e:
        log(f"  ⚠  Failed to read previous CSV: {e}", "warn")

    return events
# ─────────────────────────────────────────────────────────────────────────────
# ARCHIVE + CHANGE REPORT
#
# PASTE this whole block into scrape_headless.py directly ABOVE the line
#       # ── Orchestrator ──...
# (i.e. after load_previous_events). Then make the two small edits listed at
# the bottom of this file.
# ─────────────────────────────────────────────────────────────────────────────

from collections import defaultdict

ARCHIVE_FIELDS    = CSV_FIELDS + ["first_seen", "last_seen", "status"]
ARCHIVE_FILE      = OUTPUT_DIR / "norwich_gigs_archive.csv"         # written by this run
PREV_ARCHIVE_FILE = Path("scraped_data") / "norwich_gigs_archive.csv"  # committed copy
CHANGES_FILE      = OUTPUT_DIR / "changes_latest.md"               # overwritten each run
CHANGES_LOG_FILE  = OUTPUT_DIR / "changes_log.csv"                 # appended each run

# status values:
#   upcoming - currently listed, date today or later
#   happened - was listed, and its date has passed
#   removed  - vanished from the listings BEFORE its date (cancelled? sold out? delisted?)

_ARCHIVE_MATCH_RATIO = 0.75


def _read_archive(path: Path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("venue") and row.get("event_name") and row.get("date"):
                rows.append({k: (row.get(k) or "") for k in ARCHIVE_FIELDS})
    return rows


def _same_event(title_a: str, title_b: str) -> bool:
    a, b = _normalise_for_match(title_a), _normalise_for_match(title_b)
    return a == b or SequenceMatcher(None, a, b).ratio() >= _ARCHIVE_MATCH_RATIO


def update_archive_and_report(events: list[dict], log) -> None:
    """
    Merge this run's events into the permanent archive and write a report of
    what's new / lost / back since the last run. Call AFTER venue aliases and
    title normalisation have been applied, so names match the stored ones.
    Never raises - a problem here must not stop the main CSV being written.
    """
    try:
        today = datetime.now().strftime("%Y-%m-%d")
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M")

        # ── Load the existing archive (repo copy first, then local) ──
        archive: list[dict] = []
        for p in (PREV_ARCHIVE_FILE, ARCHIVE_FILE):
            if p.exists():
                archive = _read_archive(p)
                log(f"  📚  Loaded archive: {len(archive)} event(s) from {p}", "dim")
                break

        baseline = not archive
        if baseline:
            # First ever run: seed from yesterday's live CSV so nothing is lost.
            for e in load_previous_events(PREV_CSV_FILE, log):
                archive.append({
                    "venue": e["venue"], "event_name": e["event_name"],
                    "date": e["date"], "url": e.get("url") or "",
                    "image": e.get("image") or "", "price": e.get("price") or "",
                    "first_seen": today, "last_seen": today,
                    "status": "upcoming" if e["date"] >= today else "happened",
                })
            log(f"  📚  No archive yet - seeded with {len(archive)} event(s) from the previous CSV", "warn")

        # Snapshot for the "lost" safeguard below
        prev_upcoming_by_venue = Counter(a["venue"] for a in archive if a["status"] == "upcoming")

        index: dict[tuple[str, str], list[int]] = defaultdict(list)
        for i, a in enumerate(archive):
            index[(a["venue"], a["date"])].append(i)

        matched: set[int] = set()
        added, reinstated = [], []

        # ── Merge today's events ──
        for ev in events:
            venue, date = ev.get("venue", ""), ev.get("date", "")
            name = ev.get("event_name", "")
            carried = ev.get("_carried", False)   # copied from yesterday, not freshly scraped
            hit = None
            for i in index.get((venue, date), []):
                if i not in matched and _same_event(archive[i]["event_name"], name):
                    hit = i
                    break

            if hit is not None:
                matched.add(hit)
                row = archive[hit]
                was_removed = row["status"] == "removed"
                row["event_name"] = name or row["event_name"]
                for k in ("url", "image", "price"):          # refresh, but never blank out
                    if ev.get(k):
                        row[k] = ev[k]
                if not carried:
                    row["last_seen"] = today
                row["status"] = "upcoming" if date >= today else "happened"
                if was_removed and date >= today:
                    reinstated.append(row)
            else:
                row = {
                    "venue": venue, "event_name": name, "date": date,
                    "url": ev.get("url") or "", "image": ev.get("image") or "",
                    "price": ev.get("price") or "",
                    "first_seen": today, "last_seen": today,
                    "status": "upcoming" if date >= today else "happened",
                }
                archive.append(row)
                index[(venue, date)].append(len(archive) - 1)
                matched.add(len(archive) - 1)
                if date >= today:
                    added.append(row)

        # ── Anything listed last time but not today ──
        removed = []
        for i, row in enumerate(archive):
            if i in matched or row["status"] != "upcoming":
                continue
            if row["date"] < today:
                row["status"] = "happened"      # natural: the gig date passed
            else:
                row["status"] = "removed"       # vanished early
                removed.append(row)

        # ── Safeguard: a venue losing most of its listings is probably a broken scraper ──
        suspect = []
        lost_by_venue = Counter(r["venue"] for r in removed)
        for v, n in lost_by_venue.items():
            before = prev_upcoming_by_venue.get(v, 0)
            if n >= 5 and before and n / before >= 0.6:
                suspect.append((v, n, before))

        # ── Write the archive ──
        archive.sort(key=lambda r: (r["date"], r["venue"], r["event_name"]))
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        with open(ARCHIVE_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=ARCHIVE_FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(archive)

        # ── Write the change report ──
        def _lines(rows):
            rows = sorted(rows, key=lambda r: (r["date"], r["venue"]))
            return [f"- {r['date']}  **{r['venue']}** - {r['event_name']}" for r in rows] or ["- (none)"]

        report = [f"# Changes - {now_s}", ""]
        if baseline:
            report += ["_First archive run - baseline created from the previous CSV; "
                       "'new' and 'lost' lists below are relative to that._", ""]
        if suspect:
            report += ["## ⚠ Possible scrape problems", ""]
            report += [f"- **{v}**: {n} of {b} upcoming events vanished at once - "
                       f"check the scraper before trusting this" for v, n, b in suspect]
            report.append("")
        report += [f"## 🆕 New ({len(added)})", "", *_lines(added), ""]
        report += [f"## ❌ Lost before their date ({len(removed)})", "", *_lines(removed), ""]
        if reinstated:
            report += [f"## ↩ Back again ({len(reinstated)})", "", *_lines(reinstated), ""]
        CHANGES_FILE.write_text("\n".join(report), encoding="utf-8")

        # cumulative log of every change ever detected
        new_log = not CHANGES_LOG_FILE.exists()
        prev_log = PREV_ARCHIVE_FILE.parent / CHANGES_LOG_FILE.name
        if new_log and prev_log.exists():
            CHANGES_LOG_FILE.write_text(prev_log.read_text(encoding="utf-8"), encoding="utf-8")
            new_log = False
        with open(CHANGES_LOG_FILE, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new_log:
                w.writerow(["detected", "change", "venue", "event_name", "event_date"])
            for label, rows in (("new", added), ("lost", removed), ("back", reinstated)):
                for r in rows:
                    w.writerow([now_s, label, r["venue"], r["event_name"], r["date"]])

        # ── Console summary ──
        log(f"\n{'─'*48}", "dim")
        log(f"  📚  Archive: {len(archive)} event(s) total "
            f"({sum(1 for r in archive if r['status'] == 'happened')} happened, "
            f"{sum(1 for r in archive if r['status'] == 'upcoming')} upcoming, "
            f"{sum(1 for r in archive if r['status'] == 'removed')} removed early)", "ok")
        log(f"  🆕  {len(added)} new   ❌  {len(removed)} lost   ↩  {len(reinstated)} back", "ok")
        for v, n, b in suspect:
            log(f"  ⚠  {v}: {n}/{b} events vanished - scraper may be broken", "warn")
        for r in sorted(added, key=lambda r: r["date"])[:30]:
            log(f"     + {r['date']}  {r['venue']} - {r['event_name']}", "ok")
        for r in sorted(removed, key=lambda r: r["date"])[:30]:
            log(f"     - {r['date']}  {r['venue']} - {r['event_name']}", "warn")
        log(f"  📝  Report: {CHANGES_FILE}", "dim")

    except Exception as e:
        log(f"  ⚠  Archive/report step failed (main CSV unaffected): {e}", "warn")


# ─────────────────────────────────────────────────────────────────────────────
# EDIT 1 - in run_all_scrapers(), in the carry-forward loop, tag carried events
# so the archive doesn't pretend they were freshly seen:
#
#         e["venue"] = venue_short
#         e["_carried"] = True          # <-- add this line
#         events.append(e)
#
# EDIT 2 - in run_all_scrapers(), right after the loop that applies aliases /
# normalise_title / blank image+price, and BEFORE "OUTPUT_DIR.mkdir(...)":
#
#     update_archive_and_report(events, log)
#
# ALSO (small bug I spotted): in load_previous_events(), the rows get appended
# twice - the second `if venue and event_name and date:` block (the one without
# "price") should be deleted. Otherwise every carried-forward event is doubled
# and the duplicate loses its price.
#
# GITHUB ACTIONS: make sure the step that copies output back into scraped_data/
# copies the new files too: norwich_gigs_archive.csv, changes_latest.md and
# changes_log.csv - and that they're included in your `git add`. The archive
# only persists between runs if it gets committed.
# ─────────────────────────────────────────────────────────────────────────────
# ── Orchestrator ──────────────────────────────────────────────────────────────

def run_all_scrapers(log, on_complete, stop_flag: threading.Event):
    """
    Runs all venue scrapers in sequence, writes the CSV, then calls
    on_complete(csv_path_or_None).  Designed to run in a daemon thread.
    """
    def _check():
        return stop_flag.is_set()

    if not SELENIUM_OK:
        log("  ✗  Selenium not installed — run 'Install Deps' first.", "err")
        on_complete(None)
        return
    if not DATEUTIL_OK:
        log("  ✗  python-dateutil not installed — run 'Install Deps' first.", "err")
        on_complete(None)
        return

    events = []
    driver = None
    session = None
    if REQUESTS_OK:
        session = requests.Session()
        session.headers["User-Agent"] = "Mozilla/5.0 Norwich-Gigs/1.0"

    try:
        log("🌐  Starting headless Chrome…", "dim")
        driver = _setup_driver()
        log("  ✓  Chrome ready", "ok")

        if not _check():
            events += scrape_space_studios(driver, log)

        # Selenium scrapers (JS-rendered sites)
        for fn in [scrape_gonzos, scrape_next_door, scrape_holloway, scrape_epic_studios,
                   scrape_brickmakers_website, scrape_madder_market]:
            if _check():
                break
            events += fn(driver, log)

        # Session-based (static HTML) scrapers
        # NOTE: scrape_brickmakers_gig_guide pulls from norfolkgigguide.com — active ✓
        if session:
            for fn in [
                scrape_norwich_arts_centre,
                scrape_waterfront,
                scrape_lcr,
                scrape_voodoos,
                scrape_dead_wax,
                scrape_brickmakers_gig_guide,
                scrape_the_halls,
                scrape_hangar_fixr,
                scrape_revolucion_de_cuba,
                scrape_church_piano_bar,
            ]:
                if _check():
                    break
                events += fn(session, log)

    except Exception as e:
        log(f"\n  ✗  Unexpected error: {e}", "err")
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass

    # Merge in hand-added events from manual_events.csv (see load_manual_events
    # for why this lives outside the scraped `events` list up to this point).
    events += load_manual_events(log)

    # ── Fallback: fill gaps for venues that scraped 0 events today ──────────
    # A venue coming back empty usually means the scrape got blocked or the
    # site's markup changed (see the per-scraper try/except blocks above,
    # which log "✗ ... failed" but let the whole run continue rather than
    # crash). Rather than let that venue's listing disappear from the site
    # for a day, carry forward its still-upcoming gigs from yesterday's CSV
    # until it scrapes successfully again. Venues that DID return events
    # today always use the fresh data — this only backfills true blanks.
    scraped_venues_today = {
        shorten_venue(e.get("venue", ""), DEFAULT_ALIASES) for e in events
    }
    today_str = datetime.now().strftime("%Y-%m-%d")
    previous_events = load_previous_events(PREV_CSV_FILE, log)
    carried_forward = 0
    for e in previous_events:
        venue_short = shorten_venue(e.get("venue", ""), DEFAULT_ALIASES)
        if venue_short in scraped_venues_today:
            continue  # scraped fine today — trust the fresh data
        if e.get("date", "") < today_str:
            continue  # already in the past — don't resurrect it
        e["venue"] = venue_short
        events.append(e)
        carried_forward += 1
    if carried_forward:
        log(f"  ↺  Carried forward {carried_forward} event(s) from yesterday's "
            f"CSV for venue(s) that scraped 0 events today", "warn")

    if stop_flag.is_set():
        log("\n⏹  Stopped — partial results discarded.", "warn")
        on_complete(None)
        return

    if not events:
        log("\n⚠  No events collected.", "warn")
        on_complete(None)
        return

    # Sort, dedupe, filter, normalise venue names, then write CSV
    events.sort(key=lambda e: e.get("date", ""))

    # Drop duplicate events (same venue + date, similar title) — happens
    # when a venue like Brickmakers is scraped from more than one source.
    # (dedupe_events also backfills a missing image from a duplicate that
    # has one — see its docstring.)
    before_dedupe = len(events)
    events = dedupe_events(events)
    removed_dupes = before_dedupe - len(events)
    if removed_dupes:
        log(f"  ⚑  Removed {removed_dupes} duplicate event(s)", "warn")

    # Drop events matching the keyword/phone-number filter (manual events are
    # exempt — see load_manual_events)
    before_filter = len(events)
    events = [e for e in events
              if e.get("_manual") or not should_filter_event(e.get("event_name", ""))]
    dropped = before_filter - len(events)
    if dropped:
        log(f"  ⚑  Filtered out {dropped} event(s) (screening/bingo/quiz/cribbage/private event/phone)", "warn")

    # For events that still have no poster, try the og:image on the event's
    # own page (skips generic venue landing pages and discards site-wide
    # default images — see backfill_images_from_og).
    log(f"\n{'─'*48}", "dim")
    log(f"  Backfilling missing prices from event pages", "plain")
    log(f"{'─'*48}", "dim")
    backfill_prices(events, session, log)

    # Apply venue aliases so the CSV already has short names
    for e in events:
        e["venue"]      = shorten_venue(e.get("venue", ""), DEFAULT_ALIASES)
        e["event_name"] = normalise_title(e.get("event_name", ""))
        e["image"]      = e.get("image") or ""
        e["price"]      = e.get("price") or ""   # blank → site shows "Check website"

    no_image_count = sum(1 for e in events if not e["image"])
    log(f"  🖼  {len(events) - no_image_count}/{len(events)} event(s) have a poster image", "dim")
    no_price_count = sum(1 for e in events if not e["price"])
    log(f"  £  {len(events) - no_price_count}/{len(events)} event(s) have a price", "dim")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(events)

    # Second, flat-format CSV: one row per event, "Aug 16th,Venue,Event Name"
    # (no header, no url/image columns, date shown as "Mon Dth" via format_date()).
    with open(CSV_FLAT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for e in events:
            display_date = format_date(e.get("date", "")) or e.get("date", "")
            writer.writerow([display_date, e.get("venue", ""), e.get("event_name", "")])

    log(f"\n✅  {len(events)} event(s) written to {CSV_FILE}", "ok")
    log(f"✅  {len(events)} event(s) written to {CSV_FLAT_FILE}", "ok")
    on_complete(str(CSV_FILE))



# ═══════════════════════════════════════════════════════════════════════════════
# CONSOLE RUNNER (replaces the GUI's log box and Start button)
# ═══════════════════════════════════════════════════════════════════════════════

def console_log(msg: str, tag: str = "plain") -> None:
    """Print progress straight to the terminal instead of a GUI log box."""
    print(msg)


def main() -> int:
    result_path = {"csv": None}

    def on_complete(csv_path):
        result_path["csv"] = csv_path

    stop_flag = threading.Event()  # never set — headless run always runs to completion

    console_log("🌐  Norwich Gigs — headless scrape starting…")
    run_all_scrapers(console_log, on_complete, stop_flag)

    if not result_path["csv"]:
        console_log("\n✗  No CSV was produced — see errors/warnings above.")
        return 1

    console_log(f"\n✓  Done. CSV written to: {result_path['csv']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
