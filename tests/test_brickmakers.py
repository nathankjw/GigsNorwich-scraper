import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scrape_headless as sh  # noqa: E402

URL = "https://brickmakersnorwich.co.uk/home/brickmakers/brickmakers-gigs/"


def block(img, *paras):
    ps = "\n\n".join(f'<p class="wp-block-paragraph">{p}</p>' for p in paras)
    return (f'<div class="wp-block-media-text alignwide is-stacked-on-mobile"><figure class="wp-block-media-text__media">'
            f'<img data-orig-file="https://brickmakersdotuk.wordpress.com/wp-content/uploads/{img}" '
            f'src="https://brickmakersdotuk.wordpress.com/wp-content/uploads/{img}?w=720" class="wp-image-1 size-full" /></figure>'
            f'<div class="wp-block-media-text__content">\n{ps}\n</div></div>')


PAGE = "\n".join([
    '<p class="wp-block-paragraph">For More Info On Our Non Music Events Check out this page '
    '<a href="https://brickmakersnorwich.co.uk/brickmakers-news-events-and-competitions/"><strong>HERE!</strong></a></p>',
    '<h2 class="wp-block-heading has-text-align-center"><strong>DECEMBER 2026</strong>:</h2>',
    block("2024/01/new-open-mic-1.jpg",
          "<strong>Thursday 10th December:<br>Open Mic with Peter T</strong><br><strong>7:30pm</strong>",
          "Our Open Mic is on the Second and Last Thursday of the month", "<strong>FREE ENTRY</strong>"),
    block("2025/05/decades-apart-plain.jpg",
          "<strong>Friday 11th December:</strong>", "<strong>Decades Apart </strong>", "<strong>9pm </strong>",
          "4 piece rock from decades apart at the brickmakers. ", "<strong>Free Entry </strong>"),
    block("2026/12/quiz.jpeg", "<strong>Wednesday 23rd December: </strong><br><strong>Brickmakers Big Quiz</strong>",
          "<strong>8pm</strong>", "£2 Per Person"),
    block("2026/10/roxoff.jpg",
          "<strong>Saturday 19th December: </strong><br><strong>Searchlight Promotions Presents &#8211; ROXOFF CHRISTMAS</strong>",
          "<strong>5pm</strong>", "BLACK LAKES",
          '<strong><a href="https://l.facebook.com/l.php?u=https%3A%2F%2Fwegottickets.com%2Fevent%2F679859%3Ffbclid%3DIwZXh0'
          '&amp;h=AUC10">TICKETS HERE </a></strong>'),
    block("2026/12/punk.jpeg",
          "<strong>Sunday 20th December: </strong><br><strong>The 3rd Annual PUNK ROCK XMAS</strong>", "8pm ",
          '<strong><a href="https://www.eventbrite.com/e/3rd-annual-punk-rock-xmas-sing-along-tickets-2004898090158'
          '?fbclid=IwY2&amp;aff=efbevent">TICKETS HERE</a></strong>'),
    block("2026/08/bd.jpeg",
          "<strong>Thursday 24th December: </strong><br><strong>BEAUTIFUL DANGEROUS &#8211; Christmas Eve @ The Brickmakers </strong>",
          "<strong>8pm</strong>", "<strong>FREE ENTERY </strong>"),
    '<h2 class="wp-block-heading"><strong>JANUARY 2027</strong>:</h2>',
    block("2024/05/nr-ska.jpg", "<strong>Saturday 2nd January:</strong>", "<strong>NR SKA</strong>",
          "<strong>8pm</strong>", "Entry £5"),
    block("2026/12/bingo.jpeg", "<strong>Sunday 17th January:</strong><br><strong>Brickmakers Music Bingo</strong>"),
    # From January 2027 the page writes the year in the date line too.
    block("2026/12/nbs.jpeg", "<strong>Sunday 3rd January 2027:</strong><br><strong>The Norfolk Blues Society</strong>",
          "<strong>3pm</strong>", "<strong>FREE ENTRY</strong>"),
    block("2026/12/ransom.jpeg", "<strong>Saturday 9th January 2027:</strong><br>Ransom For A Deadman",
          "<strong>9pm</strong>"),
    block("2026/12/cotd.jpeg", "<strong>Friday 30th April 2027:</strong><br><strong>CHILDREN OF THE DAMNED &#8211; "
          "Iron Maiden Tribute</strong><strong>1pm</strong>"),
    block("2026/12/abba.jpeg", "<strong>Friday 17th September 2027: ABBAGEDDON &#8211; ABBA Metal Tribute</strong>"),
])


class BrickmakersYearInDateTests(unittest.TestCase):
    def test_year_in_the_date_line_is_not_the_title(self):
        by = {e["event_name"]: e for e in sh.parse_brickmakers_gigs(PAGE, date(2026, 12, 30), URL)}
        self.assertNotIn("2027", by)
        self.assertEqual(by["The Norfolk Blues Society"]["date"], "2027-01-03")
        self.assertEqual(by["Ransom For A Deadman"]["date"], "2027-01-09")
        self.assertEqual(by["CHILDREN OF THE DAMNED – Iron Maiden Tribute"]["date"], "2027-04-30")
        self.assertEqual(by["ABBAGEDDON – ABBA Metal Tribute"]["date"], "2027-09-17")


class BrickmakersTests(unittest.TestCase):
    def setUp(self):
        self.ev = sh.parse_brickmakers_gigs(PAGE, date(2026, 12, 18), URL)
        self.by = {e["event_name"]: e for e in self.ev}

    def test_reads_both_layouts(self):
        self.assertIn("Open Mic with Peter T", self.by)      # date and act in one paragraph
        self.assertIn("Decades Apart", self.by)             # date and act in separate paragraphs
        self.assertEqual(self.by["Decades Apart"]["date"], "2026-12-11")

    def test_january_gets_next_year_from_the_heading(self):
        self.assertEqual(self.by["NR SKA"]["date"], "2027-01-02")
        self.assertEqual(self.by["NR SKA"]["price"], "£5")

    def test_real_ticket_links_are_used_and_cleaned(self):
        self.assertEqual(self.by["Searchlight Promotions Presents – ROXOFF CHRISTMAS"]["url"],
                         "https://wegottickets.com/event/679859")
        self.assertEqual(self.by["The 3rd Annual PUNK ROCK XMAS"]["url"],
                         "https://www.eventbrite.com/e/3rd-annual-punk-rock-xmas-sing-along-tickets-2004898090158")
        self.assertEqual(self.by["Decades Apart"]["url"], URL)          # no ticket link: the gigs page

    def test_posters_and_titles(self):
        self.assertEqual(self.by["Decades Apart"]["image"],
                         "https://brickmakersdotuk.wordpress.com/wp-content/uploads/2025/05/decades-apart-plain.jpg")
        self.assertIn("BEAUTIFUL DANGEROUS – Christmas Eve", self.by)   # "@ The Brickmakers" trimmed
        self.assertEqual(self.by["Decades Apart"]["price"], "Free")

    def test_quiz_and_bingo_are_left_for_the_usual_filter(self):
        self.assertTrue(sh.should_filter_event("Brickmakers Big Quiz"))
        self.assertTrue(sh.should_filter_event("Brickmakers Music Bingo"))

    def test_no_norfolk_gig_guide_links_survive(self):
        ev = [{"venue": "Brickmakers", "url": "https://www.norfolkgigguide.com/band-details/X", "image": None}]
        self.assertEqual(sh.drop_banned_links(ev)[0]["url"], "https://brickmakersnorwich.co.uk/home/brickmakers/brickmakers-gigs/")


if __name__ == "__main__":
    unittest.main()
