"""Tests of the good manners, with made-up answers and without internet:  python -m unittest test_polite"""

import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django

django.setup()

import price_compare as pc
from comparison import blocked, polite, scrapers

PAGE = "<title>Sony WH-1000XM5</title>"


def reply(text=PAGE, status=200, **headers):
    return SimpleNamespace(text=text, status_code=status, ok=status < 400, url="", headers={name.replace("_", "-"): value for name, value in headers.items()})


class PoliteTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(polite, "FILE", folder / "pages.db"))
        self.enterContext(patch.object(blocked, "FILE", folder / "blocked.json"))
        self.enterContext(patch.object(polite, "PAUSE", 0))
        for memory in (polite.shops, polite.locks):
            self.enterContext(patch.dict(memory, clear=True))
        polite.reused.clear()
        self.robots, self.pages, self.visits = reply(status=404), [], []
        self.enterContext(patch.object(pc.requests, "get", self.get))

    def get(self, url, **options):
        """Gives self.pages one after the other. The last one stays."""
        self.visits.append(url)
        if url.endswith("/robots.txt"):
            return self.robots
        answer = self.pages.pop(0) if len(self.pages) > 1 else (self.pages or [reply()])[0]
        return SimpleNamespace(**{**vars(answer), "url": url})

    def shop_visits(self):
        return [url for url in self.visits if not url.endswith("/robots.txt")]

    def test_one_page_at_a_time(self):
        busy, most = {}, []
        def slow(url, country):
            shop = polite.shop_of(url)
            busy[shop] = busy.get(shop, 0) + 1
            most.append((busy[shop], sum(busy.values())))
            time.sleep(0.05)
            busy[shop] -= 1
            return PAGE, ""
        links = [f"https://{shop}.in/{number}" for shop in "abc" for number in range(4)]
        with patch.object(pc, "download_now", slow):
            self.assertEqual(len(pc.download_many_fast(links)), 12)
        self.assertEqual(max(shop for shop, together in most), 1)
        self.assertGreater(max(together for shop, together in most), 1)          # different shops still run together

    def test_pause(self):
        with patch.object(polite, "PAUSE", 0.2):
            start = time.time()
            for number in range(3):
                pc.download_fast(f"https://a.in/{number}")
            self.assertGreaterEqual(time.time() - start, 0.39)

    def test_shop_asks_for_a_pause(self):
        self.robots = reply("User-agent: *\nCrawl-delay: 30")
        with patch.object(polite.time, "sleep") as sleep:
            pc.download_fast("https://a.in/1")
            pc.download_fast("https://a.in/2")
        self.assertAlmostEqual(sleep.call_args[0][0], polite.LONGEST_PAUSE, delta=0.5)

    def test_short_wait(self):
        self.pages = [reply(status=429, Retry_After="2"), reply()]
        with patch.object(polite.time, "sleep") as sleep:
            self.assertEqual(pc.download_fast("https://a.in/1"), (PAGE, ""))
        sleep.assert_any_call(2)

    def test_long_wait(self):
        for answer in (reply(status=429, Retry_After="600"), reply(status=503, Retry_After=formatdate(time.time() + 600, usegmt=True))):
            polite.shops.clear()
            polite.FILE.unlink(missing_ok=True)
            self.visits.clear()
            self.pages = [answer]
            self.assertEqual(pc.download_fast("https://a.in/1"), ("", polite.ASKED_TO_WAIT))
            self.assertEqual(pc.download_fast("https://a.in/2"), ("", polite.ASKED_TO_WAIT))
            self.assertEqual(len(self.shop_visits()), 1)                # no second visit
            self.assertEqual(pc.open_tab(MagicMock(), "https://a.in/3")[1], polite.ASKED_TO_WAIT)       # also not with the browser
            self.assertEqual(pc.sites_refusing({"https://a.in/1": ("", polite.ASKED_TO_WAIT)}), {"a.in"})
            with patch.object(polite.time, "time", return_value=time.time() + 700):
                self.pages = [reply()]
                self.assertEqual(pc.download_fast("https://a.in/2")[0], PAGE)
        self.assertFalse(blocked.is_refusal(polite.ASKED_TO_WAIT))      # that is not a "no"

    def test_still_too_many(self):
        self.pages = [reply(status=429, Retry_After="1")]
        with patch.object(polite.time, "sleep"):
            self.assertEqual(pc.download_fast("https://a.in/1"), ("", polite.ASKED_TO_WAIT))
        self.assertEqual(len(self.shop_visits()), 2)

    def test_pages_are_remembered(self):
        for _ in range(3):
            self.assertEqual(pc.download_fast("https://a.in/1"), (PAGE, ""))
        self.assertEqual((len(self.shop_visits()), len(polite.reused)), (1, 2))
        pc.download_fast("https://a.in/1", "US")                        # another language is another page
        self.assertEqual(len(self.shop_visits()), 2)
        with patch.object(polite.time, "time", return_value=time.time() + polite.PAGE_HOURS * 3600 + 5):
            pc.download_fast("https://a.in/1")
        self.assertEqual(len(self.shop_visits()), 3)
        self.assertIn("read some of these pages already", " ".join(pc.make_notes({"title": "Sony XM5", "country": "IN", "read_at": time.time()})))

    def test_problems_are_not_remembered(self):
        self.pages = [reply(status=403)]
        pc.download_fast("https://a.in/1")
        pc.download_fast("https://a.in/1")
        self.assertEqual(len(self.shop_visits()), 2)
        polite.FILE.write_text("not a database " * 100, encoding="utf-8")
        self.pages = [reply()]
        self.assertEqual(pc.download_fast("https://a.in/1"), (PAGE, ""))

    def test_browser_pages_are_remembered(self):
        with patch.object(pc, "open_tab", return_value=(MagicMock(url="https://a.in/1"), "")) as open_tab, patch.object(pc, "read_tab", return_value=(PAGE, "")):
            for _ in range(2):
                self.assertEqual(pc.download_many_with_browser(None, ["https://a.in/1"]), {"https://a.in/1": (PAGE, "")})
            self.assertEqual(open_tab.call_count, 1)
            pc.download_many_with_browser(None, ["https://a.in/1"], only_prices=True)       # that page has no ratings yet
            self.assertEqual(open_tab.call_count, 2)

    def test_robots(self):
        self.robots = reply("User-agent: *\nDisallow: /search\nDisallow: /*?secret=")
        self.assertEqual(pc.download_fast("https://a.in/search?q=x"), ("", polite.CLOSED))
        self.assertEqual(pc.download_fast("https://a.in/p?secret=1"), ("", polite.CLOSED))
        self.assertEqual(pc.download_fast("https://a.in/p/1"), (PAGE, ""))
        self.assertEqual(self.visits, ["https://a.in/robots.txt", "https://a.in/p/1"])       # the rules are read only once
        browser = MagicMock()
        self.assertEqual(pc.open_tab(browser, "https://a.in/search?q=y")[1], polite.CLOSED)
        browser.new_page.return_value.goto.assert_not_called()

    def test_no_robots_file(self):
        for status, problem in ((404, ""), (403, ""), (500, "connection failed")):
            polite.shops.clear()
            self.robots = reply(status=status)
            self.assertEqual(polite.find_problem("https://a.in/1"), problem)
        for link in ("http:/a", "nothing", "http://[broken"):
            polite.find_problem(link)                                   # no crash

    def test_closed_shop_stays_in_the_list(self):
        """We do not open it, also not with the browser, but you still get its link."""
        self.robots = reply("User-agent: *\nDisallow: /")
        link = "https://www.a.in/sony-wh-1000xm5"
        with patch.object(pc, "open_tab") as open_tab:
            found, unread, rated = pc.read_all_pages(None, pc.product_from_text("sony wh-1000xm5"), {"a.in": [link]}, pc.LEVELS["low"], False)
        open_tab.assert_not_called()
        self.assertEqual((found, unread, self.shop_visits()), ([], [link], []))
        self.assertTrue(polite.is_closed(link))

    def test_search_inside_a_shop(self):
        home = '<form action="/search"><input name="q"></form>'
        class Browser:
            def __init__(self, **options): self.session, self.url, self.sent = SimpleNamespace(headers={}), "https://a.in/", []
            def __enter__(self): return self
            def __exit__(self, *error): pass
            def __setitem__(self, name, value): pass
            def open(self, url, timeout): self.page = pc.BeautifulSoup(home, "lxml"); return reply()
            def select_form(self, form): pass
            def submit_selected(self, timeout): return SimpleNamespace(**{**vars(reply("found")), "url": "https://a.in/search?q=x"})
        with patch("mechanicalsoup.StatefulBrowser", Browser):
            self.assertEqual(scrapers.search_one_shop("a.in", "x", {}), ("found", "https://a.in/search?q=x"))
            polite.shops.clear()
            self.robots = reply("User-agent: *\nDisallow: /search")
            self.assertEqual(scrapers.search_one_shop("a.in", "x", {}), ("", ""))


if __name__ == "__main__":
    unittest.main()
