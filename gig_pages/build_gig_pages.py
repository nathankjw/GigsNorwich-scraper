#!/usr/bin/env python3
"""
Builds a page for every gig - the Norwich Gigs equivalent of a Headfirst
event page - as a plain static website for GitHub Pages.

Inputs : scraped_data/norwich_gigs.json   (gigs + extra details from event_details.py)
         blogger/site_config.json         (venue names / logos / links, GIG_PAGES settings)
         gig_pages/style.css
Output : gig_pages/dist/
           index.html                     all upcoming gigs, by month
           gigs/<slug>/index.html         one page per gig
           gigs/<slug>/gig.ics            add-to-calendar file
           assets/style.css, sitemap.xml, robots.txt, 404.html

Usage (from the repo root):  python3 gig_pages/build_gig_pages.py [--today YYYY-MM-DD]

Links between pages are relative, so the site works both at
https://<user>.github.io/<repo>/ (before the custom domain is set up) and at
GIG_PAGES.site_url. Canonical links and the sitemap use site_url.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "blogger"))
from build_blogger_page import (  # noqa: E402  (shared with the home page build)
    LISTEN_ICONS, MONTHS, assign_gig_slugs, blogger_img, build_home, clean_name, divider_html, gig_key, no_long_dash,
    offer, ordinal, own_link, poster_url, row_html, ticket_url, tidy_event_text, tracked,
)

sys.path.insert(0, str(ROOT))
import artist_links  # noqa: E402  (artist names -> MusicBrainz links)
import wikidata_info  # noqa: E402  (descriptions, genres, Wikipedia and extra links from Wikidata)
import instagram_latest  # noqa: E402  (newest @gigsnorwich post, for the home page)

EVENTS_JSON = ROOT / "scraped_data" / "norwich_gigs.json"
ARTISTS: dict = {}       # artist_links.py's saved lookups (set in main)
WIKIDATA: dict = {}      # wikidata_info.py's saved lookups (set in main)
ARTIST_FIXES: dict = {}  # hand fixes from scraped_data/sources/artist_overrides.json
SITE_PAGES = ROOT / "site_pages"      # the site's other pages (About Us, Venues...), edit these
CONFIG = ROOT / "blogger" / "site_config.json"
CSS = HERE / "style.css"
FONTS_CSS = HERE / "fonts.css"
FONTS_DIR = HERE / "assets" / "fonts"
# Nathan's hand-drawn icons: assets/hand-icons/<font awesome name>.svg (e.g. music.svg
# replaces "fas fa-music" everywhere). Any icon without a drawing stays Font Awesome.
HAND_ICONS_DIR = HERE / "assets" / "hand-icons"
# Venue photos for the Venues page cards: assets/venues/<name>.jpg, published at
# https://www.norwichgigs.com/assets/venues/<name>.jpg
VENUE_PHOTOS_DIR = HERE / "assets" / "venues"
# Stand-in pictures for gigs without a poster, one per venue:
# assets/placeholders/<venue>.jpg (or .png/.webp), named after the venue as in
# its venue page address: waterfront.jpg, church.jpg, next-door.jpg... These
# replace the VENUE_LOGOS links in site_config.json.
PLACEHOLDERS_DIR = HERE / "assets" / "placeholders"
PAGE_CSS = ""  # style sheet put inside every page (set in main) - saves a request before first paint
DIST = HERE / "dist"

LONDON = ZoneInfo("Europe/London")
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
GA_ID = "G-DVR3H0T1TK"

# ── Pieces of the main site's Blogger theme, so the gig pages look the same ──
# (logo = the Header widget image; menu = the Main Menu link list; sidebar =
# the visible "About Us" and "Promote Your Gig" widgets.) Update here if the
# Blogger theme changes.
# The site logo, kept in gig_pages/assets (copied to /assets/ on the site).
LOGO = "/assets/norwichgigs-logo.png"   # full size, used for social media previews
LOGO_IMG = ('<img src="/assets/norwichgigs-logo-240.webp" '
            'srcset="/assets/norwichgigs-logo-240.webp 240w, /assets/norwichgigs-logo-360.webp 360w, '
            '/assets/norwichgigs-logo-480.webp 480w" sizes="(max-width: 980px) 155px, 262px" '
            'alt="Norwich Gigs - live music in Norwich" width="480" height="220">')
MENU = [("Home", ""), ("Tonight", "tonight/"), ("Venues", "p/music-venues-in-our-city.html"),
        ("Archive", "archive/")]
# Under "More" at the end of the menu bar.
MENU_MORE = [("List your event", "p/list-your-gig.html"), ("Advertise with us", "p/advertise.html"),
             ("About us", "p/aboutus.html")]
# Mobile bottom bar: (icon, label, path, which pages light it up).
BOTTOM_NAV = [
    ("fa-music", "Gigs", "", ("/", "/gigs/")),
    ("fa-moon", "Tonight", "tonight/", ("/tonight/", "/this-weekend/")),
    ("fa-map-marker-alt", "Venues", "p/music-venues-in-our-city.html", ("/p/music-venues-in-our-city.html", "/venues/")),
    ("fa-box-archive", "Archive", "archive/", ("/archive/",)),
]
# The "More" panel above the bar.
MORE_NAV = [
    ("fas fa-glass-cheers", "This weekend", "/this-weekend/"),
    ("fas fa-calendar-plus", "List your gig", "/p/list-your-gig.html"),
    ("fas fa-bullhorn", "Advertise", "/p/advertise.html"),
    ("fas fa-info-circle", "About us", "/p/aboutus.html"),
    ("fab fa-instagram", "Instagram", "https://instagram.com/gigsnorwich"),
]
TEAM_PHOTOS = [
    ("Nathan", "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEj50-D7KcvkWMvOC1BK3FxYGLm2zvP2y_paEv2C"
               "PE4T0Pu8FL3a7sdIupY4JD2X7oiFtqNvm-JDgr-AeJGaPHLYyd7uuyl-Y5h5dViEupdGY7IpCpV_XwOZ7kmIDjszbWRjDvaX1vd"
               "rKEEPtnY1_gZdk_MuVAdgVj3bK1YbByVJgPkoSYiYv49WKdlB3kQ/s320/NW.webp"),
    ("Trish", "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEjcGdC2ZCX8ZHBzLsdwDdpVVcanHLojdjKrDef5"
              "GLkVI2RIgSYMWoXfU1I76r1AMO_7wsdYXKavtrTNTdnKXy28zZPchO_9lLg4Dc-HOv6tf0lepKNZCkAUuzQOnmAZODB2FOCPl"
              "f9R9d239w9Nvks-3CBSh-m1EOnfw3YBIDKt4ZCivUvOvntOgZbMK9U/s320/TD.webp"),
]
ADVERTISE_PAGE = "p/advertise.html"
STAR = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">'
        '<path d="M12 2l2.9 6.6L22 9.3l-5 4.9 1.2 7.1L12 17.8l-6.2 3.5L7 14.2 2 9.3l7.1-.7z"/></svg>')


def site_link(home_url: str, path: str) -> str:
    """A page on the main (Blogger) site: "" -> home, "p/x.html", "#searchInput"."""
    return path if path.startswith("http") else home_url.rstrip("/") + "/" + path


# The newest year round-up (/2026-in-gigs/) gets a menu link and a home page
# banner in December and January only; the footer links to it all year. (Set in main.)
YEAR_PROMO: tuple[int, str] | None = None     # (year, "/2026-in-gigs/")


def header_html(home_url: str, page_path: str = "") -> str:
    """Logo, then the menu bar: the main pages, with the page you're on
    highlighted, and the rest under "More"."""
    items = list(MENU)
    if YEAR_PROMO:
        at = next((i + 1 for i, (t, _) in enumerate(items) if t == "Archive"), len(items))
        items.insert(at, (f"{YEAR_PROMO[0]} in gigs", YEAR_PROMO[1].strip("/") + "/"))

    def on(path: str) -> bool:
        here = "/" + path
        if path == "":
            return page_path in ("/", "/gigs/") or page_path.startswith("/gigs/")
        if path == "p/music-venues-in-our-city.html":
            return page_path == here or page_path.startswith("/venues/")
        if path == "tonight/":
            return page_path in (here, "/this-weekend/")
        return page_path == here or (here.endswith("/") and page_path.startswith(here))

    def link(t, p, cls=""):
        cur = on(p) if page_path else False
        c = " ".join(x for x in (cls, "on" if cur else "") if x)
        return (f'<a href="{esc(site_link(home_url, p))}"{f" class={chr(34)}{c}{chr(34)}" if c else ""}'
                f'{" aria-current=page" if cur else ""}>{esc(t)}</a>')
    menu = "".join(f"<li>{link(t, p)}</li>" for t, p in items)
    more_on = bool(page_path) and any(on(p) for _, p in MENU_MORE)
    more = "".join(link(t, p) for t, p in MENU_MORE)
    return f"""<header class="site-header">
  <a class="logo" href="{esc(home_url)}">{LOGO_IMG}</a>
</header>
<nav class="menu-bar" aria-label="Main menu"><ul>{menu}<li class="menu-more">
<button type="button" class="menu-more-btn{' on' if more_on else ''}" aria-expanded="false" aria-controls="menuMore">More <span aria-hidden="true">&#9662;</span></button>
<div class="menu-more-list" id="menuMore" hidden>{more}</div></li></ul></nav>
<script>
(function () {{
  var b = document.querySelector('.menu-more-btn'), l = document.getElementById('menuMore');
  if (!b || !l) return;
  function set(o) {{ l.hidden = !o; b.setAttribute('aria-expanded', String(o)); }}
  b.addEventListener('click', function (e) {{ e.stopPropagation(); set(l.hidden); }});
  document.addEventListener('click', function (e) {{ if (!l.hidden && !l.contains(e.target)) set(false); }});
  document.addEventListener('keydown', function (e) {{ if (e.key === 'Escape') set(false); }});
}})();
</script>"""


def instagram_widget(post: dict | None) -> str:
    """"Latest on Instagram": the newest @gigsnorwich post, linking to it on Instagram."""
    if not post:
        return ""
    mark = {"carousel": '<i class="fas fa-clone" aria-hidden="true"></i>',
            "video": '<i class="fas fa-play" aria-hidden="true"></i>',
            "reel": '<i class="fas fa-play" aria-hidden="true"></i>'}.get(post["type"], "")
    when = ""
    try:
        d = date.fromisoformat(post["date"])
        when = f'<p class="ig-date">Posted {d.day} {MONTHS[d.month - 1]}</p>'
    except ValueError:
        pass
    alt = post["alt"] or (f"Latest Instagram post: {post['caption']}" if post["caption"] else "Latest Instagram post from Norwich Gigs")
    caption = f'<p class="ig-cap">{esc(post["caption"])}</p>' if post["caption"] else ""
    return f"""<div class="widget ig-widget">
    <span class="badge">Latest on Instagram</span>
    <a class="ig-post" href="{esc(post['url'])}" rel="noopener" data-ga="instagram_post">
      <img src="{esc(post['image'])}" alt="{esc(alt)}" width="{post['width']}" height="{post['height']}" loading="lazy" decoding="async">
      {f'<span class="ig-mark">{mark}</span>' if mark else ''}
    </a>
    {caption}{when}
    <a class="cta" href="https://instagram.com/gigsnorwich" rel="noopener" data-ga="instagram_follow"><i class="fab fa-instagram" aria-hidden="true"></i> Follow @gigsnorwich</a>
  </div>"""


def sidebar_html(home_url: str, top: str = "") -> str:
    photos = "".join(f'<img src="{esc(src)}" alt="{esc(name)}" loading="lazy">' for name, src in TEAM_PHOTOS)
    perks = "".join(f"<li>{STAR}{esc(t)}</li>" for t in
                    ("Instagram carousel slides", "Instagram stories", "Monthly sponsorship", "Every gig still listed free"))
    return f"""<aside class="sidebar">
  {top}
  <div class="widget about-widget">
    <span class="badge">About Us</span>
    <p>Norwich Gig List is a social enterprise highlighting the fantastic music talent across the fine city -
    every event and venue, all weighted the same.</p>
    <div class="thumbs">{photos}</div>
    <a class="cta" href="{esc(site_link(home_url, 'p/aboutus.html'))}">Meet the team</a>
  </div>
  <div class="widget promote-widget">
    <span class="badge tilt-right">Promote Your Gig</span>
    <p class="sub">Get featured in Norwich's best music guide!</p>
    <div class="perks"><h3>Why advertise with us?</h3><ul>{perks}</ul></div>
    <a class="cta block" href="{esc(site_link(home_url, ADVERTISE_PAGE))}">Advertise with us</a>
  </div>
</aside>"""


def bottom_nav_html(home_url: str, index_href: str, page_path: str = "") -> str:
    """Phone bottom bar: Gigs, Tonight, Venues, Archive and a More panel. The
    button for the current section is highlighted (gig pages count as Gigs)."""
    def lit(paths):
        return any(page_path == p or (p.endswith("/") and len(p) > 1 and page_path.startswith(p)) for p in paths)
    if page_path.startswith("/gigs/"):
        page_path = "/gigs/"
    items, any_lit = [], False
    for icon, label, path, paths in BOTTOM_NAV:
        on = lit(paths)
        any_lit = any_lit or on
        items.append(f'<a href="{esc(site_link(home_url, path))}"{" class=active aria-current=page" if on else ""}>'
                     f'<i class="fas {icon}"></i><span>{esc(label)}</span></a>')
    more_lit = not any_lit and bool(page_path)
    more_items = ([("fas fa-star", f"{YEAR_PROMO[0]} in gigs", YEAR_PROMO[1])] if YEAR_PROMO else []) + MORE_NAV
    more = "".join(f'<a href="{esc(href)}"{" rel=noopener target=_blank" if href.startswith("http") else ""}>'
                   f'<i class="{icon}"></i>{esc(label)}</a>' for icon, label, href in more_items)
    items.append(f'<button type="button" class="more-btn{" active" if more_lit else ""}" aria-expanded="false" '
                 f'aria-controls="moreNav"><i class="fas fa-ellipsis-h"></i><span>More</span></button>')
    return f"""<div class="more-panel" id="moreNav" hidden><nav aria-label="More pages">{more}</nav></div>
<nav class="bottom-nav" aria-label="Quick navigation">{"".join(items)}</nav>
<script>
(function () {{
  var btn = document.querySelector('.bottom-nav .more-btn'), panel = document.getElementById('moreNav');
  if (!btn || !panel) return;
  function set(open) {{ panel.hidden = !open; btn.setAttribute('aria-expanded', String(open)); btn.classList.toggle('open', open); }}
  btn.addEventListener('click', function (e) {{ e.stopPropagation(); set(panel.hidden); }});
  document.addEventListener('click', function (e) {{ if (!panel.hidden && !panel.contains(e.target)) set(false); }});
  document.addEventListener('keydown', function (e) {{ if (e.key === 'Escape') set(false); }});
}})();
</script>"""

CANCELLED_RE = re.compile(r"postponed|cancel+ed|rescheduled", re.I)

# Fonts and icons are served from this site (assets/fonts, see fonts.css), not
# Google Fonts / cdnjs: fewer connections and ~250 KB less to download.
HEAD_LINKS = """<link rel="icon" type="image/png" href="/favicon-96x96.png" sizes="96x96">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="shortcut icon" href="/favicon.ico">
<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">
<link rel="manifest" href="/site.webmanifest">
<meta name="theme-color" content="#ffffff">
<link rel="preconnect" href="https://blogger.googleusercontent.com">
<link rel="preconnect" href="https://wsrv.nl">"""
# Lines in the home page template that loaded fonts from elsewhere.
THIRD_PARTY_FONT_RE = re.compile(r"fonts\.googleapis\.com|fonts\.gstatic\.com|font-awesome")

GA = """<script>
window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}
gtag('js',new Date());gtag('config','%GA_ID%');
// The analytics script itself waits until the page has finished loading, so it
// doesn't compete with the posters and fonts. Anything recorded before then is queued.
window.addEventListener('load',function(){setTimeout(function(){
  var s=document.createElement('script');s.async=true;
  s.src='https://www.googletagmanager.com/gtag/js?id=%GA_ID%';document.head.appendChild(s);
},1000);});
</script>""".replace("%GA_ID%", GA_ID)


def esc(s) -> str:
    return html.escape(str(s), quote=True)


# ── Dates and times ───────────────────────────────────────────────────────────

def parse_date(iso: str) -> date:
    return date.fromisoformat(iso)


def long_date(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]} {ordinal(d.day)} {MONTHS[d.month - 1]} {d.year}"


def short_date(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()][:3]} {d.day} {MONTHS_ABBR[d.month - 1]}"


def nice_time(hhmm: str) -> str:
    """'19:30' -> '7.30pm', '20:00' -> '8pm', '00:00' -> 'midnight'."""
    h, m = int(hhmm[:2]), int(hhmm[3:])
    if (h, m) == (0, 0):
        return "midnight"
    if (h, m) == (12, 0):
        return "noon"
    suffix = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}{suffix}" if m == 0 else f"{h12}.{m:02d}{suffix}"


def local_dt(d: date, hhmm: str, after: str | None = None) -> datetime:
    """A London date-time. If `after` is given and this time is earlier
    (an end time past midnight), it's the next day."""
    day = d
    if after and hhmm < after:
        day = d + timedelta(days=1)
    h, m = int(hhmm[:2]), int(hhmm[3:])
    return datetime(day.year, day.month, day.day, h, m, tzinfo=LONDON)


