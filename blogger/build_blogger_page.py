#!/usr/bin/env python3
"""
Builds the Norwich Gigs home page as plain HTML so the gig list is in the page
source (crawlable without JavaScript), then writes it to blogger/dist/.

Inputs : scraped_data/norwich_gigs.json, blogger/page_template.html,
         blogger/site_config.json (venue links / logos / names / month banners)
Outputs: blogger/dist/page_body.html  - paste/push this as the Blogger page body
         blogger/dist/page_meta.json  - title + description for the page

Usage:  python3 blogger/build_blogger_page.py [--today YYYY-MM-DD]
(run from the repo root; the workflow does this after csv_to_json.py)

The page body deliberately contains NO <html>/<head>/<title>/<meta>/<link
rel=canonical> - Google ignores those inside <body>. Set the title via the
Blogger page title (publish_to_blogger.py does this) and the description in
Blogger's settings (see blogger/README.md).
"""
import argparse
import html
import json
import re
import sys
import unicodedata
from urllib.parse import quote
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EVENTS_JSON = ROOT / "scraped_data" / "norwich_gigs.json"
TEMPLATE = HERE / "page_template.html"
CONFIG = HERE / "site_config.json"
DIST = HERE / "dist"

JSONLD_DAYS = 60   # how far ahead gigs are published as Event markup
SITE = "https://www.norwichgigs.com/"
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "June", "July", "Aug",
                "Sept", "Oct", "Nov", "Dec"]
DESCRIPTION = ("Norwich's free gig guide: every live music gig in Norwich tonight, this "
               "weekend and all month at the Waterfront, LCR, Arts Centre and more.")

# Venue pages that are "generic" listings; for these the old browser script
# guessed the specific event URL from the event name. Ported 1:1.
GENERIC_URLS = {
    "https://www.ueaticketbookings.co.uk/uea-lcr/",
    "https://www.ueaticketbookings.co.uk/adrian-flux-waterfront/",
    "https://www.voodoodaddysshowroom.co.uk/events/",
    "https://norwichartscentre.co.uk/event/category/music/",
    "https://www.deadwaxnorwich.pub/whats-on",
    "https://www.gonzostworoom.com/event/",
    "https://epic-tv.com/events",
}


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def ordinal(n: int) -> str:
    if 11 <= n <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def event_slug(name: str, venue: str) -> str:
    s = name.lower().strip()
    s = re.sub(r"^[^\w\s]+", "", s).strip()
    s = re.sub(r"\(x\)\s*$", "", s, flags=re.I).strip()

    def dash(x, keep=r"a-z0-9\s\-"):
        x = re.sub(rf"[^{keep}]", "", x)
        x = re.sub(r"\s+", " ", x).strip().replace(" ", "-")
        return re.sub(r"-+", "-", x)

    if venue in ("Waterfront", "LCR"):
        s = s.replace("'", "")
        return dash(s, r"a-z0-9\s\-").rstrip("-")
    if venue == "Voodoos":
        s = re.split(r"\s+\+\s+", s)[0].strip()
        s = re.sub(r"[^a-z0-9\s&\-]", "", s)
        s = re.sub(r"\s*&\s*", "-", s)
        s = re.sub(r"\s+", " ", s).strip().replace(" ", "-")
        return re.sub(r"-+", "-", s).rstrip("-")
    if venue == "Dead Wax":
        s = re.sub(r"[^a-z0-9\s+\-]", "", s)
        s = re.sub(r"[\s+]+", "-", s)
        return re.sub(r"-+", "-", s).strip("-")
    if venue in ("Arts Centre", "Gonzos", "Epic"):
        return dash(s).strip("-")
    return s


