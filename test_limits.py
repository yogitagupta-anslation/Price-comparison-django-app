"""Tests of the limits and the blocked shops, without internet and API:  python -m unittest test_limits"""

import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django

django.setup()

from django.test import Client

import price_compare as pc
from comparison import api, assistant, blocked, limits, search_apis, services

FORM = {"product": "sony wh-1000xm5", "country": "IN", "level": "low", "choice": "1"}
LINK = "https://www.croma.com/p/1"


class Test(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(blocked, "FILE", folder / "blocked.json"))
        self.enterContext(patch.object(search_apis, "HITS_FILE", folder / "hits.json"))
        self.enterContext(patch.dict(search_apis.KEYS, {"DAILY_API_CALLS": "3"}, clear=True))
        self.enterContext(patch.object(limits, "visits", []))
        self.addCleanup(pc.messages.clear)
        self.client = Client(headers={"host": "localhost"})


class Limits(Test):
    def test_one_visitor(self):
        for _ in range(10):
            limits.check("1.2.3.4", "search")
        with self.assertRaisesRegex(limits.TooMany, "10 times.* 60 minutes"):
            limits.check("1.2.3.4", "search")
        limits.check("1.2.3.4", "hear")                 # every action has its own limit
        limits.check("5.6.7.8", "search")               # and every visitor
        with patch.object(limits.time, "time", return_value=limits.time.time() + limits.HOUR + 1):
            limits.check("1.2.3.4", "search")
            self.assertEqual(len(limits.visits), 1)     # old visits do not fill the memory

    def test_page(self):
        with patch.object(services, "search", return_value=None) as search:
            for _ in range(12):
                page = self.client.post("/", FORM, REMOTE_ADDR="1.2.3.4").content.decode()
            self.assertEqual(search.call_count, 10)
            self.assertIn("10 times in the last hour", page)
            for _ in range(12):
                self.client.post("/", FORM)             # you, on your own computer
            self.assertEqual(search.call_count, 22)
            self.client.post("/", FORM, REMOTE_ADDR="127.0.0.1", headers={"X-Forwarded-For": "9.9.9.9, 1.2.3.4"})
            self.assertEqual(search.call_count, 22)     # the real address counts, not the one that the visitor wrote

    def test_trap(self):
        with patch.object(services, "search") as search:
            self.assertIn("looks like a bot", self.client.post("/", {**FORM, "trap": "buy pills"}).content.decode())
            search.assert_not_called()
        self.assertIn('name="trap"', self.client.get("/").content.decode())

    def test_helpers(self):
        with patch.object(assistant, "suggest", return_value={"cards": []}) as suggest:
            answers = [self.client.post("/suggest/", FORM, REMOTE_ADDR="1.2.3.4").json() for _ in range(21)]
        self.assertEqual(suggest.call_count, 20)
        self.assertIn("20 times", answers[-1]["problem"])

    def test_json_api(self):
        with patch.object(api, "API_TOKEN", "secret"), patch.object(api, "Thread"):
            def start(number, **extra):
                api.jobs.clear()
                body = json.dumps({**FORM, "product": f"nova x{number} pro"})
                return self.client.post("/api/searches/", body, "application/json", headers={"Authorization": "Bearer secret", **extra}).status_code
            self.assertEqual({start(n, **{"X-Visitor": "a"}) for n in range(10)}, {202})
            self.assertEqual(start(11, **{"X-Visitor": "a"}), 429)
            self.assertEqual({start(n) for n in range(12)}, {202})              # no header: no limit for each visitor
            self.assertEqual(start(1, **{"X-Visitor": "a", "Authorization": "Bearer no"}), 401)
            with patch.object(assistant, "suggest", return_value={}):
                codes = [self.client.post("/api/suggest/", FORM, headers={"Authorization": "Bearer secret", "X-Visitor": "a"}).status_code for _ in range(21)]
            self.assertEqual(codes, [200] * 20 + [429])
        api.jobs.clear()

    def test_limit_of_a_day(self):
        calls, lines, serper = [], [], ("Serper", lambda query: calls.append(query) or ["result"], [])
        answers = [search_apis.run_api(serper, "x", lines.append)[1] for _ in range(5)]
        self.assertEqual((len(calls), answers[2:]), (3, [["result"], [], []]))
        self.assertIn("limit for today", lines[-1])
        search_apis.KEYS["SERPER_API_KEY"] = "made-up"
        self.assertEqual(search_apis.limited_today({"Web search": ["Serper", "DataForSEO"]}), ["Serper"])
        self.assertIn("Serper", " ".join(pc.make_notes({"title": "Sony XM5", "country": "IN", "limited": ["Serper"]})))
        with patch.object(search_apis.time, "strftime", return_value="2099-01-01"):
            self.assertEqual(search_apis.run_api(serper, "x", lines.append)[1], ["result"])