# ── Bits of a gig ─────────────────────────────────────────────────────────────

LISTEN_ORDER = ("spotify", "bandcamp", "soundcloud", "applemusic", "youtube")


def listen_link(ev: dict) -> tuple | None:
    """(service, url, act) for the headliner's music on the best service we have
    a real page for (Spotify first), or None. Never a search: no link is better
    than a search that finds nothing or the wrong band."""
    acts = gig_acts(ev)
    if not acts:
        return None
    links = dict((k, u) for k, u in reversed((artist_info(acts[0]) or {}).get("links", [])))
    kind = next((k for k in LISTEN_ORDER if links.get(k)), None)
    return (kind, links[kind], acts[0]) if kind else None


def title_acts(name: str) -> list[str]:
    """Acts named in the title: "A + B + C" -> [A, B, C] (without "X presents")."""
    cleaned = re.sub(r"^.+?\s+presents\s+", "", name, flags=re.I)
    acts = [a.strip(" -–") for a in re.split(r"\s\+\s|\s+with\s+", cleaned, flags=re.I)]
    return [a for a in acts if a][:8] or [name]


def poster_src(ev: dict, cfg: dict) -> tuple[str, bool]:
    if ev.get("image"):
        return ev["image"], False
    logo = cfg["VENUE_LOGOS"].get(ev.get("venue", ""), "")
    return logo, bool(logo)


def venue_name(ev: dict, cfg: dict) -> str:
    v = ev.get("venue", "")
    return cfg["VENUE_NAMES"].get(v, v)


def support_acts(ev: dict) -> list[str]:
    acts = ev.get("support") or []
    if isinstance(acts, str):
        acts = [a.strip() for a in acts.split(",") if a.strip()]
    name_l = ev.get("event_name", "").lower()
    # Don't repeat acts already in the gig's title ("A + B + C").
    return [a for a in acts if a.lower() not in name_l]


def gig_acts(ev: dict) -> list[str]:
    """Every act on the bill: the title's acts, then support acts."""
    name, _, _ = clean_name(ev.get("event_name", ""))
    return artist_links.split_acts(title_acts(name) + support_acts(ev))


def artist_info(act: str) -> dict | None:
    """What MusicBrainz knows about an act (links etc.), with Wikidata's layer on
    top (description, genres, Wikipedia, links MusicBrainz lacks), or None if
    the act isn't matched."""
    key = artist_links.lookup_name(act, ARTIST_FIXES)
    entry = ARTISTS.get(key) if key else None
    if not entry or not entry.get("mbid"):
        return None
    qid = next((wikidata_info.qid_from(u) for k, u in entry.get("links", []) if k == "wikidata"), None)
    wd = WIKIDATA.get(qid) if qid else None
    if not wd or wd.get("gone"):
        return entry
    links = [list(x) for x in entry.get("links", [])]
    have = {k for k, _ in links}
    links += [[k, u] for k, u in wd.get("links", []) if k not in have]
    if wd.get("wikipedia") and "wikipedia" not in have:
        links.append(["wikipedia", wd["wikipedia"]])
    order = {k: i for i, (k, _, _) in enumerate(artist_links.LINK_KINDS + WIKI_KIND)}
    links.sort(key=lambda x: order.get(x[0], 99))
    return {**entry, "links": links, "desc": wd.get("desc", ""),
            "genres": wikidata_info.genres_of(wd, WIKIDATA)}


# Wikipedia is shown as a button too (it's otherwise kept just for Google).
WIKI_KIND = [("wikipedia", "Wikipedia", "")]   # no free icon for it: a serif "W" instead


def artist_links_html(acts: list[str], skip_spotify_for: str = "") -> str:
    """Each matched act's website, Bandcamp, Spotify, socials... as small buttons."""
    rows = []
    for act in acts[:6]:
        info = artist_info(act)
        if not info:
            continue
        chips = []
        for kind, url in info.get("links", []):
            if (kind in artist_links.DATA_ONLY and kind != "wikipedia") or (kind == "spotify" and act == skip_spotify_for):
                continue
            label, icon = next((l, i) for k, l, i in artist_links.LINK_KINDS + WIKI_KIND if k == kind)
            mark = (f'<i class="{icon}" aria-hidden="true"></i>' if icon
                    else '<span class="al-w" aria-hidden="true">W</span>')
            chips.append(f'<a class="al-chip al-{kind}" href="{esc(url)}" rel="noopener" '
                         f'data-ga="artist_link">{mark}{label}</a>')
        about = " · ".join(x for x in (info.get("desc", "")[:1].upper() + info.get("desc", "")[1:],
                                       ", ".join(info.get("genres", []))) if x)
        if chips or about:
            rows.append(f'<div class="al-act"><p class="al-name">{esc(act)}</p>'
                        + (f'<p class="al-about">{esc(about)}</p>' if about else "")
                        + (f'<div class="al-row">{"".join(chips)}</div>' if chips else "") + '</div>')
    if not rows:
        return ""
    return (f'<div class="artist-links"><h2 class="sr-only">Find the artists online</h2>{"".join(rows)}'
            '<p class="al-credit">Artist info from <a href="https://musicbrainz.org/" rel="noopener">'
            'MusicBrainz</a> and <a href="https://www.wikidata.org/" rel="noopener">Wikidata</a>. Wrong band? <a href="mailto:norwichgigs@gmail.com?subject=Wrong%20artist%20links">'
            'Tell us</a></p></div>')


def performer_ld(act: str) -> dict:
    info = artist_info(act)
    if not info:
        return {"@type": "PerformingGroup", "name": act}
    item = {"@type": {"Group": "MusicGroup", "Person": "Person"}.get(info.get("type"), "PerformingGroup"),
            "name": act,
            "sameAs": [f"https://musicbrainz.org/artist/{info['mbid']}"] + [u for _, u in info.get("links", [])]}
    site = next((u for k, u in info.get("links", []) if k == "website"), "")
    if site:
        item["url"] = site
    if info.get("desc"):
        item["description"] = info["desc"]
    if info.get("genres") and item["@type"] == "MusicGroup":
        item["genre"] = info["genres"]
    return item


# ── Calendar file ─────────────────────────────────────────────────────────────

