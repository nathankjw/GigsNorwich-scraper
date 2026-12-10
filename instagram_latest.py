"""
The newest post on @gigsnorwich, for the "Latest on Instagram" box on the home page.

Posts come from a Behold JSON feed (behold.so): Behold connects to the Instagram
account and gives a web address that returns the latest posts as data, with no
Instagram tokens to renew. The address goes in blogger/site_config.json:

    "INSTAGRAM": {"behold_feed_url": "https://feeds.behold.so/..."}

The site build fetches it once per run (each fetch counts as one "view" on
Behold's free plan: 1,200 a month, and the build uses a few a day). If the
address is missing or the fetch fails, the box is simply left off the page.
"""
from __future__ import annotations

import json
import re
import urllib.request

USER_AGENT = "NorwichGigs/1.0 ( https://www.norwichgigs.com ; norwichgigs@gmail.com )"


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def short_caption(text: str, limit: int = 150) -> str:
    """The caption's opening, cut at a word, without hashtags or extra blank lines."""
    text = re.sub(r"(^|\s)#\w+", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:-")
    return cut + "…"


def latest_post(feed_url: str, fetch=_get) -> dict | None:
    """{"url", "image", "width", "height", "alt", "caption", "date", "type"} for
    the newest post, or None if there isn't one or the feed can't be read."""
    if not feed_url:
        return None
    try:
        feed = fetch(feed_url)
    except Exception as e:            # network, bad JSON, Behold down: just skip the box
        print(f"Instagram box: couldn't read the Behold feed ({e})")
        return None
    posts = [p for p in feed.get("posts") or [] if p.get("permalink")]
    if not posts:
        return None
    p = max(posts, key=lambda p: p.get("timestamp", ""))
    size = (p.get("sizes") or {}).get("medium") or {}
    image = size.get("mediaUrl") or (p.get("thumbnailUrl") if p.get("mediaType") == "VIDEO" else p.get("mediaUrl"))
    if not image:
        return None
    kind = "reel" if p.get("isReel") else {"VIDEO": "video", "CAROUSEL_ALBUM": "carousel"}.get(p.get("mediaType"), "image")
    return {
        "url": p["permalink"],
        "image": image,
        "width": int(size.get("width") or 700),
        "height": int(size.get("height") or 700),
        "alt": (p.get("altText") or "").strip(),
        "caption": short_caption(p.get("prunedCaption") or p.get("caption") or ""),
        "date": (p.get("timestamp") or "")[:10],
        "type": kind,
    }