class Blocked(Test):
    def test_learn(self):
        blocked.learn({"croma.com"}, set())
        self.assertEqual((blocked.shops(), blocked.shops(times=1)), (set(), {"croma.com"}))
        blocked.learn({"croma.com"}, set())
        self.assertEqual(blocked.shops(), {"croma.com"})
        old = {"croma.com": {"times": 5, "day": str(date.today() - timedelta(days=3))}}
        blocked.FILE.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(blocked.shops(), set())        # ask once again
        blocked.learn({"croma.com"}, set())
        self.assertEqual(blocked.shops(), {"croma.com"})
        blocked.learn({"croma.com"}, {"croma.com"})     # one page refused, another page worked
        self.assertEqual(blocked.load(), {})
        blocked.FILE.write_text("broken", encoding="utf-8")
        self.assertEqual(blocked.shops(), set())

    def test_refusals(self):
        self.assertTrue(all(map(blocked.is_refusal, ("refused (403)", "refused (401)", "anti-bot page"))))
        self.assertFalse(any(map(blocked.is_refusal, ("refused (404)", "refused (500)", "refused (no reply)", "page not found", "too slow", ""))))

    def test_search(self):
        """Two searches learn it. The third search does not open the shop any more, but still shows the link."""
        opened = []
        def refuse(url, country="IN"):
            opened.append(url)
            return "", "refused (403)"
        def browser(browser, links, country, only_prices):
            return {link: refuse(link) for link in links}
        product = pc.product_from_text("sony wh-1000xm5", "IN")
        with patch.object(pc, "download_fast", refuse), patch.object(pc, "download_many_with_browser", browser):
            for count in (2, 4, 4):
                found, unread, rated = pc.read_all_pages(None, product, {"croma.com": [LINK]}, pc.LEVELS["low"], False)
                self.assertEqual((found, unread, len(opened)), ([], [LINK], count))
            early = pc.EarlyDownloads(product, pc.LEVELS["low"])
            early.add([{"title": "Sony WH-1000XM5", "href": link, "body": ""} for link in (LINK, "https://www.vijaysales.com/p/2")])
            self.assertEqual(list(early.started), ["https://www.vijaysales.com/p/2"])
            early.stop()

    def test_results(self):
        row = {"url": LINK, "title": "Sony WH-1000XM5", "price": 100.0, "currency": "INR", "match": "Likely", "reason": "", "stock": "Unknown", "source": "DataForSEO", "group": "Web search"}
        result = {"product": {"title": "Sony WH-1000XM5", "country": "IN"}, "products": [row], "rated": {}, "articles": [], "videos": [],
                  "unread": ["https://www.jbl.com/1", "https://shop.in/2"], "refused": {"jbl.com"}}
        with patch.object(pc, "compare", return_value=result), patch.object(services.history, "save"):
            page = " ".join(self.client.post("/", FORM).content.decode().split())
        self.assertIn("Price from Google", page)
        self.assertRegex(page, r"do not allow programs to read their prices[^<]*<a[^>]*>jbl\.com")
        self.assertRegex(page, r"We could not read these shops[^<]*<a[^>]*>shop\.in")
        with patch.object(api.history, "for_products", return_value=None):
            answer = api.to_json(result, "1")
        self.assertEqual([link["refused"] for link in answer["unread"]], [True, False])
        self.assertNotIn("refused", answer)


if __name__ == "__main__":
    unittest.main()