def _ics_text(s: str) -> str:
    return (str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    parts = []
    while len(line) > 72:
        parts.append(line[:72])
        line = " " + line[72:]
    parts.append(line)
    return "\r\n".join(parts)


def build_ics(ev: dict, cfg: dict, page_url: str, tickets: str) -> str:
    name, _, _ = clean_name(ev.get("event_name", ""))
    d = parse_date(ev["date"])
    venue = venue_name(ev, cfg)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    start_t = ev.get("time") or ev.get("doors")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Norwich Gigs//Gig Pages//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "BEGIN:VEVENT",
             f"UID:{ev['date'].replace('-', '')}-{page_url.rstrip('/').rsplit('/', 1)[-1]}@norwichgigs.com",
             f"DTSTAMP:{stamp}"]
    if start_t:
        start = local_dt(d, start_t)
        end = (local_dt(d, ev["end"], after=start_t) if ev.get("end")
               else start + timedelta(hours=3))
        utc = lambda x: x.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
        lines += [f"DTSTART:{utc(start)}", f"DTEND:{utc(end)}"]
    else:
        lines += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
    desc = [f"{name} at {venue}"]
    if ev.get("doors"):
        desc.append(f"Doors {nice_time(ev['doors'])}")
    if ev.get("price"):
        desc.append(f"Price: {ev['price']}")
    desc.append(f"Gig info: {page_url}")
    if tickets and tickets != "#":
        desc.append(f"Tickets: {tickets}")
    desc.append("Please check times with the venue.")
    location = venue if re.search("norwich", venue, re.I) else f"{venue}, Norwich"
    lines += [f"SUMMARY:{_ics_text(name)}", f"LOCATION:{_ics_text(location)}",
              f"DESCRIPTION:{_ics_text(chr(10).join(desc))}", f"URL:{page_url}",
              "STATUS:CONFIRMED", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


# ── Structured data ───────────────────────────────────────────────────────────

def music_event_ld(ev: dict, cfg: dict, page_url: str, tickets: str) -> dict:
    name, _, _ = clean_name(ev.get("event_name", ""))
    d = parse_date(ev["date"])
    item = {
        "@context": "https://schema.org",
        "@type": "MusicEvent",
        "name": name,
        "url": page_url,
        "startDate": (local_dt(d, ev["time"]).isoformat() if ev.get("time") else ev["date"]),
        "eventStatus": ("https://schema.org/EventPostponed" if CANCELLED_RE.search(name)
                        else "https://schema.org/EventScheduled"),
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "location": {
            "@type": "Place",
            "name": venue_name(ev, cfg),
            "address": {"@type": "PostalAddress", "addressLocality": "Norwich",
                        "addressRegion": "Norfolk", "addressCountry": "GB"},
        },
        "performer": [performer_ld(n) for n in gig_acts(ev) or [name]],
    }
    # The venue as organiser (we don't know the promoter), with its website.
    venue_site = cfg.get("VENUE_LINKS", {}).get(ev.get("venue", ""), "")
    item["organizer"] = {"@type": "Organization", "name": venue_name(ev, cfg)}
    if venue_site.startswith("http"):
        item["organizer"]["url"] = venue_site
    if ev.get("doors"):
        item["doorTime"] = local_dt(d, ev["doors"]).isoformat()
    if ev.get("end") and ev.get("time"):
        item["endDate"] = local_dt(d, ev["end"], after=ev["time"]).isoformat()
    else:
        item["endDate"] = ev["date"]          # finish time unknown: same day
    # Poster, else the venue's logo, else the site logo.
    site_root = page_url.split("/gigs/")[0]
    item["image"] = (ev.get("image") or cfg.get("VENUE_LOGOS", {}).get(ev.get("venue", ""))
                     or f"{site_root}{LOGO}")
    if ev.get("description"):
        item["description"] = ev["description"]
    else:
        acts = support_acts(ev)
        item["description"] = (f"{name} live at {venue_name(ev, cfg)}, Norwich"
                               + (f", with {', '.join(acts)}" if acts else "") + ".")
    if ev.get("age"):
        item["typicalAgeRange"] = ev["age"].replace("+", "-") if ev["age"] != "All ages" else "0-"
    o = offer(ev, tickets if tickets != "#" else page_url)
    if not o and tickets and tickets != "#":
        o = {"@type": "Offer", "url": tickets}   # price not known yet: just where to buy
    if o:
        item["offers"] = o
    return item


# ── HTML ──────────────────────────────────────────────────────────────────────

def page_shell(*, title: str, description: str, canonical: str, body: str,
               og_image: str = "", extra_head: str = "", noindex: bool = False,
               home_url: str = "/", index_href: str = "/gigs/", crumbs: bool = True,
               analytics: bool = True, bottom_nav: bool = True, css: str = "/assets/style.css",
               trail: list | None = None, sidebar_top: str = "") -> str:
    """Every page of the site: logo header, menu bar, main column + sidebar,
    footer and (on phones) the bottom bar. The home page turns off the parts its
    own template already has (analytics tag, bottom bar)."""
    og_img = (f'<meta property="og:image" content="{esc(og_image)}">\n'
              f'<meta name="twitter:card" content="summary_large_image">') if og_image else \
        '<meta name="twitter:card" content="summary">'
    robots = '<meta name="robots" content="noindex">\n' if noindex else ""
    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
{robots}<link rel="canonical" href="{esc(canonical)}">
<meta property="og:site_name" content="Norwich Gigs">
<meta property="og:type" content="website">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
{og_img}
{HEAD_LINKS}
{f"<style>{PAGE_CSS}</style>" if PAGE_CSS else f'<link rel="stylesheet" href="{esc(css)}">'}
{extra_head}
{GA if analytics else ""}
</head>
<body>
{header_html(home_url, "/" + canonical.split("/", 3)[3] if canonical.count("/") >= 3 else "/")}
<div class="layout">
<main class="main-col">
{breadcrumbs(trail, canonical) if trail else (crumbs_html(home_url, index_href) if crumbs else "")}
{body}
</main>
{sidebar_html(home_url, sidebar_top)}
</div>
<footer class="site-footer">
  <p>Gig details come from venues and promoters and can change. Please check with the venue before you go.</p>
  <p><a href="/tonight/">Gigs in Norwich tonight</a> · <a href="/this-weekend/">This weekend</a> ·
  <a href="/gigs/">All upcoming gigs</a> · <a href="/p/music-venues-in-our-city.html">Music venues</a> ·
  <a href="/archive/">Gig archive</a>{YEAR_FOOTER} · <a href="/p/advertise.html">Advertise</a></p>
  <p>Copyright &copy; {date.today().year} <a href="{esc(home_url)}">Norwich Gigs</a> ·
  <a href="https://instagram.com/gigsnorwich" rel="noopener">Instagram</a> ·
  <a href="mailto:norwichgigs@gmail.com">norwichgigs@gmail.com</a></p>
</footer>
{bottom_nav_html(home_url, index_href, "/" + canonical.split("/", 3)[3] if canonical.count("/") >= 3 else "/") if bottom_nav else ""}
</body>
</html>
"""


def breadcrumbs(trail: list, page_url: str) -> str:
    """The trail at the top of a page ("Home > Venues > Norwich Arts Centre"),
    plus the same as BreadcrumbList data so Google can show it in search results.
    trail: [(label, href), ...]; the last item is this page (href None)."""
    site = page_url.split("/", 3)
    site = "/".join(site[:3]) if len(site) >= 3 else ""
    parts, items = [], []
    for i, (label, href) in enumerate(trail):
        last = i == len(trail) - 1
        parts.append(f'<span aria-current="page">{esc(label)}</span>' if last or not href
                     else f'<a href="{esc(href)}">{esc(label)}</a>')
        url = page_url if last or not href else (href if href.startswith("http") else f"{site}{href}")
        items.append({"@type": "ListItem", "position": i + 1, "name": label, "item": url})
    ld = json.dumps({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items},
                    ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    sep = ' <i class="fas fa-chevron-right" aria-hidden="true"></i> '
    return (f'<nav class="crumbs" aria-label="Breadcrumb">{sep.join(parts)}</nav>\n'
            f'<script type="application/ld+json">{ld}</script>')


# Short names for the pages kept in site_pages/ (their page titles are long, for Google).
SITE_PAGE_CRUMBS = {
    "/p/music-venues-in-our-city.html": "Venues", "/p/aboutus.html": "About us",
    "/p/advertise.html": "Advertise", "/p/list-your-gig.html": "List your gig",
    "/p/privacy-policy.html": "Privacy policy",
}


def crumbs_html(home_url: str, index_href: str) -> str:
    return (f'<p class="crumbs"><a href="{esc(home_url)}">Home</a> <i class="fas fa-chevron-right"></i> '
            f'<a href="{esc(index_href)}">All gigs</a></p>')


def mini_card(ev: dict, cfg: dict, href: str) -> str:
    name, _, _ = clean_name(ev.get("event_name", ""))
    src, is_logo = poster_src(ev, cfg)
    logo = cfg["VENUE_LOGOS"].get(ev.get("venue", ""), "")
    shown = src if is_logo else poster_url(src, 160)
    img = (f'<img src="{esc(shown)}" alt="{esc(name if not is_logo else ev.get("venue", "") + " logo")}" loading="lazy" width="60" height="60"{" class=is-logo" if is_logo else ""} '
           f'data-orig="{esc("" if is_logo else src)}" data-logo="{esc(logo if not is_logo else "")}">'
           if src else '<i class="fas fa-music"></i>')
    return (f'<a class="mini-card" href="{esc(href)}"><span class="mini-poster">{img}</span>'
            f'<span class="mini-text"><span class="mini-date">{esc(short_date(parse_date(ev["date"])))}'
            f' · {esc(ev.get("venue", ""))}</span><span class="mini-name">{esc(name)}</span></span></a>')


def gig_page(ev: dict, cfg: dict, *, slug: str, site_url: str, home_url: str, today: date,
             same_venue: list, same_night: list, slug_of) -> tuple[str, str]:
    name, sc_url, no_spotify = clean_name(ev.get("event_name", ""))
    d = parse_date(ev["date"])
    venue = venue_name(ev, cfg)
    page_url = f"{site_url}/gigs/{slug}/"
    tickets = ticket_url(ev, cfg)
    is_past = d < today
    support = support_acts(ev)

    # Facts strip: only what we actually know.
    facts = []
    if ev.get("doors"):
        facts.append(("Doors", nice_time(ev["doors"])))
    if ev.get("time"):
        facts.append(("On stage" if ev.get("doors") else "Starts", nice_time(ev["time"])))
    if ev.get("end"):
        facts.append(("Ends", nice_time(ev["end"])))
    if ev.get("age"):
        facts.append(("Age", ev["age"]))
    facts.append(("Price", ev.get("price") or "See venue"))
    facts_html = "".join(f'<div class="fact"><span>{esc(k)}</span><strong>{esc(v)}</strong></div>'
                         for k, v in facts)

    src, is_logo = poster_src(ev, cfg)
    logo = cfg["VENUE_LOGOS"].get(ev.get("venue", ""), "")
    poster = (f'<img src="{esc(src if is_logo else poster_url(src, 900))}" alt="Poster for {esc(name)}"'
              f'{" class=is-logo" if is_logo else ""} width="450" height="450" '
              f'data-orig="{esc("" if is_logo else src)}" data-logo="{esc(logo if not is_logo else "")}" fetchpriority="high">'
              if src else '<i class="fas fa-music"></i>')

    buttons = []
    if tickets and tickets != "#" and not is_past:
        buttons.append(f'<a class="btn btn-tickets" href="{esc(tracked(tickets))}" rel="noopener" '
                       f'data-ga="ticket_click"><i class="fas fa-ticket-alt"></i> Get tickets</a>')
    if not is_past:
        buttons.append('<a class="btn btn-calendar" href="gig.ics" download rel="nofollow" '
                       'data-ga="calendar_click"><i class="fas fa-calendar-plus"></i> Add to calendar</a>')
    acts = gig_acts(ev)
    headliner = acts[0] if acts else ""
    listen = None if no_spotify else listen_link(ev)
    if sc_url:
        buttons.append(f'<a class="btn btn-listen sc" href="{esc(sc_url)}" rel="noopener" data-ga="listen_click">'
                       f'<i class="fab fa-soundcloud"></i> SoundCloud</a>')
    elif listen:
        kind, url, _ = listen
        label, icon = LISTEN_ICONS[kind]
        buttons.append(f'<a class="btn btn-listen {kind}" href="{esc(url)}" rel="noopener" data-ga="listen_click">'
                       f'<i class="{icon}"></i> {"Listen" if kind == "spotify" else label}</a>')

    about = ""
    if ev.get("description"):
        src_link = own_link(ev) or tickets
        more = (f' <a class="read-more" href="{esc(src_link)}" rel="noopener">Read more on the '
                f'{esc(venue)} website</a>') if src_link and src_link != "#" else ""
        about = (f'<h2 class="v-h2">About this gig</h2><div class="v-about">'
                 f'<p>{esc(ev["description"])}</p><p class="source">From the venue\'s listing.{more}</p></div>')

    support_html = (f'<p class="support">with {esc(", ".join(support[:-1]) + " and " + support[-1] if len(support) > 1 else support[0])}</p>'
                    if support else "")
    past_banner = ('<p class="past-banner">This gig has already happened. '
                   '<a href="/gigs/">See what\'s coming up</a></p>') if is_past else ""

    venue_url = VENUE_PAGE_URLS.get(ev.get("venue", ""), "")
    venue_link = f'<a href="{esc(venue_url)}">{esc(venue)}</a>' if venue_url else esc(venue)

    lower_parts = [
        about,
        card_list(f"More at {venue}", same_venue, cfg, slug_of),
        (f'<p class="v-more"><a class="qf-btn" href="{esc(venue_url)}"><i class="fas fa-map-marker-alt"></i> '
         f'All gigs and info for {esc(venue)}</a></p>') if venue_url else "",
        card_list(f"Also on {WEEKDAYS[d.weekday()]} {ordinal(d.day)} {MONTHS[d.month - 1]}", same_night, cfg, slug_of),
    ]
    lower = (f'<div class="home-card v-lists">{"".join(lower_parts)}</div>'
             if any(lower_parts) else "")

    body = f"""<div class="gig">
{past_banner}
<div class="gig-top">
  <div class="poster{' no-image' if not src else ''}">{poster}</div>
  <div class="gig-info">
    <p class="gig-date"><time datetime="{esc(ev['date'])}">{esc(long_date(d))}</time></p>
    <h1>{esc(name)}</h1>
    {support_html}
    <p class="gig-venue"><i class="fas fa-map-marker-alt"></i> {venue_link}, Norwich</p>
    <div class="facts">{facts_html}</div>
    <div class="buttons">{''.join(buttons)}</div>
    {artist_links_html(acts, skip_spotify_for=headliner if listen and listen[0] == "spotify" and not sc_url else "")}
  </div>
</div>
{lower}
</div>
{CARDS_SCRIPT}
<script>
// Poster didn't load (venue moved or blocked it): try the venue logo, then a music note.
document.querySelectorAll('img[data-logo]').forEach(function (img) {{
  function fallback() {{
    if (img.dataset.orig && !img.dataset.triedOrig) {{
      img.dataset.triedOrig = '1'; img.src = img.dataset.orig; return;
    }}
    if (img.dataset.logo && !img.dataset.tried) {{
      img.dataset.tried = '1'; img.classList.add('is-logo'); img.src = img.dataset.logo;
    }} else {{
      var box = img.parentNode; box.innerHTML = '<i class="fas fa-music"></i>';
    }}
  }}
  img.addEventListener('error', fallback);
  if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) fallback();
}});
document.querySelectorAll('[data-ga]').forEach(function (a) {{
  a.addEventListener('click', function () {{
    if (typeof gtag === 'function') gtag('event', a.dataset.ga, {{
      event_label: {json.dumps(name)}, venue: {json.dumps(ev.get('venue', ''))},
      gig_date: {json.dumps(ev['date'])}, transport_type: 'beacon' }});
  }});
}});
</script>"""

    when = f"{short_date(d)} {d.year}"
    title = f"{name} at {venue}, Norwich, {when} | Tickets & Times"
    # Facts first (what people search: "<band> norwich", "... tickets"), then the venue's blurb.
    bits = [f"{name} live at {venue}, Norwich on {long_date(d)}."]
    if ev.get("doors") or ev.get("time"):
        bits.append(f"Doors {nice_time(ev['doors'])}." if ev.get("doors")
                    else f"Starts {nice_time(ev['time'])}.")
    bits.append(f"Tickets {ev['price']}." if ev.get("price") else "Times and tickets.")
    if ev.get("description"):
        bits.append(ev["description"])
    description = " ".join(bits)
    if len(description) > 158:
        description = description[:155].rsplit(" ", 1)[0].rstrip(",.;:–-") + "…"
    ld = json.dumps(music_event_ld(ev, cfg, page_url, tickets), ensure_ascii=False,
                    separators=(",", ":")).replace("</", "<\\/")
    page = page_shell(title=title, description=description[:300], canonical=page_url,
                      body=body, og_image=(src if is_logo else poster_url(src, 1200)) if src else "",
                      extra_head=f'{CARDS_LINK}\n<script type="application/ld+json">{ld}</script>',
                      noindex=is_past, home_url=home_url,
                      trail=([("Home", home_url), ("Venues", VENUES_PAGE),
                              (venue, VENUE_PAGE_URLS[ev.get("venue", "")]), (name, None)]
                             if VENUE_PAGE_URLS.get(ev.get("venue", "")) else
                             [("Home", home_url), ("All gigs", "/gigs/"), (name, None)]))
    return page, build_ics(ev, cfg, page_url, tickets)


def index_page(upcoming: list, cfg: dict, *, site_url: str, home_url: str, slug_of, today: date) -> str:
    """/gigs/: every upcoming gig, as the home page's cards and month banners."""
    rows, current = [], None
    for e in upcoming:
        y, m = int(e["date"][:4]), int(e["date"][5:7])
        if (y, m) != current:
            current = (y, m)
            rows.append(divider_html(y, m, today, cfg))
        rows.append(linked_row(e, cfg, f"/gigs/{slug_of(e)}/"))
    venues = len({e.get("venue", "") for e in upcoming})
    header = collage_header("Upcoming gigs in Norwich", ("UPCOMING", "GIGS"), ("EVERY GIG.", "EVERY VENUE.", "ONE LIST."),
                            f"{len(upcoming)} gigs at {venues} venues across the city, in date order.")
    body = f"""{header}<div class="home-card v-lists gigs-index">
<div class="quick-filters when-nav">
  <a class="qf-btn" href="/tonight/">Tonight</a>
  <a class="qf-btn" href="/this-weekend/">This weekend</a>
  <a class="qf-btn" href="{esc(home_url)}"><i class="fas fa-search"></i> Search &amp; calendar</a>
</div>
<div class="events-table-container view-detailed"><table class="events-table"><tbody>{''.join(rows)}</tbody></table></div>
</div>
<style>
.when-nav {{ justify-content: center; margin-bottom: 14px; }}
.when-nav a {{ text-decoration: none; }}
</style>
{CARDS_SCRIPT}"""
    return page_shell(title="Upcoming Gigs in Norwich: Every Live Music Gig | Norwich Gigs",
                      description=f"All {len(upcoming)} upcoming live music gigs in Norwich in date order, at the "
                                  "Waterfront, UEA LCR, Arts Centre, Epic, Voodoos and more, with times and tickets.",
                      canonical=f"{site_url}/gigs/", body=body, home_url=home_url, extra_head=CARDS_LINK,
                      trail=[("Home", home_url), ("Upcoming gigs", None)])


ARCHIVE_JSON = ROOT / "scraped_data" / "gig_archive.json"
# Same venue under two names in different sources: show one.
ARCHIVE_VENUE_NAMES = {"The Reindeer": "Reindeer", "The LCR": "LCR", "Epic Studios": "Epic"}


def _event_filter():
    """The scraper's own keyword filter (quiz, bingo, cinema, karaoke, comedy,
    phone numbers...), so the archive leaves out exactly what the home page
    does - including old gigs from before a keyword was added, and gigs from
    the hand-made sheet. Returns None if the scraper can't be imported."""
    try:
        sys.path.insert(0, str(ROOT))
        from scrape_headless import should_filter_event
        return should_filter_event
    except Exception as exc:  # never let this stop the site build
        print(f"Archive: couldn't load the scraper's keyword filter ({exc}) - not filtering", file=sys.stderr)
        return None


def archive_data(today: date, gig_pages: dict, cfg: dict) -> tuple[list, dict]:
    """Past gigs from scraped_data/gig_archive.json for the archive page, newest
    first, as compact rows [date, venue, name, support, price, gig page, poster].
    Left out: gigs that vanished from listings before their date (probably
    cancelled) and anything the scraper's keyword filter would drop."""
    if not ARCHIVE_JSON.exists():
        return [], {}
    gigs = json.loads(ARCHIVE_JSON.read_text(encoding="utf-8")).get("gigs", [])
    keep_out = _event_filter()

    def text(v):   # support can be a list of acts
        return ", ".join(map(str, v)) if isinstance(v, list) else str(v or "").strip()

    rows, filtered = [], 0
    for g in gigs:
        if g.get("date", "") >= today.isoformat() or g.get("removed_early"):
            continue
        if keep_out and any(keep_out(n) for n in [g.get("event_name", ""), *g.get("also_listed_as", [])]):
            filtered += 1
            continue
        name = clean_name(g.get("event_name", ""))[0].strip()
        if not name:
            continue
        venue = ARCHIVE_VENUE_NAMES.get(g.get("venue", ""), g.get("venue", ""))
        img = g.get("image") or ""
        rows.append([g["date"], venue, name, text(g.get("support")), no_long_dash(text(g.get("price"))),
                     gig_pages.get(gig_key(g), ""), poster_url(img, 288) if img.startswith("http") else ""])
    rows.sort(key=lambda r: (r[0], r[1].lower(), r[2].lower()), reverse=True)
    venues: dict[str, int] = {}
    for r in rows:
        venues[r[1]] = venues.get(r[1], 0) + 1
    stats = {"total": len(rows), "venues": venues, "filtered": filtered,
             "first": rows[-1][0] if rows else "", "last": rows[0][0] if rows else ""}
    return rows, stats


