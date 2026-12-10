import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scrape_headless as sh  # noqa: E402

PAGE = """<html><body>
<nav><ul><li><a href="/">Home</a></li><li><a href="/room-hire">Room Hire</a></li>
<li><a href="/calendar">Calendar</a></li><li><a href="/contact">Contact Us</a></li></ul></nav>
<img src="banner.jpg">
<h5>Wednesday december 9th</h5><h2>Open Piano Wednesdays</h2>
<p>Doors 7pm. Sign up on the night for up to half an hour on the baby grand.</p>
<h5>THURSDAY december 10th</h5><h2>10% off all wines!</h2><p>Every Thursday from 7pm.</p>
<h5>FRIDAY DECEMBER 11th</h5><h2>Siobhan O'Reilly</h2><p>Singer-songwriter and pianist.</p>
<h5>SATURDAY DECEMBER 12th</h5><h2>Phoebe Blay</h2><p>Classical and show tunes from about 8.</p>
<p><strong>PLUS</strong></p><p>Late Nite Lounge from 11pm.</p>
<h5><em>SUNDAY</em> DECEMBER 13th - 7-8pm</h5><h2>The Norfolk Garden Gospel and Jazz Collective</h2>
<p>An hour of Christmas jazz and carols.</p>
<h5>Thursday December 24th</h5><h2>Local musicians' Xmashup</h2><p>Doors 6pm. Free entry!</p>
<h5>Saturday January 16th</h5><h2>John's Birthday Party</h2><p>Private event.</p>
<h5>Friday 22nd January</h5><h2>Reuben Ard</h2><p>Tickets £8</p>
<p>© All rights reserved</p>
</body></html>"""


class ChurchCalendarTests(unittest.TestCase):
    def setUp(self):
        self.events = sh.parse_church_calendar(PAGE, date(2026, 12, 10))
        self.by_name = {e["event_name"]: e for e in self.events}

    def test_reads_every_gig_in_order(self):
        self.assertEqual([e["event_name"] for e in self.events], [
            "Open Piano Wednesdays", "Siobhan O'Reilly", "Phoebe Blay",
            "The Norfolk Garden Gospel and Jazz Collective", "Local musicians' Xmashup", "Reuben Ard"])

    def test_dates_get_the_right_year(self):
        self.assertEqual(self.by_name["Open Piano Wednesdays"]["date"], "2026-12-09")
        self.assertEqual(self.by_name["The Norfolk Garden Gospel and Jazz Collective"]["date"], "2026-12-13")
        self.assertEqual(self.by_name["Reuben Ard"]["date"], "2027-01-22")

    def test_offers_and_private_parties_are_left_out(self):
        self.assertNotIn("10% off all wines!", self.by_name)
        self.assertNotIn("John's Birthday Party", self.by_name)

    def test_prices_come_from_the_description(self):
        self.assertEqual(sh._extract_price(self.by_name["Reuben Ard"]["details"]), "£8")
        self.assertEqual(sh._extract_price(self.by_name["Local musicians' Xmashup"]["details"]), "Free")


if __name__ == "__main__":
    unittest.main()