def _slug_part(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(text) > max_len:
        text = text[:max_len].rsplit("-", 1)[0]
    return text


def assign_gig_slugs(events: list[dict]) -> dict:
    """Web address slug for every gig: "2026-11-26-parker-barrow-waterfront".
    Keyed by gig_key(ev). Used by both the home page and the gig pages, so the
    links always match. Two gigs that would clash get -2, -3 on the end."""
    slugs, used = {}, set()
    for ev in sorted(events, key=lambda e: (e.get("date", ""), e.get("venue", ""),
                                            e.get("event_name", ""), e.get("url", ""))):
        name, _, _ = clean_name(ev.get("event_name", ""))
        base = "-".join(p for p in (ev.get("date", ""), _slug_part(name) or "gig",
                                    _slug_part(ev.get("venue", ""), 30)) if p)
        slug, n = base, 2
        while slug in used:
            slug, n = f"{base}-{n}", n + 1
        used.add(slug)
        slugs[gig_key(ev)] = slug
    return slugs


def gig_key(ev: dict) -> tuple:
    return (ev.get("date", ""), ev.get("venue", ""), ev.get("event_name", ""), ev.get("url", ""))


def poster_url(src: str, size: int, fit: str = "cover") -> str:
    """A small square copy of a venue's poster, made by wsrv.nl (a free image
    resize/cache service), instead of the full-size original - some venues'
    posters are 2500px / 6 MB. The page falls back to the original URL if the
    resized one fails (see data-orig in the templates)."""
    if not src or not src.startswith("http"):
        return src
    if "norwichgigs.com/assets/" in src and src.endswith(".webp"):
        return src          # our own pictures, already made small by the site build
    return (f"https://wsrv.nl/?url={quote(src, safe='')}&w={size}&h={size}"
            f"&fit={fit}" + ("&a=attention" if fit == "cover" else "") + "&output=webp&q=70")


def blogger_img(src: str, width: int) -> str:
    """Blogger-hosted images can be asked for at any width, as WebP (/s1400/ -> /s700-rw/)."""
    return re.sub(r"/s\d{3,4}(-rw)?/", f"/s{width}-rw/", src or "")


# Sites the site never links to (their links are swapped for the venue's own page).
BANNED_HOSTS = ("norfolkgigguide.com",)


def own_link(ev: dict) -> str:
    """The gig's own link from the scraper, unless it's from a banned site."""
    url = (ev.get("url") or "").strip()
    return "" if not url.startswith("http") or any(h in url for h in BANNED_HOSTS) else url


def tracked(url: str, campaign: str = "gig_listing") -> str:
    """Add tracking tags to a link out, so venues and ticket sites can see in
    their own reports which visits (and ticket sales) came from Norwich Gigs."""
    if not url.startswith("http") or "norwichgigs.com" in url:
        return url
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    p = urlsplit(url)
    q = parse_qsl(p.query, keep_blank_values=True)
    if any(k.startswith("utm_") for k, _ in q):
        return url
    q += [("utm_source", "norwichgigs"), ("utm_medium", "referral"), ("utm_campaign", campaign)]
    return urlunsplit(p._replace(query=urlencode(q)))


def ticket_url(ev: dict, cfg: dict) -> str:
    """Where "Get tickets" goes: the gig's own page when the scraper found one,
    otherwise the venue's listings page (or a link worked out from the gig's name)."""
    venue = ev.get("venue", "")
    own = own_link(ev)
    listing = {u.rstrip("/") for u in GENERIC_URLS} | {u.rstrip("/") for u in cfg["VENUE_LINKS"].values()}
    if own and own.rstrip("/") not in listing:
        return own
    url = cfg["VENUE_LINKS"].get(venue) or own or "#"
    if url.rstrip("/") + "/" not in {u.rstrip("/") + "/" for u in GENERIC_URLS}:
        return url
    slug = event_slug(ev.get("event_name", ""), venue)
    patterns = {
        "Waterfront": "https://www.ueaticketbookings.co.uk/event/{}/",
        "LCR": "https://www.ueaticketbookings.co.uk/event/{}/",
        "Voodoos": "https://www.voodoodaddysshowroom.co.uk/event/{}/",
        "Arts Centre": "https://norwichartscentre.co.uk/event/{}/",
        "Dead Wax": "https://www.deadwaxnorwich.pub/whats-on/{}",
        "Gonzos": "https://www.gonzostworoom.com/event/{}/",
        "Epic": "https://epic-tv.com/events/event/{}",
    }
    return patterns[venue].format(slug) if venue in patterns and slug else url


def clean_name(raw: str):
    """-> (display name, soundcloud url or None, suppress_spotify flag)."""
    name = tidy_dashes(raw.strip())
    m = re.search(r"\(SC:(https?://[^)]+)\)\s*$", name, re.I)
    if m:
        return name[:m.start()].strip(), m.group(1), True
    if re.search(r"\(X\)\s*$", name, re.I):
        return re.sub(r"\(X\)\s*$", "", name, flags=re.I).strip(), None, True
    return name, None, False


# Services for the "listen" icon next to an act's name, best first, with the
# icon colour used on the home page.
LISTEN_ICONS = {"spotify": ("Spotify", "fab fa-spotify"), "bandcamp": ("Bandcamp", "fab fa-bandcamp"),
                "soundcloud": ("SoundCloud", "fab fa-soundcloud"), "applemusic": ("Apple Music", "fab fa-apple"),
                "youtube": ("YouTube", "fab fa-youtube")}


def listen_icon(kind: str, url: str, act: str) -> str:
    label, icon = LISTEN_ICONS[kind]
    return (f'<a href="{esc(url)}" class="listen-link {kind}-link" target="_blank" rel="noopener" '
            f'data-service="{kind}" title="Listen to {esc(act)} on {label}" '
            f'aria-label="Listen to {esc(act)} on {label}"><i class="{icon}" aria-hidden="true"></i></a>')


def with_icon(name: str, icon: str) -> str:
    """The event name with the icon after the headliner ("A + B" -> "A [icon] + B")."""
    m = re.search(r"\s*(?:\+|\bwith\b)", name, re.I)
    if not m:
        return f"{esc(name)} {icon}"
    return f"{esc(name[:m.start()])} {icon}{esc(name[m.start():])}"


def row_html(ev: dict, cfg: dict, gig_page: str = "", listen: tuple | None = None) -> str:
    """listen = (service, url, act) for a real page of the headliner's music
    (from MusicBrainz/Wikidata); no icon is shown without one."""
    y, m, d = (int(x) for x in ev["date"].split("-"))
    venue = ev.get("venue", "")
    name, sc_url, no_spotify = clean_name(ev.get("event_name", ""))
    price = (ev.get("price") or "").strip()
    price_cell = (f'<td class="price-cell">{esc(price)}</td>' if price
                  else '<td class="price-cell price-unknown">Check website</td>')
    logo = cfg["VENUE_LOGOS"].get(venue, "")
    if ev.get("image"):
        poster = (f'<td class="poster-cell"><img class="event-poster" src="{esc(poster_url(ev["image"], 288))}" '
                  f'data-orig="{esc(ev["image"])}" alt="{esc(name)} poster" loading="lazy" width="96" height="96"></td>')
    elif logo:
        poster = (f'<td class="poster-cell"><img class="event-poster is-logo" data-fallback="logo" '
                  f'src="{esc(poster_url(logo, 288, "inside"))}" data-orig="{esc(logo)}" alt="{esc(venue)} logo" '
                  f'loading="lazy" width="96" height="96"></td>')
    else:
        poster = '<td class="poster-cell"><i class="fas fa-music"></i></td>'
    sc = (f' <a href="{esc(sc_url)}" class="soundcloud-link listen-link" target="_blank" data-service="soundcloud" '
          f'title="Listen on SoundCloud"><i class="fab fa-soundcloud"></i></a>') if sc_url else ""
    if sc_url or no_spotify or not listen:
        name_html = f"{esc(name)}{sc}"
    else:
        name_html = with_icon(name, listen_icon(*listen))
    flag = ' data-no-spotify="1"' if no_spotify else ""
    if gig_page:
        flag += f' data-gig-page="{esc(gig_page)}"'
    return (
        f'<tr data-iso-date="{esc(ev["date"])}"{flag}>'
        f'{poster}'
        f'<td class="date-cell">{ordinal(d)} {MONTHS_SHORT[m - 1]}</td>'
        f'<td class="venue-cell">{esc(venue)}</td>'
        f'<td class="event-cell">{name_html}</td>'
        f'{price_cell}'
        f'<td class="actions-cell"><div class="row-actions"><a href="{esc(tracked(ticket_url(ev, cfg)))}" '
        f'class="ticket-btn" aria-label="Get Tickets" title="Get tickets"><i class="fas fa-ticket-alt">'
        f'</i></a><button type="button" class="calendar-btn" aria-label="Add to calendar" '
        f'title="Add to calendar"><i class="fas fa-calendar-plus"></i></button></div></td></tr>'
    )


def divider_html(y: int, m: int, today: date, cfg: dict) -> str:
    if (y, m) == (today.year, today.month):  # no banner for the current month
        return ('<tr class="month-divider" data-suppress-banner="true" style="display:none;">'
                '<td colspan="6"></td></tr>')
    img = (cfg["MONTH_DIVIDER_IMAGES"].get(str(m)) or "").strip()
    if img:
        img = blogger_img(img, 700)
        return ('<tr class="month-divider"><td colspan="6" style="padding:0;background:transparent;'
                'border-radius:15px;overflow:hidden;"><img src="%s" alt="%s %d" width="1400" height="300" style="display:block;'
                'width:100%%;height:auto;border-radius:15px;" loading="lazy"></td></tr>'
                % (esc(img), MONTHS[m - 1], y))
    return f'<tr class="month-divider"><td colspan="6">{MONTHS_SHORT[m - 1]} {y}</td></tr>'


def month_banner(today: date, cfg: dict) -> str:
    """The big banner at the top of the home page: this month's image from
    MONTH_DIVIDER_IMAGES, so it changes by itself on the 1st of each month."""
    src = (cfg["MONTH_DIVIDER_IMAGES"].get(str(today.month)) or "").strip()
    if not src:
        return ""
    srcset = ", ".join(f"{blogger_img(src, w)} {w}w" for w in (700, 1000, 1400))
    return (f'<img src="{esc(blogger_img(src, 700))}" srcset="{esc(srcset)}" '
            f'sizes="(max-width: 720px) 100vw, 680px" '
            f'alt="Norwich Gigs: live music in Norwich, {MONTHS[today.month - 1]} {today.year}" '
            f'class="month-image" width="1400" height="300" fetchpriority="high">')


def offer(ev: dict, url: str):
    price = (ev.get("price") or "").strip()
    if not price:
        return None
    sold_out = re.search(r"sold\s*out", price + " " + ev.get("event_name", ""), re.I)
    availability = "https://schema.org/" + ("SoldOut" if sold_out else "InStock")
    base = {"@type": "Offer", "priceCurrency": "GBP", "url": url, "availability": availability}
    if price.lower() == "free":
        return {**base, "price": "0"}
    nums = re.findall(r"\d+(?:\.\d+)?", price.replace(",", ""))
    if "£" not in price or not nums:
        return None
    if len(nums) == 1:
        return {**base, "price": nums[0]}
    return {"@type": "AggregateOffer", "priceCurrency": "GBP", "url": url, "availability": availability,
            "lowPrice": min(nums, key=float), "highPrice": max(nums, key=float)}


def music_event(ev: dict, cfg: dict) -> dict:
    name, _, _ = clean_name(ev.get("event_name", ""))
    venue = ev.get("venue", "")
    url = ticket_url(ev, cfg)
    item = {
        "@type": "MusicEvent",
        "name": name,
        "startDate": ev["date"],
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "location": {
            "@type": "Place",
            "name": cfg["VENUE_NAMES"].get(venue, venue),
            "address": {"@type": "PostalAddress", "addressLocality": "Norwich",
                        "addressRegion": "Norfolk", "addressCountry": "GB"},
        },
    }
    if url != "#":
        item["url"] = url
    if ev.get("image"):
        item["image"] = ev["image"]
    o = offer(ev, url)
    if o:
        item["offers"] = o
    return item


def tidy_dashes(text):
    """Long dashes in venues' own wording become plain hyphens:
    "Moving Pictures – A Tribute To Rush" -> "Moving Pictures - A Tribute To Rush"."""
    if isinstance(text, list):
        return [tidy_dashes(t) for t in text]
    if not isinstance(text, str):
        return text
    return re.sub(r"[–—]", "-", re.sub(r"\s+[–—]\s+", " - ", text))


def tidy_event_text(e: dict) -> dict:
    """Prices, descriptions and support acts without long dashes (names are
    tidied by clean_name)."""
    if e.get("price"):
        e["price"] = no_long_dash(e["price"])
    for k in ("description", "support"):
        if e.get(k):
            e[k] = tidy_dashes(e[k])
    return e


def no_long_dash(text: str) -> str:
    """Price ranges with a plain hyphen: "£12–£14" -> "£12-£14"."""
    return re.sub(r"\s*[–—]\s*", "-", text or "")


def load_events() -> list[dict]:
    events = json.loads(EVENTS_JSON.read_text(encoding="utf-8"))
    for e in events:
        tidy_event_text(e)
    events = [e for e in events if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.get("date", ""))]
    events.sort(key=lambda e: e["date"])
    return events