def archive_page(stats: dict, cfg: dict, home_css: str, *, site_url: str, home_url: str, data_url: str) -> str:
    """The archive, built from the home page's own pieces: its search box,
    filter pills, counters and poster cards (same CSS, same markup), so it
    looks like the home page's gig list."""
    first = parse_date(stats["first"])
    since = f"{MONTHS[first.month - 1]} {first.year}"
    top = sorted(stats["venues"].items(), key=lambda kv: -kv[1])
    years = [str(y) for y in range(int(stats["last"][:4]), first.year - 1, -1)]
    venue_opts = "".join(f'<option value="{esc(v)}">{esc(v)} ({n})</option>'
                         for v, n in sorted(stats["venues"].items(), key=lambda kv: kv[0].lower()))
    year_btns = "".join(f'<button type="button" class="qf-btn" data-year="{y}" aria-pressed="false">{y}</button>'
                        for y in years)
    months = {int(k): blogger_img(v, 700) for k, v in cfg.get("MONTH_DIVIDER_IMAGES", {}).items() if v}
    logos = {v: poster_url(u, 288, "inside") for v, u in cfg.get("VENUE_LOGOS", {}).items() if u}
    body = f"""{home_css}
<style>
/* Archive extras, in the home page's style */
.archive-intro h1 {{ font-family: 'Lexend Exa', sans-serif; font-size: clamp(22px, 3vw, 30px); letter-spacing: -0.05em; margin: 4px 0 6px; text-align: center; }}
.archive-intro p {{ text-align: center; margin: 0 0 4px; color: #444; }}
.arch-venue {{ appearance: auto; font-family: inherit; width: 100%; max-width: 340px; cursor: pointer; }}
.arch-row2 {{ margin-top: 6px !important; }}
@media (max-width: 480px) {{ .arch-venue {{ max-width: none; }} }}
.arch-sub {{ display: block; font-size: 13px; font-weight: 500; opacity: .75; margin-top: 2px; }}
.arch-more {{ display: block; margin: 18px auto 4px; padding: 10px 26px; font-size: 15px; }}
.arch-empty {{ text-align: center; padding: 30px 10px; font-weight: 600; }}
</style>
<div class="search-container">
  <label for="archQ" class="sr-only">Search the archive</label>
  <div class="search-wrapper">
    <i class="fas fa-search search-icon"></i>
    <input type="text" id="archQ" class="search-box" placeholder="Search by artist, venue or month..." autocomplete="off">
  </div>
  <div class="quick-filters" role="group" aria-label="Filter the archive">
    <button type="button" class="qf-btn" data-year="" aria-pressed="true">All years</button>{year_btns}
    <button type="button" class="qf-btn" id="archSort" aria-pressed="false"><i class="fas fa-clock"></i> <span>Oldest first</span></button>
  </div>
  <div class="quick-filters arch-row2">
    <select class="qf-btn arch-venue" id="archVenue" aria-label="Venue"><option value="">All venues</option>{venue_opts}</select>
  </div>
  <div class="counters">
    <div class="counter"><i class="fas fa-calendar-alt"></i> Gigs: {stats['total']:,}</div>
    <div class="counter"><i class="fas fa-map-marker-alt"></i> Venues: {len(stats['venues'])}</div>
    <div class="counter"><i class="fas fa-eye"></i> Showing: <span id="archShowing">…</span></div>
  </div>
</div>
<div class="events-table-container view-detailed">
  <table class="events-table">
    <thead><tr><th>Date</th><th>Venue</th><th>Artist/Event</th><th>Price</th><th></th></tr></thead>
    <tbody id="archBody"></tbody>
  </table>
</div>
<p class="arch-empty" id="archEmpty" hidden>No gigs found - try fewer words, another year or all venues.</p>
<button type="button" class="qf-btn arch-more" id="archMore" hidden>Show more</button>
<noscript><p>The archive search needs JavaScript. The <a href="{esc(data_url)}">full list</a> is also available as data.</p></noscript>
<script>
(function () {{
  var MONTHS = {json.dumps(MONTHS)}, BANNERS = {json.dumps(months)}, LOGOS = {json.dumps(logos)};
  var PAGE = 60, rows = [], hits = [], shown = 0, lastMonth = '', yearSel = '', oldest = false;
  var q = document.getElementById('archQ'), venue = document.getElementById('archVenue'),
      body = document.getElementById('archBody'), showing = document.getElementById('archShowing'),
      more = document.getElementById('archMore'), empty = document.getElementById('archEmpty'),
      sortBtn = document.getElementById('archSort');
  function fold(s) {{ return (s || '').toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, ''); }}
  function el(tag, cls, text) {{ var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = text; return e; }}
  function ord(n) {{ var s = ['th','st','nd','rd'], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); }}
  function dateLabel(iso) {{ var p = iso.split('-'); return ord(+p[2]) + ' ' + MONTHS[+p[1] - 1].slice(0, 3) + ' ' + p[0]; }}
  function run(keepUrl) {{
    var words = fold(q.value).split(/\\s+/).filter(Boolean), v = venue.value;
    hits = rows.filter(function (r) {{
      if (v && r[1] !== v) return false;
      if (yearSel && r[0].slice(0, 4) !== yearSel) return false;
      return words.every(function (w) {{ return r._t.indexOf(w) !== -1; }});
    }});
    if (oldest) hits.reverse();
    body.textContent = ''; shown = 0; lastMonth = ''; render();
    showing.textContent = hits.length.toLocaleString('en-GB');
    empty.hidden = hits.length > 0;
    if (!keepUrl) {{
      var p = new URLSearchParams();
      if (q.value.trim()) p.set('q', q.value.trim()); if (v) p.set('venue', v); if (yearSel) p.set('year', yearSel);
      if (oldest) p.set('sort', 'old');
      var s = p.toString(); history.replaceState(null, '', location.pathname + (s ? '?' + s : ''));
    }}
  }}
  function banner(m) {{
    var tr = el('tr', 'month-divider'), td = el('td'); td.colSpan = 6;
    var y = m.slice(0, 4), mo = +m.slice(5), src = BANNERS[mo];
    td.style.cssText = 'padding:0;background:transparent;border-radius:15px;overflow:hidden;position:relative;';
    if (src) {{
      var img = el('img'); img.src = src; img.alt = MONTHS[mo - 1] + ' ' + y; img.loading = 'lazy';
      img.width = 1400; img.height = 300; img.style.cssText = 'display:block;width:100%;height:auto;border-radius:15px;';
      td.appendChild(img);
      var tag = el('span', null, y);
      tag.style.cssText = "position:absolute;right:12px;bottom:10px;background:#fef403;color:#000;font:700 14px 'Archivo Black',sans-serif;padding:3px 12px;border:2px solid #000;border-radius:30px;";
      td.appendChild(tag);
    }} else {{
      var h = el('div', null, MONTHS[mo - 1] + ' ' + y);
      h.style.cssText = "background:#000;color:#fff;text-align:center;padding:12px;border-radius:15px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;";
      td.appendChild(h);
    }}
    tr.appendChild(td); return tr;
  }}
  function card(r) {{
    var tr = el('tr'), pc = el('td', 'poster-cell'), src = r[6] || LOGOS[r[1]] || '';
    if (src) {{
      var img = el('img', 'event-poster' + (r[6] ? '' : ' is-logo'));
      img.src = src; img.alt = r[6] ? r[2] + ' poster' : r[1] + ' logo'; img.loading = 'lazy'; img.width = 96; img.height = 96;
      img.onerror = function () {{
        if (r[6] && LOGOS[r[1]] && img.src !== LOGOS[r[1]]) {{ img.className = 'event-poster is-logo'; img.src = LOGOS[r[1]]; }}
        else {{ pc.textContent = ''; pc.appendChild(el('i', 'fas fa-music')); }}
      }};
      pc.appendChild(img);
    }} else pc.appendChild(el('i', 'fas fa-music'));
    tr.appendChild(pc);
    tr.appendChild(el('td', 'date-cell', dateLabel(r[0])));
    tr.appendChild(el('td', 'venue-cell', r[1]));
    var ev = el('td', 'event-cell', r[2]);
    if (r[3]) ev.appendChild(el('span', 'arch-sub', 'with ' + r[3]));
    tr.appendChild(ev);
    if (r[4]) tr.appendChild(el('td', 'price-cell', r[4]));
    if (r[5]) {{ tr.className = 'is-clickable'; tr.addEventListener('click', function () {{ location.href = r[5]; }}); }}
    return tr;
  }}
  function render() {{
    var end = Math.min(shown + PAGE, hits.length), frag = document.createDocumentFragment();
    for (var i = shown; i < end; i++) {{
      var m = hits[i][0].slice(0, 7);
      if (m !== lastMonth) {{ lastMonth = m; frag.appendChild(banner(m)); }}
      frag.appendChild(card(hits[i]));
    }}
    body.appendChild(frag); shown = end; more.hidden = shown >= hits.length;
    if (!more.hidden) more.textContent = 'Show more (' + (hits.length - shown).toLocaleString('en-GB') + ' left)';
  }}
  var timer;
  q.addEventListener('input', function () {{ clearTimeout(timer); timer = setTimeout(function () {{ run(); }}, 150); }});
  venue.addEventListener('change', function () {{ run(); }});
  more.addEventListener('click', render);
  function setYear(y) {{ yearSel = y; document.querySelectorAll('[data-year]').forEach(function (b) {{
    b.setAttribute('aria-pressed', String(b.getAttribute('data-year') === y)); }}); }}
  document.querySelectorAll('[data-year]').forEach(function (b) {{
    b.addEventListener('click', function () {{ setYear(b.getAttribute('data-year')); run(); }}); }});
  function setSort(o) {{ oldest = o; sortBtn.setAttribute('aria-pressed', String(o));
    sortBtn.querySelector('span').textContent = o ? 'Newest first' : 'Oldest first'; }}
  sortBtn.addEventListener('click', function () {{ setSort(!oldest); run(); }});
  var p = new URLSearchParams(location.search);
  q.value = p.get('q') || ''; venue.value = p.get('venue') || ''; setYear(p.get('year') || ''); setSort(p.get('sort') === 'old');
  fetch({json.dumps(data_url)}).then(function (r) {{ return r.json(); }}).then(function (data) {{
    rows = data.gigs;
    rows.forEach(function (r) {{ r._t = fold(r[2] + ' ' + r[3] + ' ' + r[1] + ' ' + dateLabel(r[0]) + ' ' + MONTHS[+r[0].slice(5, 7) - 1]); }});
    run(true);
  }}).catch(function () {{ showing.textContent = '0'; empty.hidden = false;
    empty.textContent = "Sorry - the archive didn't load. Please refresh the page."; }});
}})();
</script>"""
    return page_shell(title="Norwich gig archive - every gig since " + since + " | Norwich Gigs",
                      description=f"Search {stats['total']:,} past gigs in Norwich since {since}, "
                                  f"at {len(stats['venues'])} venues including "
                                  + ", ".join(v for v, _ in top[:4]) + ".",
                      canonical=f"{site_url}/archive/",
                      body=collage_header("Norwich gig archive", ("GIG", "ARCHIVE"),
                                          ("EVERY GIG", f"SINCE {first.year}"),
                                          f"Every gig we've listed since {esc(since)}. Search for a band, a venue "
                                          "or a night you remember.") + f'<div class="home-card">{body}</div>',
                      home_url=home_url, crumbs=False, trail=[("Home", home_url), ("Gig archive", None)])


# ── Venue pages (/venues/<slug>/) ────────────────────────────────────────────
VENUES_PAGE = "/p/music-venues-in-our-city.html"
# Venue names in the gig data -> the matching card on the Venues page.
VENUE_CARD_FOR = {
    "LCR": "The Nick Rayns LCR", "Waterfront": "The Adrian Flux Waterfront",
    "Waterfront Studio": "The Adrian Flux Waterfront", "Arts Centre": "Norwich Arts Centre",
    "Voodoos": "Voodoo Daddy's Show Room", "Gonzos": "Gonzo's Two Room", "Holloway": "The Holloway",
    "Epic": "Epic Studios", "Space": "Space Studios", "Brickmakers": "The Brickmakers",
    "Last Pub": "The Last Pub Standing", "Garage": "The Garage", "Yalm": "Yalm", "The Halls": "The Halls",
    "Dead Wax": "Dead Wax Social", "Reindeer": "The Reindeer", "The Reindeer": "The Reindeer",
    "Rumsey Wells": "Rumsey Wells", "Playhouse": "Norwich Playhouse", "Artichoke": "The Artichoke",
    "Walnut Tree Shades": "Walnut Tree Shades",
    "Next Door": "Next Door", "The Church": "The Church Piano Bar",
    "Klanghaus": "KlangHaus", "Maddermarket": "Maddermarket Theatre", "Ribs of Beef": "Ribs of Beef",
    "Revolucion de Cuba": "Revolución de Cuba", "HMV": "HMV Norwich", "Hangar": "The Hangar",
}
# Not venues (festivals and one-off events filed under a "venue" name).
NOT_A_VENUE = re.compile(r"festival|summer sessions", re.I)
YEAR_FOOTER = ""                          # footer link to the newest year page (set in main)
VENUE_PHOTOS: dict[str, str] = {}         # Venues page card name -> its photo in assets/venues (set in main)
VENUE_PAGE_URLS: dict[str, str] = {}     # gig data venue name -> /venues/<slug>/ (set in main)
# The home page's card / search styles, saved once as /assets/cards.css (in main)
# and shared by the gig, venue and archive pages.
CARDS_LINK = '<link rel="stylesheet" href="/assets/cards.css">'
CARDS_SCRIPT = """<script>
// Cards (as on the home page) open their gig page; the calendar button downloads its .ics file.
document.querySelectorAll('.v-lists tr[data-gig-page]').forEach(function (tr) {
  tr.classList.add('is-clickable');
  tr.addEventListener('click', function (e) {
    if (e.target.closest('.calendar-btn')) { e.preventDefault(); location.href = tr.dataset.gigPage + 'gig.ics'; return; }
    if (e.target.closest('a, button') || String(window.getSelection && window.getSelection())) return;
    location.href = tr.dataset.gigPage;
  });
});
document.querySelectorAll('.v-lists img.event-poster').forEach(function (img) {
  img.addEventListener('error', function () {
    if (img.dataset.orig && !img.dataset.triedOrig) { img.dataset.triedOrig = '1'; img.src = img.dataset.orig; return; }
    var i = document.createElement('i'); i.className = 'fas fa-music'; img.replaceWith(i);
  });
});
</script>"""


def linked_row(ev: dict, cfg: dict, url: str) -> str:
    """A home-page card whose date is also a plain link to the gig page, so
    search engines can follow it (the whole card is clickable via script)."""
    row = row_html(ev, cfg, gig_page=url, listen=listen_link(ev))
    return re.sub(r'<td class="date-cell">(.*?)</td>',
                  lambda m: f'<td class="date-cell"><a class="card-link" href="{esc(url)}">{m.group(1)}</a></td>',
                  row, count=1, flags=re.S)


def collage_header(h1: str, big: tuple, small: tuple, mission: str, mission_id: str = "") -> str:
    """Page header in the About Us style: two big blocky words (yellow, black)
    over three small tilted ones (green, yellow, green). The real heading is
    kept for search engines and screen readers."""
    big_html = "".join(f'<span class="{c}">{esc(w)}</span>' for w, c in zip(big, ("c-yellow", "c-ink")))
    small_html = "".join(f'<span class="{c}">{esc(w)}</span>' for w, c in zip(small, ("d-green", "d-yellow", "d-green")))
    length = len("".join(big))
    size = " longer" if length > 15 else " long" if length > 11 else ""
    return (f'<header class="ng-hero"><h1 class="sr-only">{esc(h1)}</h1>'
            f'<div class="ng-collage{size}" aria-hidden="true"><div class="c-main">{big_html}</div>'
            f'<div class="c-sub">{small_html}</div></div>'
            f'<p class="mission"{f" id={chr(34)}{mission_id}{chr(34)}" if mission_id else ""}>{mission}</p></header>')


def card_list(title: str, events: list, cfg: dict, slug_of) -> str:
    """A heading and gig cards exactly like the home page's."""
    if not events:
        return ""
    rows = "".join(linked_row(e, cfg, f"/gigs/{slug_of(e)}/") for e in events)
    return (f'<h2 class="v-h2">{esc(title)}</h2><div class="events-table-container view-detailed">'
            f'<table class="events-table"><tbody>{rows}</tbody></table></div>')


_WEB_IMAGES: dict = {}


def web_image(f: Path, max_size: int) -> tuple[str, bytes | None]:
    """A small WebP copy of an uploaded photo (phone and website photos can be
    1MB+): (file name to publish it under, its bytes). Needs Pillow; without it,
    or for a file Pillow can't read, it's (original name, None) and the original
    is published as it is."""
    key = (f, max_size)
    if key not in _WEB_IMAGES:
        try:
            from io import BytesIO
            from PIL import Image, ImageOps
            im = ImageOps.exif_transpose(Image.open(f))
            im = im.convert("RGBA" if ("A" in im.getbands() or "transparency" in im.info) else "RGB")
            im.thumbnail((max_size, max_size))
            buf = BytesIO()
            im.save(buf, "WEBP", quality=78, method=4)
            _WEB_IMAGES[key] = (f.stem + ".webp", buf.getvalue())
        except Exception:
            _WEB_IMAGES[key] = (f.name, None)
    return _WEB_IMAGES[key]


def publish_images(src: Path, dest: Path, max_size: int) -> None:
    """Copy a folder of uploaded pictures into the site, as small WebP copies where possible."""
    dest.mkdir(parents=True, exist_ok=True)
    for f in sorted(src.iterdir()):
        if f.suffix.lower() not in IMAGE_TYPES:
            continue
        name, data = web_image(f, max_size)
        if data is None:
            shutil.copyfile(f, dest / name)
        else:
            (dest / name).write_bytes(data)


IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".avif")
VENUE_PHOTO_SIZE = 1000      # longest side, px, of the published venue photos
PLACEHOLDER_SIZE = 400


def own_resized(url: str) -> bool:
    """Is this one of our own pictures that the build has already made small?"""
    return "/assets/venues/" in url or "/assets/placeholders/" in url and url.endswith(".webp")


