"""
Tests for the steps before a search, and for the mistakes we found once. No internet, no API.
Run:  python -m unittest test_assistant
"""

import json
import os
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django

django.setup()
from django.test import Client, SimpleTestCase

import developer
import price_compare as pc
from comparison import api, assistant, countries, discover, image_search, intent, search_apis, services

FAKE = [{"title": "Phone A", "price": 15000}]


class Sentences(SimpleTestCase):
    def test_money_and_names(self):
        self.assertEqual(intent.understand("laptop under 800 dollars", "US")["currency"], "USD")
        self.assertEqual(intent.understand("shoes under 5000rs")["max_price"], 5000)
        self.assertEqual(intent.understand("iphone 17 max", "US")["product"], "iphone 17 max")
        self.assertEqual(intent.understand("macbook air m3 vs m4")["compare"], ["macbook air m3", "macbook air m4"])
        self.assertEqual(intent.understand("iphone 15 vs iphone 16 which should i buy")["compare"], ["iphone 15", "iphone 16"])
        self.assertEqual(intent.understand("phone with good battery and camera under 20k")["product"], "phone")
        self.assertEqual(intent.understand("paanch hazar tak ke shoes")["max_price"], 5000)
        self.assertEqual(intent.understand("umbrella under 500")["intent"], "discover")
        for name in ("indoor plants", "good american jeans", "harvard business review", "good hair day"):
            self.assertEqual(intent.understand(name)["product"], name)

    def test_right_products_stay(self):
        def keep(text, title):
            wish = intent.understand(text)
            return discover.is_right_brand(title, wish) and not discover.is_unwanted(title, wish)
        self.assertTrue(keep("shirt under 1000", "Men's Full Sleeve Cotton Shirt"))
        self.assertTrue(keep("levis jeans under 2000", "Levi's Men's 511 Slim Fit Jeans"))
        self.assertTrue(keep("samsung phone under 20000", "Galaxy M15 5G"))
        self.assertFalse(keep("laptop under 50000", "Laptop Sleeve 15.6 inch"))

    def test_gift_for_a_child(self):
        self.assertIn("board game", discover.gift_ideas(intent.understand("gift for 10 year old boy")))
        self.assertIn("wallet", discover.gift_ideas(intent.understand("gift for 40 year old man")))


class Suggestions(SimpleTestCase):
    def test_no_search_for_other_sentences(self):
        with patch.object(discover, "find_candidates", return_value=FAKE) as search:
            self.assertEqual(assistant.suggest("best phone under 20000", "IN", "low")["cards"], FAKE)
            for text in ("iphone 15 vs galaxy s24", "1.5 lakh"):
                with self.assertRaises(assistant.Problem):
                    assistant.suggest(text, "IN", "medium")
            self.assertEqual(search.call_count, 1)

    def test_messages_stay_out_of_other_searches(self):
        before = list(pc.messages)
        with patch.object(discover, "find_candidates", side_effect=lambda *question: question[-1]("secret") or FAKE):
            assistant.suggest("best phone under 20000", "IN", "low")
        self.assertEqual(pc.messages, before)

    def test_not_too_many_wait(self):
        for _ in range(4):
            assistant.waiting.acquire()
        try:
            with self.assertRaises(assistant.Problem):
                assistant.ask_one(lambda: 1)
        finally:
            for _ in range(4):
                assistant.waiting.release()
        self.assertEqual(assistant.ask_one(lambda: 1), 1)

    def test_photo_on_every_level(self):
        with patch.object(image_search, "identify", return_value={}) as identify:
            for level, used in (("low", "low"), ("high", "high"), ("ultra", "ultra"), (None, "low")):
                assistant.recognise(object(), "IN", level)
                self.assertEqual(identify.call_args[0][3], used)


class Api(SimpleTestCase):
    def test_wrong_budget_starts_nothing(self):
        client = Client(headers={"host": "localhost"})
        with patch.object(api, "is_allowed", return_value=True), patch.object(api, "Thread") as thread:
            for price in ("NaN", "Infinity", "-5", "1" + "0" * 400):
                body = '{"product": "iphone 16", "level": "low", "choice": "1", "max_price": %s}' % price
                self.assertEqual(client.post("/api/searches/", body, content_type="application/json").status_code, 400, price)
            thread.assert_not_called()
            body = json.dumps({"product": "iphone 16", "level": "low", "choice": "1"})
            self.assertEqual(client.post("/api/searches/", body, content_type="application/json").status_code, 202)
        api.jobs.clear()

    def test_no_way_into_the_network(self):
        reply = lambda link: SimpleNamespace(is_redirect=True, url="https://shop.example/a", headers={"location": link})
        with self.assertRaises(pc.requests.RequestException):
            pc.refuse_private(reply("http://127.0.0.1/secret"))
        pc.refuse_private(reply("http://8.8.8.8/"))


class HiddenPrices(SimpleTestCase):
    def test_amazon_hides_the_price(self):
        """Then the products stay, with a note. If only some prices are hidden, we show the others."""
        shop, wish = countries.get("US"), assistant.understand("phone under 500", "US")
        make = lambda title, price: discover.make_product(title, price, "USD", 4.5, 100, "amazon.com", "https://www.amazon.com/dp/1")
        for prices, count in (((None, None), 2), ((None, 300), 1), ((900, None), 1)):
            found = [make(f"Samsung Galaxy A{number}5 Phone", price) for number, price in enumerate(prices, 1)]
            discover.cache.clear()
            with patch.object(discover, "ask_amazon", return_value=found):
                self.assertEqual(len(discover.find_candidates(wish, "low", "US", lambda message: None)), count)
        discover.cache.clear()
        with patch.object(discover, "find_candidates", return_value=[make("Samsung Galaxy A15", None)]):
            self.assertIn("hides", assistant.suggest("phone under 500", "US", "low")["notes"][-1])


class Shops(SimpleTestCase):
    def test_countries(self):
        self.assertNotIn("asos.com", countries.other_country_shops("US"))
        self.assertIn("flipkart.com", countries.other_country_shops("US"))
        self.assertEqual(countries.read_currency("HK$999", "US"), "HKD")
        self.assertEqual(countries.read_currency("US$999", "IN"), "USD")

    def test_budget_note(self):
        self.assertIn("sure", services.budget_note([1200], (None, 1000), "USD")[0])
        self.assertNotIn("sure", services.budget_note([900], (None, 1000), "USD")[0])

    def test_text_on_a_shop_page(self):
        self.assertEqual(image_search.name_from_text(["Flipkart", "Login", "boAt Rockerz 450", "BUY NOW"]), "boAt Rockerz 450")


class Keys(SimpleTestCase):
    def test_strange_key(self):
        with patch.object(developer, "save_slot") as save:
            ok, message = developer.update_keys("Serper", {"SERPER_API_KEY": "abcd••••wxyz"})
        self.assertFalse(ok)
        save.assert_not_called()

    def test_wrong_key_gets_a_new_chance(self):
        with patch.object(developer, "find_key", return_value="code"), patch.object(search_apis, "key_state", return_value="invalid"), \
                patch.object(search_apis, "mark_key") as mark:
            developer.test_key("Serper", 1)
        mark.assert_called_once_with("Serper", "code", "")