def build_home(today: date, cfg: dict, events: list[dict], gig_base: str | None = None, listen_for=None):
    """The home page body (search, calendar, gig cards) from page_template.html.
    gig_base: where gig pages live ("" = this site, "https://..." = elsewhere,
    None = cards link straight to tickets). listen_for(ev) -> (service, url, act)
    or None gives each card its listen icon. Returns (html, meta), or None if
    there are no events."""
    upcoming = [e for e in events if e["date"] >= today.isoformat()]
    shown = upcoming or events  # same fallback as the page script: all past -> show all
    if not shown:
        return None
    slugs = assign_gig_slugs(events) if gig_base is not None else {}

    rows, last = [], None
    for ev in shown:
        y, m, _ = (int(x) for x in ev["date"].split("-"))
        if (y, m) != last:
            rows.append(divider_html(y, m, today, cfg))
            last = (y, m)
        gig_page = f"{gig_base}/gigs/{slugs[gig_key(ev)]}/" if gig_base is not None else ""
        rows.append(row_html(ev, cfg, gig_page, listen=listen_for(ev) if listen_for else None))

    # Structured data: next 60 days only (keeps the page small), and skip
    # postponed/cancelled gigs, whose listed date would be wrong.
    horizon = date.fromordinal(today.toordinal() + JSONLD_DAYS).isoformat()
    ld_events = [e for e in shown if e["date"] <= horizon
                 and not re.search(r"postponed|cancel+ed|rescheduled", e.get("event_name", ""), re.I)]
    if gig_base is not None:
        # Each gig has its own page with full event details, so the list page just
        # points to them (Google prefers event markup on the event's own page, and
        # repeating a thin copy here showed every gig twice).
        site = gig_base or SITE.rstrip("/")
        graph = [{"@type": "ItemList", "name": "Upcoming gigs in Norwich",
                  "itemListElement": [{"@type": "ListItem", "position": i + 1,
                                       "url": f"{site}/gigs/{slugs[gig_key(e)]}/"}
                                      for i, e in enumerate(ld_events)]}]
    else:
        graph = [music_event(e, cfg) for e in ld_events]
    jsonld = json.dumps({"@context": "https://schema.org", "@graph": graph},
                        ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    label = f"{MONTHS[today.month - 1]} {today.year}"
    banner = month_banner(today, cfg)
    venues = {e.get("venue", "") for e in shown}

    def js_json(d):
        return json.dumps(d, ensure_ascii=False, indent=4).replace("</", "<\\/")

    out = TEMPLATE.read_text(encoding="utf-8")
    for key, val in {
        "%%MONTH_LABEL%%": label,
        "%%MONTH_BANNER%%": banner,
        "%%EVENT_COUNT%%": str(len(shown)),
        "%%VENUE_COUNT%%": str(len(venues)),
        "%%ROWS%%": "\n".join(rows),
        "%%EVENTS_JSONLD%%": f'<script type="application/ld+json" id="eventsJsonLd">{jsonld}</script>',
        "%%VENUE_LOGOS_JSON%%": js_json(cfg["VENUE_LOGOS"]),
        "%%VENUE_NAMES_JSON%%": js_json(cfg["VENUE_NAMES"]),
    }.items():
        out = out.replace(key, val)
    assert "%%" not in out, "unreplaced placeholder"

    meta = {"title": "Norwich Gigs | Gig Guide & Live Music in Norwich",
            "description": DESCRIPTION, "canonical": SITE,
            "events": len(shown), "venues": len(venues), "jsonld_events": len(ld_events),
            "built_for": today.isoformat()}
    return out, meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", help="override today's date (YYYY-MM-DD), for testing")
    args = ap.parse_args()
    today = (date.fromisoformat(args.today) if args.today
             else datetime.now(ZoneInfo("Europe/London")).date())

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    # Gig pages (gig_pages/build_gig_pages.py): when switched on in
    # site_config.json, clicking a card opens the gig's own page.
    gp = cfg.get("GIG_PAGES", {})
    gig_base = gp.get("site_url", "").rstrip("/") if gp.get("link_from_home") else None
    built = build_home(today, cfg, load_events(), gig_base)
    if not built:
        print("No events in JSON - refusing to build an empty page.", file=sys.stderr)
        return 1
    out, meta = built
    DIST.mkdir(exist_ok=True)
    (DIST / "page_body.html").write_text(out, encoding="utf-8")
    (DIST / "page_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Built {meta['events']} events across {meta['venues']} venues "
          f"({len(out) / 1024:.0f} KB) -> {DIST / 'page_body.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