def find_venue_photos(cfg: dict, site_url: str) -> dict[str, str]:
    """Match the photos in assets/venues/ to the Venues page cards by name,
    whatever the capitals or file type: "LCR.jpg", "the-church.png" and
    "arts-centre.webp" find "The Nick Rayns LCR", "The Church Piano Bar" and
    "Norwich Arts Centre". Returns card name -> full photo URL."""
    if not VENUE_PHOTOS_DIR.exists():
        return {}
    card_for = {}
    for card in venue_cards():
        card_for.setdefault(venue_slug(card), card)
    for short, card in VENUE_CARD_FOR.items():
        for n in (short, cfg.get("VENUE_NAMES", {}).get(short, "")):
            if n:
                card_for.setdefault(venue_slug(n), card)
    photos = {}
    for f in sorted(VENUE_PHOTOS_DIR.iterdir()):
        if f.suffix.lower() not in IMAGE_TYPES:
            continue
        card = card_for.get(venue_slug(re.sub(r"[-_]+", " ", f.stem)))
        if card:
            photos[card] = f"{site_url}/assets/venues/{quote(web_image(f, VENUE_PHOTO_SIZE)[0])}"
        else:
            print(f"Venue photo {f.name}: no card on the Venues page called that")
    # Cards waiting for a photo in assets/venues/ use the venue's placeholder meanwhile.
    for name, card in venue_cards().items():
        if name not in photos and "/assets/venues/" in card["image"]:
            logo = next((cfg.get("VENUE_LOGOS", {}).get(short) for short, c in VENUE_CARD_FOR.items()
                         if c == name and cfg.get("VENUE_LOGOS", {}).get(short)), "")
            if logo:
                photos[name] = logo
            print(f"Venue photo for {name}: not uploaded yet"
                  + (" (showing its placeholder)" if logo else ""))
    return photos


def card_photo_html(url: str, alt: str) -> str:
    """A venue card's photo: our own small copy if the build made one, otherwise
    an 800px WebP copy from wsrv.nl, falling back to the original."""
    if url.endswith(".webp") and "/assets/" in url:
        return f'<img src="{esc(url)}" alt="{esc(alt)}" class="venue-image" loading="lazy" decoding="async">'
    small = f"https://wsrv.nl/?url={quote(url, safe='')}&w=800&output=webp&q=75"
    return (f'<img src="{esc(small)}" alt="{esc(alt)}" class="venue-image" loading="lazy" decoding="async" '
            f'onerror="this.onerror=null;this.src=\'{esc(url)}\'">')


def use_placeholders(cfg: dict, site_url: str, data_venues: set = frozenset()) -> None:
    """Point VENUE_LOGOS at any pictures in assets/placeholders/. A file can be
    named after the venue's short name ("waterfront") or full name
    ("adrian-flux-waterfront"); "the" at the start is optional."""
    if not PLACEHOLDERS_DIR.exists():
        return
    names = set(cfg.get("VENUE_NAMES", {})) | set(cfg.get("VENUE_LOGOS", {})) | {v for v in data_venues if v}
    by_slug = {}
    for short in names:
        for n in (short, cfg.get("VENUE_NAMES", {}).get(short, "")):
            if n:
                by_slug.setdefault(venue_slug(n), short)
    for f in sorted(PLACEHOLDERS_DIR.iterdir()):
        if f.suffix.lower() not in IMAGE_TYPES:
            continue
        short = by_slug.get(venue_slug(re.sub(r"[-_]+", " ", f.stem)))
        if short:
            cfg.setdefault("VENUE_LOGOS", {})[short] = \
                f"{site_url}/assets/placeholders/{quote(web_image(f, PLACEHOLDER_SIZE)[0])}"
        else:
            print(f"Placeholder {f.name}: no venue called that (see VENUE_NAMES in site_config.json)")


def venue_slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^the\s+", "", s.replace("'", "").replace("’", ""))
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def venue_cards() -> dict[str, dict]:
    """The cards on the Venues page (site_pages/p/music-venues-in-our-city.html):
    name, photo, types, description, features and links, keyed by name."""
    path = SITE_PAGES / VENUES_PAGE.lstrip("/")
    if not path.exists():
        return {}
    cards = {}
    for art in re.findall(r'<article class="venue-card".*?</article>', path.read_text(encoding="utf-8"), re.S):
        def one(pattern):
            m = re.search(pattern, art, re.S)
            return html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else ""
        name = one(r'class="venue-name"[^>]*>(.*?)<')
        if not name:
            continue
        img = re.search(r'<img src="([^"]+)"[^>]*alt="([^"]*)"', art)
        links = re.findall(r'<a href="([^"]+)" class="venue-btn( secondary)?"', art)
        cards[name] = {
            "name": name,
            "image": VENUE_PHOTOS.get(name) or (html.unescape(img.group(1)) if img else ""),
            "image_alt": html.unescape(img.group(2)) if img else name,
            "types": [html.unescape(t) for t in re.findall(r'class="venue-type[^"]*">(.*?)<', art)],
            "description": one(r'class="venue-description"[^>]*>(.*?)</p>'),
            "features": [(icon, html.unescape(re.sub(r"<[^>]+>", "", t)).strip())
                         for icon, t in re.findall(r'<span class="feature-tag"><i class="fas (fa-[\w-]+)"></i>(.*?)</span>', art, re.S)],
            "website": next((html.unescape(u) for u, sec in links if not sec), ""),
            "events_link": next((html.unescape(u) for u, sec in links if sec), ""),
        }
    return cards


def plan_venues(cfg: dict, events: list, arch_venue_counts: dict) -> list[dict]:
    """Which venue pages to make: every card on the Venues page, plus any other
    venue with upcoming gigs or at least 5 in the archive."""
    cards = venue_cards()
    upcoming_counts: dict[str, int] = {}
    for e in events:
        upcoming_counts[e.get("venue", "")] = upcoming_counts.get(e.get("venue", ""), 0) + 1
    venues: dict[str, dict] = {}
    for name, card in cards.items():
        venues[name] = {"name": name, "card": card, "data_names": set()}
    for data_name in set(upcoming_counts) | set(arch_venue_counts):
        if not data_name or NOT_A_VENUE.search(data_name):
            continue
        card_name = VENUE_CARD_FOR.get(data_name)
        if card_name in venues:
            venues[card_name]["data_names"].add(data_name)
        elif upcoming_counts.get(data_name) or arch_venue_counts.get(data_name, 0) >= 5:
            full = cfg["VENUE_NAMES"].get(data_name, data_name)
            venues.setdefault(full, {"name": full, "card": None, "data_names": set()})["data_names"].add(data_name)
    out = []
    for v in venues.values():
        v["slug"] = venue_slug(v["name"])
        v["url"] = f"/venues/{v['slug']}/"
        out.append(v)
    return sorted(out, key=lambda v: v["name"].lower().removeprefix("the "))


def venue_page(v: dict, upcoming: list, past: list, cfg: dict, *, site_url: str, home_url: str,
               slug_of, archive_name: str, home_css: str, today: date) -> str:
    """One venue: photo + info from its Venues-page card, its upcoming gigs
    (linking to their gig pages) and its history from the archive."""
    name, card = v["name"], v["card"] or {}
    page_url = f"{site_url}{v['url']}"
    first = parse_date(past[-1][0]) if past else None
    lede_bits = []
    if upcoming:
        lede_bits.append(f"<strong>{len(upcoming)} upcoming gig{'s' if len(upcoming) != 1 else ''}</strong>")
    if past:
        lede_bits.append(f"{len(past):,} in our archive since {MONTHS[first.month - 1]} {first.year}")
    photo = card.get("image", "")
    photo_html = (f'<img src="{esc(photo if own_resized(photo) and photo.endswith(".webp") else poster_url(photo, 900))}" data-orig="{esc(photo)}" alt="{esc(card.get("image_alt", name))}" '
                  f'width="450" height="450" fetchpriority="high">') if photo else '<i class="fas fa-music"></i>'
    types = "".join(f'<span class="v-type{" alt" if i else ""}">{esc(t)}</span>' for i, t in enumerate(card.get("types", [])))
    feats = "".join(f'<span class="v-feature"><i class="fas {esc(icon)}"></i> {esc(t)}</span>'
                    for icon, t in card.get("features", []))
    buttons = []
    if card.get("website"):
        buttons.append(f'<a class="btn btn-tickets" href="{esc(tracked(card["website"], "venue_page"))}" rel="noopener" target="_blank">'
                       f'<i class="fas fa-globe"></i> Venue website</a>')
    if past:
        buttons.append(f'<a class="btn btn-listen" href="/archive/?venue={quote(archive_name)}">'
                       f'<i class="fas fa-search"></i> Search past gigs</a>')
    # Below the top card: the gig lists, built exactly like the home page's cards.
    logo = cfg["VENUE_LOGOS"].get(archive_name, "")
    up_rows, current = [], None
    for e in upcoming:
        y, m = int(e["date"][:4]), int(e["date"][5:7])
        if (y, m) != current:
            current = (y, m)
            up_rows.append(divider_html(y, m, today, cfg))
        up_rows.append(linked_row(e, cfg, f"/gigs/{slug_of(e)}/"))
    if upcoming:
        upcoming_html = (f'<h2 class="v-h2">Upcoming gigs at {esc(name)}</h2>'
                         f'<div class="events-table-container view-detailed"><table class="events-table"><tbody>'
                         f'{"".join(up_rows)}</tbody></table></div>')
    else:
        where = card.get("events_link") or card.get("website")
        upcoming_html = ('<h2 class="v-h2">Upcoming gigs</h2><p class="v-none">No gigs listed here right now.'
                         + (f' Check <a href="{esc(where)}" rel="noopener">the venue\'s own listings</a>, or' if where else "")
                         + ' see <a href="/gigs/">everything coming up in Norwich</a>.</p>')

    def past_row(r):
        poster, is_logo = (r[6], False) if r[6] else (poster_url(logo, 288, "inside") if logo else "", True)
        img = (f'<img class="event-poster{" is-logo" if is_logo else ""}" src="{esc(poster)}" alt="" loading="lazy" '
               f'width="96" height="96">' if poster else '<i class="fas fa-music"></i>')
        d = parse_date(r[0])
        sub = f'<span class="arch-sub">with {esc(r[3])}</span>' if r[3] else ""
        return (f'<tr{" class=is-clickable data-gig-page=" + chr(34) + esc(r[5]) + chr(34) if r[5] else ""}>'
                f'<td class="poster-cell">{img}</td>'
                f'<td class="date-cell">{ordinal(d.day)} {MONTHS[d.month - 1][:3]} {d.year}</td>'
                f'<td class="venue-cell">{esc(r[1])}</td><td class="event-cell">{esc(r[2])}{sub}</td>'
                + (f'<td class="price-cell">{esc(r[4])}</td>' if r[4] else "") + '</tr>')

    past_html = (f'<h2 class="v-h2">Recently at {esc(name)}</h2>'
                 f'<div class="events-table-container view-detailed"><table class="events-table"><tbody>'
                 f'{"".join(past_row(r) for r in past[:12])}</tbody></table></div>'
                 f'<p class="v-more"><a class="qf-btn" href="/archive/?venue={quote(archive_name)}">'
                 f'<i class="fas fa-search"></i> See all {len(past):,} past gigs at {esc(name)}</a></p>') if past else ""
    desc = card.get("description") or f"Live music at {name}, Norwich."
    body = f"""<div class="gig venue">
<div class="gig-top">
  <div class="poster{' no-image' if not photo else ''}">{photo_html}</div>
  <div class="gig-info">
    <div class="v-types">{types}</div>
    <h1>{esc(name)}</h1>
    <p class="gig-venue"><i class="fas fa-map-marker-alt"></i> Norwich</p>
    <p class="v-desc">{esc(desc)}</p>
    {f'<p class="v-lede">{" · ".join(lede_bits)}</p>' if lede_bits else ""}
    {f'<div class="v-features">{feats}</div>' if feats else ""}
    <div class="buttons">{''.join(buttons)}</div>
  </div>
</div>
<div class="home-card v-lists">
{home_css}
{upcoming_html}
{past_html}
</div>
</div>
<script>
// Cards open their gig page; the calendar button downloads that gig's .ics file.
document.querySelectorAll('.v-lists tr[data-gig-page]').forEach(function (tr) {{
  tr.classList.add('is-clickable');
  tr.addEventListener('click', function (e) {{
    var cal = e.target.closest('.calendar-btn');
    if (cal) {{ e.preventDefault(); location.href = tr.dataset.gigPage + 'gig.ics'; return; }}
    if (e.target.closest('a, button') || String(window.getSelection && window.getSelection())) return;
    location.href = tr.dataset.gigPage;
  }});
}});
document.querySelectorAll('img[data-orig], img[data-logo], img.event-poster').forEach(function (img) {{
  img.addEventListener('error', function () {{
    if (img.dataset.orig && !img.dataset.triedOrig) {{ img.dataset.triedOrig = '1'; img.src = img.dataset.orig; return; }}
    if (img.dataset.logo && !img.dataset.tried) {{ img.dataset.tried = '1'; img.classList.add('is-logo'); img.src = img.dataset.logo; return; }}
    var i = document.createElement('i'); i.className = 'fas fa-music'; img.replaceWith(i);
  }});
}});
</script>"""
    ld = {
        "@context": "https://schema.org", "@type": "MusicVenue", "name": name, "url": page_url,
        "description": desc,
        "address": {"@type": "PostalAddress", "addressLocality": "Norwich", "addressRegion": "Norfolk",
                    "addressCountry": "GB"},
    }
    if photo:
        ld["image"] = photo
    if card.get("website"):
        ld["sameAs"] = [card["website"]]
    if upcoming:
        ld["event"] = [{"@type": "MusicEvent", "name": clean_name(e.get("event_name", ""))[0],
                        "startDate": e["date"], "url": f"{site_url}/gigs/{slug_of(e)}/",
                        "location": {"@type": "Place", "name": name, "address": ld["address"]}}
                       for e in upcoming[:30]]
    extra = f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>'
    title_bits = f"{len(upcoming)} upcoming gigs" if upcoming else "gigs and info"
    return page_shell(title=f"{name}, Norwich - {title_bits} | Norwich Gigs",
                      description=(f"Live music at {name}, Norwich: {desc[:120].rstrip('.')}. "
                                   f"See {'all ' + str(len(upcoming)) + ' upcoming gigs' if upcoming else 'what is on'}"
                                   f"{' and ' + format(len(past), ',') + ' past gigs' if past else ''}."),
                      canonical=page_url, body=body, home_url=home_url, crumbs=False,
                      trail=[("Home", home_url), ("Venues", VENUES_PAGE), (name, None)],
                      og_image=photo, extra_head=extra)


def link_venue_cards(page_html: str, venues: list) -> str:
    """On the Venues page, each card gets a 'Gigs & info' button and opens its
    venue page when clicked anywhere (the website links still work)."""
    url_of = {v["name"]: v["url"] for v in venues}

    def fix(m):
        art = m.group(0)
        n = re.search(r'class="venue-name"[^>]*>(.*?)<', art)
        name = html.unescape(n.group(1)).strip() if n else ""
        if VENUE_PHOTOS.get(name):
            alt = re.search(r'<img [^>]*alt="([^"]*)"', art)
            art = re.sub(r'<img [^>]*class="venue-image"[^>]*>',
                         lambda _: card_photo_html(VENUE_PHOTOS[name], html.unescape(alt.group(1)) if alt else name),
                         art, count=1)
        url = url_of.get(name)
        if not url:
            return art
        art = art.replace('<article class="venue-card"', f'<article class="venue-card has-page" data-href="{url}"', 1)
        art = re.sub(r'(<h2 class="venue-name"[^>]*>)(.*?)(</h2>)', rf'\1<a href="{url}">\2</a>\3', art, count=1, flags=re.S)
        return art.replace('<div class="venue-footer">',
                           f'<div class="venue-footer"><a href="{url}" class="venue-btn venue-btn-gigs">'
                           f'<i class="fas fa-music"></i> Gigs &amp; venue info</a>', 1)

    page_html = re.sub(r'<article class="venue-card".*?</article>', fix, page_html, flags=re.S)
    script = """<style>.venue-card.has-page{cursor:pointer}.venue-name a{color:inherit;text-decoration:none}
.venue-footer{flex-wrap:wrap !important}
.venue-btn-gigs{flex:1 1 100% !important;justify-content:center;white-space:nowrap;background:#256e24 !important;color:#fff !important;border-color:#256e24 !important;border-radius:40px !important}</style>
<script>document.querySelectorAll('.venue-card[data-href]').forEach(function(c){c.addEventListener('click',function(e){
if(e.target.closest('a,button')||(window.getSelection&&String(window.getSelection())))return;location.href=c.dataset.href;});});</script>"""
    return page_html.replace("</body>", script + "\n</body>", 1)


