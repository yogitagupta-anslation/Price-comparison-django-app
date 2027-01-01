"""Tests of the price history, the photos and the early downloads, without internet:  python -m unittest test_history"""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django

django.setup()

from django.core.management import call_command
from django.test import Client

import price_compare as pc
from comparison import api, history, search_apis, services

LINK = "https://www.croma.com/sony-wh-1000xm5/p/262566"
PAGE = """<html><head><title>Sony</title><meta property="og:image" content="/share.jpg"><script type="application/ld+json">
{"@type": "Product", "name": "Sony WH-1000XM5 Headphones", "image": %s, "offers": {"price": "%s", "priceCurrency": "INR",
"availability": "InStock"}}</script></head><body>Add to cart</body></html>"""


def make(price, url=LINK, title="Sony WH-1000XM5 Headphones", **more):
    return {"title": title, "url": url, "price": price, "currency": "INR", "match": "Exact", "reason": "", "stock": "In stock", "mrp": None,
            "rating": None, "rating_count": 0, "reviews": [], **more}


class HistoryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        change = patch.object(history, "FILE", Path(folder.name, "test.db"))
        change.start()
        self.addCleanup(change.stop)

    def on(self, day):
        return patch.object(history, "today", return_value=day)

    def test_good_time_to_buy(self):
        make = lambda prices: [{"date": history.day_before(len(prices) - number), "price": price} for number, price in enumerate(prices)]
        good = history.describe_points(make([100, 100, 120, 110, 100, 100, 80]))
        self.assertEqual((good["latest"]["price"], good["percent_below_highest"], good["is_good_time"]), (80, 33.3, True))
        self.assertFalse(history.describe_points(make([100] * 7))["is_good_time"])
        self.assertIsNone(history.describe_points(make([100, 80]))["is_good_time"])        # too few days

    def test_same_page(self):
        amazon = {history.plain_link(link) for link in (
            "https://www.amazon.in/Sony-WH/dp/B09XS7JWHH/ref=sr_1_1?keywords=sony&th=1", "https://amazon.in/dp/b09xs7jwhh",
            "https://www.amazon.in/gp/product/B09XS7JWHH?tag=abc")}
        self.assertEqual(amazon, {"amazon.in/dp/B09XS7JWHH"})
        self.assertEqual(history.plain_link("https://www.flipkart.com/a/p/itm1?pid=X1&lid=Y&srsltid=Z&utm_source=g"), "flipkart.com/p/itm1?pid=X1")
        for one, two in (("https://dl.flipkart.com/dl/philips-ac0920/p/itm1?pid=A&_appId=CL&ctx=x", "https://www.flipkart.com/philips/p/itm1?pid=A"),
                         ("https://www.flipkart.com/sony/p/itm1?pid=A", "https://flipkart.com/product/p/itm1?pid=A"),
                         ("https://a.in/products/shoe?variant=1", "https://a.in/collections/all/products/shoe?gad_source=1&gbraid=x&variant=1"),
                         ("https://www.myntra.com/tshirts/hrx/hrx-tee/1700944/buy", "https://www.myntra.com/1700944"),
                         ("https://www.amazon.in/gp/aw/d/B09XS7JWHH", "https://www.amazon.in/dp/B09XS7JWHH")):
            self.assertEqual(history.plain_link(one), history.plain_link(two))
        self.assertNotEqual(history.plain_link("https://a.in/p?variant=1"), history.plain_link("https://a.in/p?variant=2"))

    def test_sizes_are_different_products(self):
        phones = [make(1, title=f"Apple iPhone 16 {text}") for text in ("128GB Black", "256GB Black", "128GB White")]
        self.assertEqual(len({history.page_id(phone) for phone in phones}), 3)

    def test_exact_link_needs_no_colour(self):
        link = "https://www.amazon.in/dp/B09XS7JWHH"
        self.assertEqual(history.page_id(make(1, link)), history.page_id(make(1, link, "Sony WH-1000XM5 Headphones Black")))

    def test_countries_are_not_mixed(self):
        offers = [make(price, "https://www.google.com/x", "Nike Air Force 1", shop="Nike", currency=currency) for price, currency in ((9000, "INR"), (100, "USD"))]
        with self.on("2026-12-28"):
            history.save(offers[1:], "US")
        history.save(offers[:1])
        self.assertEqual([p["text"] for p in history.for_products(offers[:1])["points"]], ["₹9,000"])

    def test_update_does_not_replace_a_search(self):
        history.save([make(25000)])
        history.write([make(30000)])
        self.assertEqual(history.for_products([make(1)])["lowest"]["price"], 25000)

    def test_update_refuses_strange_prices(self):
        with self.on("2026-12-28"):
            history.save([make(30000)])
        with patch.object(pc, "download_fast", return_value=(PAGE % ('""', "999"), "")), patch.object(history.time, "sleep"):
            self.assertEqual(history.update(), (0, 1))

    def test_google_link_changes_but_the_offer_is_the_same(self):
        offers = [make(1, url=f"https://www.google.com/shopping/{n}", shop="Croma") for n in (1, 2)]
        self.assertEqual(*map(history.page_id, offers))

    def test_lowest_price_of_every_day(self):
        other = "https://www.vijaysales.com/p/1"
        with self.on("2026-12-28"):
            history.save([make(30000), make(29000, other)])
        with self.on("2026-12-29"):
            history.save([make(27000), make(29000, other)])
            history.save([make(26000)])                                     # the same day again: the newest price counts
        found = history.for_products([make(26000), make(29000, other)])
        self.assertEqual([(p["date"], p["price"], p["shop"]) for p in found["points"]],
                         [("2026-12-28", 29000, "vijaysales.com"), ("2026-12-29", 26000, "croma.com")])
        self.assertEqual((found["lowest"]["text"], found["highest"]["price"], found["average"], found["days"], found["since"]),
                         ("₹26,000", 29000, 27500, 2, "2026-12-28"))
        self.assertEqual([len(shop["points"]) for shop in found["shops"]], [2, 2])

    def test_prices_that_are_not_saved(self):
        history.save([make(None), make(5, match="Check details"), make(5, stock="Out of stock"), make(5, found_by="Parsel")])
        self.assertIsNone(history.for_products([make(5)]))
        self.assertIsNone(history.for_products([]))

    def test_half_emoji(self):
        item = make(5, url="https://www.google.com/x", shop="A", title="Sony \ud83d headphones")
        history.save([item])
        self.assertEqual(history.for_products([item])["days"], 1)

    def test_broken_file_does_not_stop_the_search(self):
        history.FILE.write_text("this is not a database, but it is long enough to be read as one" * 20)
        with patch.object(pc, "show") as show:
            history.save([make(5)])
            self.assertIsNone(history.for_products([make(5)]))
        self.assertEqual(show.call_count, 2)

    def test_daily_update(self):
        with self.on("2026-12-28"):
            history.save([make(30000), make(9, url="https://gone.in/p"), make(8, url="https://www.google.com/x", shop="Z")])
        pages = {LINK: (PAGE % ('""', "28500"), ""), "https://gone.in/p": ("", "page not found")}
        with patch.object(pc, "download_fast", side_effect=lambda url, country: pages[url]), patch.object(history.time, "sleep"):
            call_command("update_prices", stdout=open(os.devnull, "w"))
            self.assertEqual(history.pages_to_update().keys(), {"gone.in"})             # the others have a price of today
        self.assertEqual([p["price"] for p in history.for_products([make(1)])["points"]], [30000, 28500])

    def test_update_refuses_another_product(self):
        with self.on("2026-12-28"):
            history.save([make(30000)])
        page = (PAGE % ('""', "999")).replace("XM5", "XM4")
        with patch.object(pc, "download_fast", return_value=(page, "")), patch.object(history.time, "sleep"):
            self.assertEqual(history.update(), (0, 1))

    def test_refusing_shop_is_left_alone(self):
        rows = [{"url": f"https://a.in/{n}", "title": "Sony WH-1000XM5", "country": "IN", "page": "x", "currency": "INR"} for n in range(5)]
        for problem in ("refused (403)", "anti-bot page", "website error 503", "too slow"):
            with patch.object(pc, "download_fast", return_value=("", problem)) as download, patch.object(history.time, "sleep"):
                history.update_shop(rows)
            self.assertEqual(download.call_count, 1, problem)

    def test_old_prices_are_deleted(self):
        with self.on("2020-01-01"):
            history.save([make(1)])
        history.update()
        self.assertIsNone(history.for_products([make(1)]))

    def test_daily_update_is_off(self):
        with patch.dict(os.environ, {"UPDATE_PRICES": ""}), patch.object(history, "Thread") as thread:
            history.start_daily_update()
        thread.assert_not_called()

    # ---------- The API ----------
    def test_api_sends_history_and_photo(self):
        api.jobs.clear()
        client, found = Client(headers={"host": "localhost"}), make(25000, image="https://a.in/1.jpg")
        result = {"product": {"title": "Sony WH-1000XM5", "is_text": True}, "products": [found], "rated": {}, "articles": [], "videos": [], "unread": []}
        question = {"product": "sony wh-1000xm5", "level": "low", "choice": "1"}
        send = lambda **more: client.post("/api/searches/", json.dumps({**question, **more}), "application/json", headers={"Authorization": "Bearer s"})
        with patch.object(api, "API_TOKEN", "s"), patch.object(pc, "compare", return_value=result) as compare:
            key = send().json()["id"]
            for _ in range(200):
                answer = client.get(f"/api/searches/{key}/", headers={"Authorization": "Bearer s"}).json()
                if answer["status"] != "running":
                    break
                time.sleep(0.02)
            page = answer["result"]
            self.assertEqual((page["image"], page["rows"][0]["image"]), ("https://a.in/1.jpg",) * 2)
            self.assertEqual((page["price_history"]["points"][0]["price"], page["price_history"]["days"]), (25000, 1))
            self.assertEqual(send().json()["id"], key)                                  # the same question: no second search
            self.assertEqual(compare.call_count, 1)
            self.assertNotEqual(send(country="US").json()["id"], key)
            api.jobs[key]["ended"] = time.time() - api.SAME_SECONDS - 1
            self.assertNotEqual(send().json()["id"], key)                               # too old: search again
            while any(job["status"] == "running" or "ended" not in job for job in api.jobs.values()):
                time.sleep(0.02)                                                        # else they use the test file while we delete it
        self.assertEqual(client.get("/api/health/").json(), {"ok": True})

    def test_failed_search_is_not_used_again(self):
        with patch.dict(api.jobs, {"a": {"status": "failed", "question": "q", "ended": time.time()}, "b": {"status": "done", "question": "z"}}, clear=True):
            self.assertIsNone(api.find_same("q"))
            self.assertEqual(api.find_same("z"), "b")

    # ---------- Photos ----------
    def test_photo_of_a_page(self):
        for given, photo in (('"https://a.in/1.jpg"', "https://a.in/1.jpg"), ('["//cdn.a.in/2.jpg", "x"]', "https://cdn.a.in/2.jpg"),
                             ('[{"@type": "ImageObject", "url": "http://a.in/3.jpg"}]', "https://a.in/3.jpg"), ('[]', "https://www.croma.com/share.jpg"),
                             ('{"url": ["https://a.in/4.jpg"]}', "https://a.in/4.jpg"), ('5', "https://www.croma.com/share.jpg"),
                             ('"https://a.in/logo.png"', "https://www.croma.com/share.jpg"), ('"data:image/png;base64,AAAA"', "https://www.croma.com/share.jpg")):
            self.assertEqual(pc.read_product(PAGE % (given, "5"), LINK)["image"], photo, given)
        amazon = '<span id="productTitle">Sony</span><img id="landingImage" data-old-hires="" src="https://m.media-amazon.com/1.jpg">'
        self.assertEqual(pc.read_product(amazon, "https://www.amazon.in/dp/1")["image"], "https://m.media-amazon.com/1.jpg")
        self.assertEqual(pc.product_from_text("sony wh-1000xm5")["image"], "")

    def test_photo_of_an_api(self):
        self.assertEqual(search_apis.make_offer("A", "u", "S", 1, image="data:image/png;base64,AA")["image"], "")
        self.assertEqual(search_apis.make_offer("A", "u", "S", 1, image=None)["image"], "")
        for photos in (None, [], 5, {"url": "x"}):
            self.assertEqual(search_apis.make_offer("A", "u", "S", 1, image=search_apis.first_photo(photos))["image"], "")

    def test_product_with_logo_in_its_name(self):
        photo = "https://cdn.in/puma-logo-tee.jpg"
        self.assertEqual([pc.photo_link(photo, page) for page in ("https://a.in/products/puma-logo-tee", "https://a.in/x")], [photo, ""])

    def test_best_photo(self):
        result = {"products": [make(1, match="Check details", image="https://a.in/wrong.jpg"), make(2, match="Likely", image="https://a.in/2.jpg"),
                               make(3, image="https://a.in/3.jpg")], "rated": {}}
        self.assertEqual(services.pick_photo(result), "https://a.in/3.jpg")

    # ---------- Downloads during the search ----------
    def test_early_downloads(self):
        product, asked = pc.product_from_text("sony wh-1000xm5"), []
        with patch.object(pc, "download_fast", side_effect=lambda url, country: asked.append(url) or (url, "")):
            early = pc.EarlyDownloads(product, pc.LEVELS["low"])
            early.add([{"href": LINK, "title": "Sony WH-1000XM5 Headphones"}, {"href": "https://a.in/x", "title": "Samsung Galaxy S24"}])
            early.add([{"href": LINK, "title": "Sony WH-1000XM5 Headphones"}])
            pages = pc.download_many_fast([LINK, "https://b.in/late"], "IN", early)
            early.stop()
        self.assertEqual(pages, {LINK: (LINK, ""), "https://b.in/late": ("https://b.in/late", "")})
        self.assertEqual(sorted(asked), ["https://b.in/late", LINK])                    # every page only once


if __name__ == "__main__":
    unittest.main()