def weekend_days(d: date) -> list[date]:
    """This weekend (Fri-Sun): the coming one, or the rest of it if we're in it."""
    if d.weekday() >= 4:                       # Fri, Sat or Sun
        return [d + timedelta(days=i) for i in range(0, 7 - d.weekday())]
    fri = d + timedelta(days=4 - d.weekday())
    return [fri, fri + timedelta(days=1), fri + timedelta(days=2)]


# ── The year in gigs (/2026-in-gigs/) ─────────────────────────────────────────
# A big, colourful, one-stat-per-screen round-up of the year, built from the
# archive. A year's page appears from 1 December and updates daily until New
# Year; past years stay up. Settings in site_config.json, under YEAR_IN_GIGS:
#   "hide_acts": names left out of the "played Norwich the most" list (jam nights...)
#   "same_act":  {"Peter T": "Peter Turrell"} counts spellings as one act

YEAR_FIRST = 2026            # the first full year in the archive
YEAR_SKIP_ACTS = {"support", "supports", "more", "and more", "guests", "special guests",
                  "an evening", "tba", "tbc", "dj", "djs", "residents", "all night long",
                  "all night", "b2b", "dj set", "live set"}


def year_page_years(today: date) -> list[int]:
    last = today.year if today.month == 12 else today.year - 1
    return list(range(YEAR_FIRST, last + 1))


def year_page_path(year: int) -> str:
    return f"/{year}-in-gigs/"


def year_stats(year: int, today: date, cfg: dict) -> dict | None:
    """Everything the year page shows, counted the same way as the archive page."""
    if not ARCHIVE_JSON.exists():
        return None
    settings = cfg.get("YEAR_IN_GIGS", {})
    hide = {artist_links.norm(a) for a in settings.get("hide_acts", [])} | YEAR_SKIP_ACTS
    same = {artist_links.norm(k): v for k, v in settings.get("same_act", {}).items()}
    keep_out = _event_filter()
    rows, seen = [], set()
    for g in json.loads(ARCHIVE_JSON.read_text(encoding="utf-8")).get("gigs", []):
        if not g.get("date", "").startswith(str(year)) or g.get("removed_early"):
            continue
        try:
            d = date.fromisoformat(g["date"])
        except ValueError:          # a venue's typo, like 31 September
            continue
        if keep_out and any(keep_out(n) for n in [g.get("event_name", ""), *g.get("also_listed_as", [])]):
            continue
        name = clean_name(g.get("event_name", ""))[0].strip()
        if not name or (d, g.get("venue"), name.lower()) in seen:
            continue
        seen.add((d, g.get("venue"), name.lower()))
        rows.append((d, g, name))
    if not rows:
        return None

    total = len(rows)
    venue_n: dict[str, int] = {}
    venue_code: dict[str, str] = {}
    full_names = cfg.get("VENUE_NAMES", {})
    for _, g, _ in rows:
        v = full_names.get(g["venue"]) or ARCHIVE_VENUE_NAMES.get(g["venue"], g["venue"])
        venue_n[v] = venue_n.get(v, 0) + 1
        venue_code.setdefault(v, g["venue"])
    month_n = [0] * 12
    day_n: dict[date, int] = {}
    weekday_n = [0] * 7
    for d, _, _ in rows:
        month_n[d.month - 1] += 1
        day_n[d] = day_n.get(d, 0) + 1
        weekday_n[d.weekday()] += 1
    top_day = max(day_n.values())

    acts: dict[str, int] = {}
    spelling: dict[str, dict[str, int]] = {}
    for _, g, name in rows:
        on_bill = set()
        if artist_links.NOT_A_GIG.search(name):     # open mics, jam nights: the host isn't the act
            continue
        for act in artist_links.split_acts(title_acts(name) + support_acts(g)):
            v = artist_links.act_variants(act)
            if not v:
                continue
            key = artist_links.norm(v[0])
            if key in same:
                v, key = [same[key]], artist_links.norm(same[key])
            if key in hide or len(key) < 2:
                continue
            on_bill.add(key)
            spelling.setdefault(key, {})
            spelling[key][v[0]] = spelling[key].get(v[0], 0) + 1
        for key in on_bill:
            acts[key] = acts.get(key, 0) + 1
    def shown_name(key):   # the most used spelling, in title case if it was all capitals or all small
        s = max(spelling[key].items(), key=lambda kv: kv[1])[0]
        return s.title() if (s.isupper() and len(s) > 4) or s.islower() else s

    return {
        "year": year, "total": total, "still_to_come": sum(1 for d, _, _ in rows if d >= today),
        "days": 366 if year % 4 == 0 else 365,
        "venues": sorted(venue_n.items(), key=lambda kv: (-kv[1], kv[0])),
        "venue_code": venue_code,
        "months": month_n,
        "top_days": sorted(d for d, n in day_n.items() if n == top_day)[:3], "top_day_n": top_day,
        "weekdays": weekday_n,
        "acts": len(acts),
        "top_acts": [(shown_name(k), n) for k, n in sorted(acts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]],
    }


def _about(x: float) -> str:
    """5.8 -> "nearly 6", 6.2 -> "over 6", 6.0 -> "6"."""
    whole = int(x)
    if x - whole >= 0.5:
        return f"nearly {whole + 1}"
    return f"over {whole}" if x - whole >= 0.1 else str(whole)


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def year_page(st: dict, *, site_url: str, home_url: str) -> str:
    y = st["year"]
    path = year_page_path(y)
    total, n_venues = st["total"], len(st["venues"])
    per_day = total / st["days"]
    bars = lambda n, top: f'style="--w:{max(4, round(100 * n / top))}%"'   # noqa: E731

    top_v = st["venues"][:5]
    venue_rows = "".join(
        f'<li><span class="yg-rank">{i}</span>'
        + (f'<a href="{esc(VENUE_PAGE_URLS[st["venue_code"][v]])}">{esc(v)}</a>'
           if VENUE_PAGE_URLS.get(st["venue_code"][v]) else f'<span>{esc(v)}</span>')
        + f'<span class="yg-bar" {bars(n, top_v[0][1])}></span><b>{n}</b></li>'
        for i, (v, n) in enumerate(top_v, 1))

    months = st["months"]
    busiest = max(range(12), key=lambda i: months[i])
    active = [i for i in range(12) if months[i]]
    quietest = min(active, key=lambda i: months[i])
    month_bars = "".join(
        f'<li class="{"yg-hot" if i == busiest else ""}"><span class="yg-col" '
        f'style="--i:{i};--h:{max(3, round(100 * months[i] / months[busiest]))}%"></span>'
        f'<span class="yg-m">{MONTHS[i][:1]}</span><span class="sr-only">{MONTHS[i]}: {months[i]} gigs</span></li>'
        for i in range(12))

    wd = st["weekdays"]
    top_wd = max(range(7), key=lambda i: wd[i])
    low_wd = min(range(7), key=lambda i: wd[i])
    weekday_rows = "".join(
        f'<li class="{"yg-hot" if i == top_wd else ""}"><span>{WEEKDAYS[i][:3]}</span>'
        f'<span class="yg-bar" {bars(wd[i], wd[top_wd])}></span><b>{wd[i]}</b></li>' for i in range(7))

    nights = [f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}" for d in st["top_days"]]
    night_note = ("on one night" if len(nights) == 1 else
                  "each on one night" if len(nights) == 2 else "on each of those nights")

    act_rows = "".join(f'<li><span class="yg-rank">{i}</span><span>{esc(a)}</span><b>{n} gigs</b></li>'
                       for i, (a, n) in enumerate(st["top_acts"], 1))
    to_come = (f'<p class="yg-note">Including {st["still_to_come"]} still to come before New Year, '
               f'so this keeps counting every day</p>' if st["still_to_come"] else "")
    weekend = round(100 * (wd[4] + wd[5]) / total)

    def card(cls, inner, label):
        return f'<section class="yg-card {cls}" aria-label="{esc(label)}"><div class="yg-in">{inner}</div></section>'

    logo = ('<img class="yg-logo" src="/assets/norwichgigs-logo-480.webp" '
            'srcset="/assets/norwichgigs-logo-360.webp 360w, /assets/norwichgigs-logo-480.webp 480w" '
            'sizes="240px" width="480" height="220" alt="Norwich Gig List">')
    stk = lambda text, cls="": f'<span class="yg-stk {cls}">{text}</span>'   # noqa: E731
    cards = [
        card("yg-c0", f"""{logo}
<p class="yg-kicker">presents</p>
<h1 class="yg-title">{stk("Norwich&rsquo;s", "k-green")} {stk(str(y), "k-ink")} {stk("in gigs!", "k-yellow")}</h1>
<p class="yg-lede">Every gig we listed this year, counted up!</p>
<a class="yg-down" href="#yg-1" aria-label="Start">Let&rsquo;s go <i class="fas fa-arrow-down" aria-hidden="true"></i></a>""",
             f"Norwich's {y} in gigs"),
        card("yg-c1", f"""<p class="yg-kicker">This year Norwich put on</p>
<p class="yg-big"><span class="yg-count" data-to="{total}">{total:,}</span></p>
<p class="yg-unit">{stk("gigs!", "k-ink")}</p>
<p class="yg-text">That&rsquo;s {_about(per_day)} every single day!</p>{to_come}""", "Total gigs"),
        card("yg-c2", f"""<p class="yg-kicker">Spread across</p>
<p class="yg-big"><span class="yg-count" data-to="{n_venues}">{n_venues}</span></p>
<p class="yg-unit">{stk("venues", "k-yellow")}</p>
<p class="yg-text">The ones that put on the most</p>
<ol class="yg-list">{venue_rows}</ol>""", "Venues"),
        card("yg-c3", f"""<p class="yg-kicker">The busiest month was</p>
<p class="yg-word">{stk(MONTHS[busiest], "k-yellow")}</p>
<p class="yg-text"><b>{months[busiest]}</b> gigs! {MONTHS[quietest]} was the quietest, with {months[quietest]}</p>
<ol class="yg-months" aria-label="Gigs each month">{month_bars}</ol>""", "Busiest month"),
        card("yg-c4", f"""<p class="yg-kicker">The biggest night{'s' if len(nights) > 1 else ''} of the year</p>
<p class="yg-word yg-dates">{''.join(stk(esc(n), ("k-ink", "k-green", "k-yellow")[i % 3]) for i, n in enumerate(nights))}</p>
<p class="yg-text"><b class="yg-count" data-to="{st['top_day_n']}">{st['top_day_n']}</b> gigs {night_note}! Good luck choosing</p>""",
             "Biggest night"),
        card("yg-c5", f"""<p class="yg-kicker">The best night out?</p>
<p class="yg-word">{stk(WEEKDAYS[top_wd], "k-yellow")}</p>
<p class="yg-text">{wd[top_wd]} gigs on {WEEKDAYS[top_wd]}s, and {weekend}% of the year&rsquo;s gigs fell on a Friday
or Saturday! {WEEKDAYS[low_wd]} was the quiet one</p>
<ol class="yg-list yg-days">{weekday_rows}</ol>""", "Gigs by day of the week"),
        card("yg-c6", f"""<p class="yg-kicker">On stage this year</p>
<p class="yg-big"><span class="yg-count" data-to="{st['acts']}">{st['acts']:,}</span></p>
<p class="yg-unit">{stk("different acts!", "k-green")}</p>
<p class="yg-text">The ones who played Norwich the most</p>
<ol class="yg-list yg-acts">{act_rows}</ol>""", "Acts"),
        card("yg-c7", f"""{logo}
<p class="yg-kicker">That&rsquo;s {y}!</p>
<h2 class="yg-title">{stk("Here&rsquo;s to", "k-yellow")} {stk(str(y + 1), "k-green")}</h2>
<p class="yg-lede">Thanks to every venue, band, promoter and person who turned up!</p>
<div class="yg-ctas">
<a class="yg-btn yg-btn-main" href="/gigs/">What&rsquo;s on next</a>
<a class="yg-btn" href="/archive/?year={y}">Every gig from {y}</a>
<a class="yg-btn" href="https://instagram.com/gigsnorwich" rel="noopener"><i class="fab fa-instagram" aria-hidden="true"></i> Follow us</a>
<button class="yg-btn" type="button" id="yg-share"><i class="fas fa-share" aria-hidden="true"></i> Share this</button>
</div>""", f"Here's to {y + 1}"),
    ]
    cards[1] = cards[1].replace('<section class="yg-card yg-c1"', '<section id="yg-1" class="yg-card yg-c1"', 1)

    body = f"""<div class="yg">{''.join(cards)}</div>
<script>
(function(){{
  var still = matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window);
  var cards = document.querySelectorAll('.yg-card');
  if (!still) {{
    var io = new IntersectionObserver(function(es){{ es.forEach(function(e){{
      if (!e.isIntersecting) return;
      var c = e.target; io.unobserve(c); c.classList.add('yg-on');
      c.querySelectorAll('.yg-count').forEach(function(n){{
        var to = +n.dataset.to, t0 = null;
        function step(t){{ t0 = t0 || t; var p = Math.min(1, (t - t0) / 1100);
          n.textContent = Math.round(to * (1 - Math.pow(1 - p, 3))).toLocaleString('en-GB');
          if (p < 1) requestAnimationFrame(step); }}
        requestAnimationFrame(step);
      }});
    }}); }}, {{threshold: 0.35}});
    document.documentElement.classList.add('yg-anim');
    cards.forEach(function(c){{ io.observe(c); }});
  }}
  var b = document.getElementById('yg-share');
  b && b.addEventListener('click', function(){{
    var d = {{title: document.title, url: location.href.split('#')[0]}};
    if (navigator.share) {{ navigator.share(d).catch(function(){{}}); return; }}
    navigator.clipboard && navigator.clipboard.writeText(d.url).then(function(){{ b.textContent = 'Link copied'; }});
  }});
}})();
</script>"""
    ld = {"@context": "https://schema.org", "@type": "Article",
          "headline": f"Norwich's {y} in gigs", "inLanguage": "en-GB",
          "about": "Live music in Norwich", "url": f"{site_url}{path}",
          "author": {"@type": "Organization", "name": "Norwich Gigs", "url": f"{site_url}/"},
          "publisher": {"@id": f"{site_url}/#organization"},
          "image": f"{site_url}{LOGO}"}
    return page_shell(
        title=f"Norwich's {y} in Gigs: The Year in Live Music | Norwich Gigs",
        description=(f"{total:,} gigs at {n_venues} venues: Norwich's {y} in live music, from the busiest "
                     f"venues and nights to the acts who played the most."),
        canonical=f"{site_url}{path}", body=body, og_image=f"{site_url}{LOGO}",
        extra_head=(f'<style>{YEAR_CSS}</style>\n<script type="application/ld+json">'
                    + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"),
        home_url=home_url, trail=[("Home", "/"), (f"{y} in gigs", None)])


YEAR_CSS = """
/* Site colours only: yellow, green, dark green, black, white. Fonts as the front page:
   Archivo Black for the big blocky words, Plus Jakarta Sans for everything else. */
.yg { display: grid; gap: 14px; margin: 6px 0 10px; font-family: 'Plus Jakarta Sans', sans-serif; }
.yg-card { position: relative; overflow: hidden; min-height: min(86vh, 760px); display: flex; align-items: center;
  border: 2px solid #000; border-radius: 22px; padding: 36px 24px; scroll-margin-top: 12px; isolation: isolate; }
.yg-in { position: relative; z-index: 1; width: 100%; max-width: 560px; margin: 0 auto; container-type: inline-size; }
.yg-card::before, .yg-card::after { content: ""; position: absolute; z-index: 0; border-radius: 50%; pointer-events: none; border: 2px solid #000; }
.yg-card::before { width: min(70vmin, 340px); height: min(70vmin, 340px); right: max(-22vmin, -110px); top: max(-24vmin, -130px); }
.yg-card::after { width: min(46vmin, 220px); height: min(46vmin, 220px); left: max(-16vmin, -80px); bottom: max(-18vmin, -90px); }
.yg-logo { display: block; width: min(240px, 60%); height: auto; margin: 0 0 14px; background: #fff;
  border: 2px solid #000; border-radius: 14px; padding: 8px 12px; transform: rotate(-2deg); }
.yg-kicker { font-weight: 800; text-transform: uppercase; letter-spacing: .08em; font-size: 14px; margin: 0 0 10px; }
.yg-stk { display: inline-block; font-family: 'Archivo Black', sans-serif; font-weight: 400; line-height: .92;
  padding: .04em .2em .02em; text-transform: uppercase; letter-spacing: -0.02em; transform: rotate(var(--r, -2deg)); }
.yg-stk:nth-child(2n) { --r: 1.8deg; } .yg-stk:nth-child(3n) { --r: -1deg; }
.k-yellow { background: var(--yellow); color: #141414; }
.k-ink { background: #141414; color: var(--yellow); }
.k-green { background: var(--green); color: #fff; }
.yg-title { font-size: clamp(30px, 13cqi, 70px); line-height: 1; margin: 0 0 18px; display: flex; flex-wrap: wrap; gap: 8px 10px; }
.yg-lede { font-size: 19px; font-weight: 700; margin: 0 0 22px; max-width: 30ch; }
.yg-big { font-family: 'Archivo Black', sans-serif; font-size: clamp(60px, 28cqi, 168px); line-height: .9;
  letter-spacing: -0.04em; margin: 0; font-variant-numeric: tabular-nums; }
.yg-unit { font-size: clamp(26px, 8cqi, 46px); margin: 14px 0 16px; }
.yg-word { font-size: clamp(26px, 13.5cqi, 100px); margin: 4px 0 18px; white-space: nowrap; }
.yg-dates { font-size: clamp(22px, 9.5cqi, 56px); white-space: normal; display: flex; flex-direction: column; align-items: flex-start; gap: 10px; }
.yg-text { font-size: 18px; font-weight: 700; margin: 12px 0 14px; max-width: 34ch; }
.yg-note { font-size: 13px; font-weight: 700; margin: 0; }
.yg-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.yg-list li { display: grid; grid-template-columns: 30px minmax(0, 11em) 1fr auto; align-items: center; gap: 10px;
  font-weight: 800; font-size: 16px; }
.yg-list a, .yg-list span { color: inherit; line-height: 1.25; overflow-wrap: anywhere; }
.yg-rank { font-family: 'Archivo Black', sans-serif; font-size: 20px; }
.yg-bar { display: block; height: 14px; width: var(--w); border: 2px solid #000; border-radius: 99px; background: currentColor; }
.yg-days li { grid-template-columns: 44px 1fr auto; }
.yg-acts li { grid-template-columns: 30px 1fr auto; }
.yg-months { list-style: none; margin: 18px 0 0; padding: 0; display: grid; grid-template-columns: repeat(12, 1fr); gap: 5px; height: 170px; align-items: end; }
.yg-months li { display: flex; flex-direction: column; justify-content: flex-end; height: 100%; text-align: center; font-weight: 800; font-size: 12px; }
.yg-col { display: block; height: var(--h); border: 2px solid var(--yellow); border-radius: 8px 8px 3px 3px; background: transparent; }
.yg-hot .yg-col { background: var(--yellow); }
.yg-m { margin-top: 4px; }
.yg-down { display: inline-flex; gap: 8px; align-items: center; font-weight: 800; color: #000; background: var(--yellow);
  text-decoration: none; border: 2px solid #000; border-radius: 99px; padding: 9px 20px; }
.yg-ctas { display: flex; flex-wrap: wrap; gap: 10px; }
.yg-btn { display: inline-flex; align-items: center; gap: 8px; padding: 12px 20px; border: 2px solid #000; border-radius: 99px;
  background: #fff; color: #000; font: 800 15px 'Plus Jakarta Sans', sans-serif; text-decoration: none; cursor: pointer; }
.yg-btn-main { background: var(--yellow); }
.yg-btn:hover { background: var(--yellow); }
.yg-btn:focus-visible, .yg-down:focus-visible, .yg-list a:focus-visible { outline: 3px solid #fff; outline-offset: 3px; box-shadow: 0 0 0 6px #000; }
/* Colours: one background per card, shapes from the same five colours */
.yg-c0 { background: #fff; color: #141414; }
.yg-c0::before { background: var(--yellow); } .yg-c0::after { background: var(--green); }
.yg-c1 { background: var(--yellow); color: #141414; }
.yg-c1::before { background: var(--green); } .yg-c1::after { background: #fff; }
.yg-c2 { background: var(--green); color: #fff; }
.yg-c2::before { background: var(--green-dark); } .yg-c2::after { background: var(--yellow); }
.yg-c2 .yg-bar { color: var(--yellow); }
.yg-c3 { background: #141414; color: #fff; }
.yg-c3::before { background: var(--green); } .yg-c3::after { background: var(--yellow); }
.yg-c3 .yg-kicker, .yg-c3 .yg-m { color: var(--yellow); }
.yg-c4 { background: #fff; color: #141414; }
.yg-c4::before { background: var(--green); } .yg-c4::after { background: var(--yellow); }
.yg-c5 { background: var(--green-dark); color: #fff; }
.yg-c5::before { background: var(--yellow); } .yg-c5::after { background: var(--green); }
.yg-c5 .yg-bar { color: #fff; } .yg-c5 .yg-hot .yg-bar { color: var(--yellow); }
.yg-c6 { background: var(--yellow); color: #141414; }
.yg-c6::before { background: #141414; } .yg-c6::after { background: var(--green); }
.yg-c7 { background: #141414; color: #fff; }
.yg-c7::before { background: var(--yellow); } .yg-c7::after { background: var(--green); }
.yg-c7 .yg-kicker { color: var(--yellow); }
/* Motion: things slide in the first time a card comes into view */
.yg-anim .yg-card .yg-in > * { opacity: 0; transform: translateY(26px); transition: opacity .6s ease, transform .6s cubic-bezier(.2,.8,.2,1); }
.yg-anim .yg-card.yg-on .yg-in > * { opacity: 1; transform: none; }
.yg-anim .yg-card .yg-in > .yg-logo { transform: translateY(26px) rotate(-2deg); }
.yg-anim .yg-card.yg-on .yg-in > .yg-logo { transform: rotate(-2deg); }
.yg-anim .yg-on .yg-in > :nth-child(2) { transition-delay: .12s; } .yg-anim .yg-on .yg-in > :nth-child(3) { transition-delay: .24s; }
.yg-anim .yg-on .yg-in > :nth-child(4) { transition-delay: .36s; } .yg-anim .yg-on .yg-in > :nth-child(n+5) { transition-delay: .48s; }
.yg-anim .yg-card::before, .yg-anim .yg-card::after { transform: scale(.6); transition: transform 1.2s cubic-bezier(.2,.8,.2,1); }
.yg-anim .yg-card.yg-on::before, .yg-anim .yg-card.yg-on::after { transform: none; }
.yg-anim .yg-bar { width: 0; transition: width 1s cubic-bezier(.2,.8,.2,1) .5s; }
.yg-anim .yg-on .yg-bar { width: var(--w); }
.yg-anim .yg-col { height: 0; transition: height .9s cubic-bezier(.2,.8,.2,1); }
.yg-anim .yg-on .yg-col { height: var(--h); transition-delay: calc(.45s + var(--i, 0) * 40ms); }
@media (max-width: 600px) {
  .yg-card { min-height: calc(100svh - 150px); padding: 30px 18px; border-radius: 18px; }
  .yg-list li { grid-template-columns: 24px minmax(0, 9em) 1fr auto; font-size: 15px; gap: 8px; }
  .yg-days li { grid-template-columns: 40px 1fr auto; }
  .yg-acts li { grid-template-columns: 24px 1fr auto; }
  .yg-months { height: 140px; gap: 3px; }
}
"""



def when_page(kind: str, upcoming: list, cfg: dict, today: date, *, site_url: str, home_url: str, slug_of) -> str:
    """/tonight/ and /this-weekend/: the gigs for that time, rendered for the build
    day (what search engines see) and re-checked in the browser against the
    visitor's own date, so the page is right even if the last build was yesterday."""
    soon = [e for e in upcoming if e["date"] <= (today + timedelta(days=9)).isoformat()]
    days = [today] if kind == "tonight" else weekend_days(today)
    shown = {d.isoformat() for d in days}
    rows = []
    for e in soon:
        row = linked_row(e, cfg, f"/gigs/{slug_of(e)}/")
        if e["date"] not in shown:
            row = row.replace("<tr ", '<tr hidden ', 1)
        rows.append(row)
    count = sum(1 for e in soon if e["date"] in shown)
    if kind == "tonight":
        h1, path, other = "Gigs in Norwich tonight", "/tonight/", ("/this-weekend/", "This weekend")
        when = long_date(today)
        title = "Gigs in Norwich Tonight: Live Music Tonight | Norwich Gigs"
        description = ("Every gig and live music event in Norwich tonight, updated daily: the Waterfront, "
                       "UEA LCR, Arts Centre, Voodoos, Brickmakers and more, with times and tickets.")
    else:
        h1, path, other = "Gigs in Norwich this weekend", "/this-weekend/", ("/tonight/", "Tonight")
        when = f"{WEEKDAYS[days[0].weekday()]} {ordinal(days[0].day)} to {WEEKDAYS[days[-1].weekday()]} {ordinal(days[-1].day)} {MONTHS[days[-1].month - 1]}"
        title = "Gigs in Norwich This Weekend: Live Music Fri to Sun | Norwich Gigs"
        description = ("Every gig in Norwich this weekend, Friday to Sunday: live music at the Waterfront, "
                       "UEA LCR, Arts Centre, Epic, Voodoos and more, with times, prices and tickets.")
    words = ((("GIGS", "TONIGHT"), ("WHAT'S ON.", "WHERE.", "WHAT TIME.")) if kind == "tonight" else
             (("THIS", "WEEKEND"), ("FRIDAY.", "SATURDAY.", "SUNDAY TOO!")))
    body = f"""{collage_header(h1, words[0], words[1], esc(when), "whenDate")}
<div class="home-card v-lists when-page" data-kind="{kind}">
<div class="quick-filters when-nav">
  <a class="qf-btn" href="/tonight/" aria-pressed="{str(kind == 'tonight').lower()}">Tonight</a>
  <a class="qf-btn" href="/this-weekend/" aria-pressed="{str(kind != 'tonight').lower()}">This weekend</a>
  <a class="qf-btn" href="{esc(home_url)}">All upcoming gigs</a>
</div>
<p class="v-lede when-count" id="whenCount">{count} gig{'s' if count != 1 else ''}</p>
<div class="events-table-container view-detailed"><table class="events-table"><tbody>{''.join(rows)}</tbody></table></div>
<p class="v-none" id="whenNone"{'' if not count else ' hidden'}>Nothing listed {'tonight' if kind == 'tonight' else 'this weekend'} yet.
See <a href="{other[0]}">{other[1].lower()}</a> or <a href="{esc(home_url)}">all upcoming gigs</a>.</p>
</div>
<style>
.when-nav {{ justify-content: center; margin-bottom: 8px; }}
.when-nav a {{ text-decoration: none; }}
.when-count {{ text-align: center; }}
</style>
{CARDS_SCRIPT}
<script>
(function () {{
  // Re-pick the days from the visitor's own date (the page may have been built yesterday).
  var DAYS = {json.dumps(WEEKDAYS)}, MONTHS = {json.dumps(MONTHS)};
  function iso(d) {{ return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); }}
  function ord(n) {{ var s = ['th','st','nd','rd'], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); }}
  var now = new Date(), wd = (now.getDay() + 6) % 7, days = [];
  if ({json.dumps(kind)} === 'tonight') days = [new Date(now)];
  else {{
    var start = new Date(now); if (wd < 4) start.setDate(now.getDate() + (4 - wd));
    var end = new Date(now); end.setDate(now.getDate() + (6 - wd));
    for (var d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) days.push(new Date(d));
  }}
  var want = days.map(iso), n = 0;
  document.querySelectorAll('.when-page tr[data-iso-date]').forEach(function (tr) {{
    var on = want.indexOf(tr.getAttribute('data-iso-date')) !== -1; tr.hidden = !on; if (on) n++;
  }});
  document.querySelectorAll('.when-page tr.month-divider').forEach(function (tr) {{ tr.hidden = true; }});
  var label = function (d) {{ return DAYS[(d.getDay() + 6) % 7] + ' ' + ord(d.getDate()) + ' ' + MONTHS[d.getMonth()]; }};
  document.getElementById('whenDate').textContent = days.length === 1 ? label(days[0]) + ' ' + days[0].getFullYear()
    : label(days[0]) + ' to ' + label(days[days.length - 1]);
  document.getElementById('whenCount').textContent = n + (n === 1 ? ' gig' : ' gigs');
  document.getElementById('whenNone').hidden = n > 0;
}})();
</script>"""
    return page_shell(title=title, description=description, canonical=f"{site_url}{path}", body=body,
                      home_url=home_url, crumbs=False, extra_head=CARDS_LINK,
                      trail=[("Home", home_url), ("Tonight" if kind == "tonight" else "This weekend", None)])



def home_page(cfg: dict, events: list, today: date, *, site_url: str, home_url: str) -> str | None:
    """The home page: search, calendar and gig cards from blogger/page_template.html
    (the same template the Blogger page used), inside the site's header and
    sidebar. Cards open the gig's own page here."""
    built = build_home(today, cfg, events, gig_base="", listen_for=listen_link)
    if not built:
        return None
    body, meta = built
    # The template carries its own font/icon links; the page head already has them.
    body = "\n".join(line for line in body.splitlines()
                     if not (line.strip().startswith(("<link", "<noscript><link"))
                             and (line.strip() in HEAD_LINKS or THIRD_PARTY_FONT_RE.search(line))))
    banner = year_promo_banner()
    if banner:
        body = body.replace('<div class="events-container">', banner + '\n<div class="events-container">', 1)
    return page_shell(title=meta["title"], description=meta["description"], canonical=f"{site_url}/",
                      body=f'<div class="home-card">{body}</div>', og_image=site_url + LOGO,
                      home_url=home_url, crumbs=False, analytics=False,
                      sidebar_top=instagram_widget(instagram_latest.latest_post(
                          cfg.get("INSTAGRAM", {}).get("behold_feed_url", ""))))


def year_promo_banner() -> str:
    """Home page banner for the year round-up (December and January)."""
    if not YEAR_PROMO:
        return ""
    y, path = YEAR_PROMO
    return (f'<a class="ygp" href="{esc(path)}" data-ga="year_banner">'
            f'<span class="ygp-new">New!</span>'
            f'<span class="ygp-words"><span class="ygp-stk ygp-green">Norwich&rsquo;s</span>'
            f'<span class="ygp-stk ygp-ink">{y}</span><span class="ygp-stk ygp-yellow">in gigs!</span></span>'
            f'<span class="ygp-go">The year in numbers <i class="fas fa-arrow-right" aria-hidden="true"></i></span></a>')


def hand_icons_css() -> str:
    """Swap Font Awesome icons for the hand-drawn ones. Each drawing is used as a
    mask over the text colour, so it takes the colour of wherever it sits, just
    like the font icons did."""
    names = sorted(f.stem for f in HAND_ICONS_DIR.glob("*.svg")) if HAND_ICONS_DIR.exists() else []
    if not names:
        return ""
    sel = ",".join(f".fa-{n}::before" for n in names)
    rules = "".join(f'.fa-{n}::before{{-webkit-mask-image:url(/assets/hand-icons/{n}.svg);'
                    f'mask-image:url(/assets/hand-icons/{n}.svg)}}' for n in names)
    return ("\n/* Hand-drawn icons (see HAND_ICONS_DIR in build_gig_pages.py) */\n"
            f'{sel}{{content:"";display:inline-block;width:1.15em;height:1.15em;vertical-align:-0.2em;'
            "background-color:currentColor;-webkit-mask:center/contain no-repeat;mask:center/contain no-repeat}"
            + rules + "\n")


def site_pages(home_url: str, site_url: str, fill: dict | None = None) -> list[tuple[str, str]]:
    """Pages kept in site_pages/ (copied from Blogger by import_blogger_backup.py,
    then edited by hand), each put inside the site's header, menu and sidebar.
    Returns [(address, html)]. A file starts with <!-- title: Page title -->."""
    out = []
    for f in sorted(SITE_PAGES.glob("**/*.html")):
        rel = "/" + f.relative_to(SITE_PAGES).as_posix()
        raw = f.read_text(encoding="utf-8")
        m = re.match(r"\s*<!--\s*title:\s*(.*?)\s*-->", raw)
        title = m.group(1) if m else f.stem.replace("-", " ").title()
        body = raw[m.end():] if m else raw
        d = re.match(r"\s*<!--\s*description:\s*(.*?)\s*-->", body)
        description = d.group(1) if d else f"{title} - Norwich Gigs, live music in Norwich."
        body = body[d.end():] if d else body
        for k, v in (fill or {}).items():      # %%PLACEHOLDERS%% filled at build time
            body = body.replace(f"%%{k}%%", v)
        out.append((rel, page_shell(title=f"{title} | Norwich Gigs",
                                    description=description,
                                    canonical=f"{site_url}{rel}", body=f'<div class="site-page">{body}</div>',
                                    home_url=home_url, crumbs=False,
                                    trail=[("Home", home_url), (SITE_PAGE_CRUMBS.get(rel, title), None)])))
    return out


def redirect_html(target: str, site_url: str, label: str = "Norwich Gigs") -> str:
    """A page that forwards straight to `target` (GitHub Pages can't do real redirects)."""
    full = target if target.startswith("http") else f"{site_url}{target}"
    return f"""<!DOCTYPE html><html lang="en-GB"><head><meta charset="utf-8">
<title>Moved | Norwich Gigs</title><link rel="canonical" href="{esc(full)}">
<meta name="robots" content="noindex"><meta http-equiv="refresh" content="0; url={esc(target)}">
<script>location.replace({json.dumps(target)});</script></head>
<body><p>This page has moved: <a href="{esc(target)}">{esc(label)}</a>.</p></body></html>"""


def kept_gig_pages(today: date, written: set, by_venue: dict, cfg: dict, *, site_url: str,
                   home_url: str, slug_of) -> tuple[int, int, dict]:
    """Gig pages are never deleted. Every address a gig's page has had (recorded
    in the archive as "pages") still works: gigs that have happened keep their
    page (marked as past, not indexed), and older addresses of a renamed gig
    forward to its current page. Returns (past pages, forwards, {slug: updated})."""
    if not ARCHIVE_JSON.exists():
        return 0, 0, {}
    gigs = json.loads(ARCHIVE_JSON.read_text(encoding="utf-8")).get("gigs", [])
    past_pages = forwards = 0
    updated = {}
    for g in gigs:
        pages = g.get("pages") or []
        for p in pages:
            if g.get("updated"):
                updated[p] = g["updated"]
        if not pages:
            continue
        target = next((p for p in reversed(pages) if p in written), None)
        if target is None:
            target = pages[-1]
            if g["date"] < today.isoformat() and not g.get("removed_early"):
                ev = tidy_event_text({k: g.get(k, "") for k in
                                      ("date", "venue", "event_name", "support", "time", "doors", "end",
                                       "price", "age", "description", "url", "image")})
                same_venue = [e for e in by_venue.get(g["venue"], []) if e["date"] >= today.isoformat()][:4]
                page, ics = gig_page(ev, cfg, slug=target, site_url=site_url, home_url=home_url, today=today,
                                     same_venue=same_venue, same_night=[], slug_of=slug_of)
                out = DIST / "gigs" / target
                out.mkdir(parents=True, exist_ok=True)
                (out / "index.html").write_text(page, encoding="utf-8")
                (out / "gig.ics").write_text(ics, encoding="utf-8", newline="")
                written.add(target)
                past_pages += 1
            else:
                # Upcoming date but no longer listed (probably cancelled): send people to the venue.
                venue_url = VENUE_PAGE_URLS.get(g["venue"], "/gigs/")
                write_page(f"/gigs/{target}/", redirect_html(venue_url, site_url, g["venue"]))
                written.add(target)
                forwards += 1
                continue
        for p in pages:
            if p not in written:
                write_page(f"/gigs/{p}/", redirect_html(f"/gigs/{target}/", site_url))
                written.add(p)
                forwards += 1
    return past_pages, forwards, updated


def redirect_pages(site_url: str) -> list[tuple[str, str]]:
    """Old Blogger post addresses (site_pages/redirects.json) forward to their
    new home, so links people saved or shared still work."""
    try:
        redirects = json.loads((SITE_PAGES / "redirects.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    out = []
    for old, new in redirects.items():
        out.append((old, redirect_html(new, site_url)))
    return out


def write_page(address: str, html_text: str) -> None:
    """/p/aboutus.html -> dist/p/aboutus.html; /gigs/ -> dist/gigs/index.html."""
    rel = address.lstrip("/")
    path = DIST / (rel + "index.html" if rel.endswith("/") or not rel else rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_text, encoding="utf-8")


def not_found_page(home_url: str, css_text: str) -> str:
    # Served for any missing address, at any depth, so the CSS is inlined.
    return f"""<!DOCTYPE html><html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Gig not found | Norwich Gigs</title>
<meta name="robots" content="noindex">{HEAD_LINKS}<style>{css_text}</style></head><body>
{header_html(home_url)}
<main class="listing card"><h1>That gig isn't here any more</h1>
<p class="lede">It may have already happened, or its details changed.
<a href="{esc(home_url)}">See all upcoming gigs in Norwich</a>.</p></main></body></html>"""


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", help="override today's date (YYYY-MM-DD), for testing")
    args = ap.parse_args()
    today = (date.fromisoformat(args.today) if args.today else datetime.now(LONDON).date())

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    gp = cfg.get("GIG_PAGES", {})
    site_url = gp.get("site_url", "https://gigs.norwichgigs.com").rstrip("/")
    home_url = "/"   # the whole site is now served from here
    past_days = int(gp.get("past_days", 30))

    global ARTISTS, ARTIST_FIXES, WIKIDATA, YEAR_FOOTER, YEAR_PROMO
    if year_page_years(today) and ARCHIVE_JSON.exists():
        newest = year_page_years(today)[-1]
        YEAR_FOOTER = f' · <a href="{year_page_path(newest)}">{newest} in gigs</a>'
        if today.month in (12, 1):
            YEAR_PROMO = (newest, year_page_path(newest))
    if artist_links.ARTISTS_JSON.exists():
        ARTISTS = json.loads(artist_links.ARTISTS_JSON.read_text(encoding="utf-8"))
    if wikidata_info.WIKIDATA_JSON.exists():
        WIKIDATA = json.loads(wikidata_info.WIKIDATA_JSON.read_text(encoding="utf-8"))
    if artist_links.OVERRIDES_JSON.exists():
        ARTIST_FIXES = {k: v for k, v in json.loads(artist_links.OVERRIDES_JSON.read_text(encoding="utf-8")).items()
                        if not k.startswith("_")}

    events = json.loads(EVENTS_JSON.read_text(encoding="utf-8"))
    use_placeholders(cfg, site_url, {e.get("venue", "") for e in events})
    global VENUE_PHOTOS
    VENUE_PHOTOS = find_venue_photos(cfg, site_url)
    for e in events:
        tidy_event_text(e)       # "£12–£14" -> "£12-£14", "Band – Tour" -> "Band - Tour"
    events = [e for e in events if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.get("date", ""))]
    events.sort(key=lambda e: (e["date"], e.get("venue", ""), e.get("event_name", "")))
    slugs = assign_gig_slugs(events)

    def slug_of(e):
        return slugs[gig_key(e)]

    oldest = (today - timedelta(days=past_days)).isoformat()
    shown = [e for e in events if e["date"] >= oldest]
    upcoming = [e for e in shown if e["date"] >= today.isoformat()]
    if not upcoming:
        print("No upcoming gigs in the JSON - refusing to build an empty site.", file=sys.stderr)
        return 1

    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "assets").mkdir(parents=True)
    global PAGE_CSS
    css_text = ((FONTS_CSS.read_text(encoding="utf-8") if FONTS_CSS.exists() else "")
                + CSS.read_text(encoding="utf-8") + hand_icons_css())
    (DIST / "assets" / "style.css").write_text(css_text, encoding="utf-8")
    PAGE_CSS = css_text
    if FONTS_DIR.exists():
        shutil.copytree(FONTS_DIR, DIST / "assets" / "fonts", dirs_exist_ok=True)
    if HAND_ICONS_DIR.exists():
        shutil.copytree(HAND_ICONS_DIR, DIST / "assets" / "hand-icons", dirs_exist_ok=True)
    if VENUE_PHOTOS_DIR.exists():
        publish_images(VENUE_PHOTOS_DIR, DIST / "assets" / "venues", VENUE_PHOTO_SIZE)
    if PLACEHOLDERS_DIR.exists():
        publish_images(PLACEHOLDERS_DIR, DIST / "assets" / "placeholders", PLACEHOLDER_SIZE)
    # Site icons (browser tabs, Google results, phone home screens) go at the site root.
    for asset in (HERE / "assets").glob("norwichgigs-logo*"):
        shutil.copyfile(asset, DIST / "assets" / asset.name)
    for icon in (HERE / "icons").glob("*"):
        shutil.copyfile(icon, DIST / icon.name)

    by_venue: dict[str, list] = {}
    by_date: dict[str, list] = {}
    for e in upcoming:
        by_venue.setdefault(e.get("venue", ""), []).append(e)
        by_date.setdefault(e["date"], []).append(e)

    # The archive and the venue pages are planned first, so gig pages can link to them.
    gig_page_of = {gig_key(e): f"/gigs/{slug_of(e)}/" for e in shown}
    arch_rows, arch_stats = archive_data(today, gig_page_of, cfg)
    venues = plan_venues(cfg, upcoming, arch_stats.get("venues", {}))
    VENUE_PAGE_URLS.clear()
    for v in venues:
        for n in v["data_names"]:
            VENUE_PAGE_URLS[n] = v["url"]

    home = home_page(cfg, events, today, site_url=site_url, home_url=home_url)
    if not home:
        print("Home page has no gigs - refusing to build.", file=sys.stderr)
        return 1
    (DIST / "index.html").write_text(home, encoding="utf-8")
    (DIST / "gigs").mkdir(parents=True, exist_ok=True)
    (DIST / "gigs" / "index.html").write_text(
        index_page(upcoming, cfg, site_url=site_url, home_url=home_url, slug_of=slug_of, today=today),
        encoding="utf-8")
    # The home page's own card / search styles (inside its body), saved once and
    # shared by the gig, venue and archive pages.
    cards_css = "\n".join(re.findall(r"<style>(.*?)</style>", home.split("<body", 1)[-1], re.S))
    (DIST / "assets").mkdir(parents=True, exist_ok=True)
    (DIST / "assets" / "cards.css").write_text(cards_css, encoding="utf-8")
    home_css = CARDS_LINK
    for ev in shown:
        slug = slug_of(ev)
        same_venue = [e for e in by_venue.get(ev.get("venue", ""), []) if e is not ev
                      and e["date"] >= ev["date"]][:4]
        if len(same_venue) < 4:   # past gig, or near the end of the listings
            same_venue += [e for e in by_venue.get(ev.get("venue", ""), [])
                           if e is not ev and e not in same_venue][:4 - len(same_venue)]
        same_night = [e for e in by_date.get(ev["date"], []) if e is not ev][:6]
        page, ics = gig_page(ev, cfg, slug=slug, site_url=site_url, home_url=home_url, today=today,
                             same_venue=same_venue, same_night=same_night, slug_of=slug_of)
        out = DIST / "gigs" / slug
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(page, encoding="utf-8")
        (out / "gig.ics").write_text(ics, encoding="utf-8", newline="")

    written = {slug_of(ev) for ev in shown}
    kept_past, kept_forwards, page_updated = kept_gig_pages(
        today, written, by_venue, cfg, site_url=site_url, home_url=home_url, slug_of=slug_of)

    if arch_rows:
        (DIST / "archive").mkdir(parents=True, exist_ok=True)
        (DIST / "archive" / "gigs.json").write_text(
            json.dumps({"updated": today.isoformat(),
                        "fields": ["date", "venue", "name", "support", "price", "page", "poster"],
                        "gigs": arch_rows}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        (DIST / "archive" / "index.html").write_text(
            archive_page(arch_stats, cfg, home_css, site_url=site_url, home_url=home_url,
                         data_url="/archive/gigs.json"),
            encoding="utf-8")
    year_urls = []
    for year in year_page_years(today):
        st = year_stats(year, today, cfg)
        if st:
            write_page(year_page_path(year), year_page(st, site_url=site_url, home_url=home_url))
            year_urls.append((f"{site_url}{year_page_path(year)}", today.isoformat() if year == today.year else None))
    for kind, path in (("tonight", "/tonight/"), ("weekend", "/this-weekend/")):
        write_page(path, when_page(kind, upcoming, cfg, today, site_url=site_url, home_url=home_url,
                                   slug_of=slug_of))
    for v in venues:
        names = v["data_names"]
        v_upcoming = sorted((e for e in upcoming if e.get("venue", "") in names), key=lambda e: e["date"])
        v_past = [r for r in arch_rows if r[1] in names]
        archive_name = max(names, key=lambda n: arch_stats["venues"].get(n, 0)) if names else v["name"]
        write_page(v["url"], venue_page(v, v_upcoming, v_past, cfg, site_url=site_url, home_url=home_url,
                                        slug_of=slug_of, archive_name=archive_name, home_css=home_css,
                                        today=today))
    extra_pages = [(a, link_venue_cards(p, venues) if a == VENUES_PAGE else p)
                   for a, p in site_pages(home_url, site_url, fill={
                       # Live numbers and settings for the Advertise page.
                       "GIGS_LISTED": f"{(len(arch_rows) + len(upcoming)) // 100 * 100:,}+",
                       "VENUES_COVERED": f"{len(venues)}",
                       "WEB3FORMS_KEY": str(gp.get("web3forms_key", "")),
                   })]
    for address, page in extra_pages + redirect_pages(site_url):
        write_page(address, page)
    (DIST / "404.html").write_text(not_found_page(home_url, css_text), encoding="utf-8")
    # Calendar files (gig.ics) are for people, not search results.
    (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /*.ics$\nSitemap: {site_url}/sitemap.xml\n",
                                     encoding="utf-8")
    # "Last modified" dates: pages that change daily say today; a gig page says
    # when its details last changed; a venue page, when its newest change was;
    # the hand-made pages give none (Google then judges for itself).
    t = today.isoformat()
    gig_mod = {slug_of(e): page_updated.get(slug_of(e), t) for e in upcoming}
    venue_mod = {}
    for e in upcoming:
        u = VENUE_PAGE_URLS.get(e.get("venue", ""))
        if u:
            venue_mod[u] = max(venue_mod.get(u, ""), gig_mod[slug_of(e)])
    urls = ([(f"{site_url}/", t), (f"{site_url}/gigs/", t)] + ([(f"{site_url}/archive/", t)] if arch_rows else [])
            + [(f"{site_url}/tonight/", t), (f"{site_url}/this-weekend/", t)]
            + year_urls
            + [(f"{site_url}{v['url']}", venue_mod.get(v["url"])) for v in venues]
            + [(f"{site_url}{a}", None) for a, _ in extra_pages]
            + [(f"{site_url}/gigs/{slug_of(e)}/", gig_mod[slug_of(e)]) for e in upcoming])
    sitemap = "".join(f"<url><loc>{esc(u)}</loc>" + (f"<lastmod>{m}</lastmod>" if m else "") + "</url>"
                      for u, m in urls)
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{sitemap}</urlset>\n', encoding="utf-8")
    (DIST / ".nojekyll").write_text("", encoding="utf-8")

    with_details = sum(1 for e in upcoming if e.get("time") or e.get("doors") or e.get("description"))
    print(f"Old gig pages kept: {kept_past} past gig page(s), {kept_forwards} old address(es) forwarded")
    print(f"Venue pages: {len(venues)} ({sum(1 for v in venues if v['card'])} from the Venues page cards)")
    print(f"Archive page: {len(arch_rows)} past gigs ({arch_stats.get('filtered', 0)} left out by the keyword filter)")
    print(f"Built the home page, the gig list, {len(extra_pages)} other page(s) and {len(shown)} gig page(s) ({len(upcoming)} upcoming, {len(shown) - len(upcoming)} recent past; "
          f"{with_details} upcoming with extra details) -> {DIST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
