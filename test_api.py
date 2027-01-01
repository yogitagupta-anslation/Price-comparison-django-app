"""Tests of the JSON API, without internet:  python -m unittest test_api"""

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

from django.test import Client

import price_compare as pc
from comparison import api, blocked, history

history.FILE = Path(tempfile.mkdtemp()) / "test.db"          # made-up prices must never go into your real price history
blocked.FILE = Path(tempfile.mkdtemp()) / "blocked.json"
URL, TOKEN = "/api/searches/", {"Authorization": "Bearer secret"}
SEARCH = {"product": "nova x1 pro", "level": "low", "choice": "3"}
EMPTY = {"product": {"title": "Nova X1 Pro", "is_text": True}, "products": [], "rated": {}, "articles": [], "videos": [],
         "unread": ["https://shop.example/a?b=1&c=2"]}


@patch.object(api, "API_TOKEN", "secret")
class ApiTest(unittest.TestCase):
    def setUp(self):
        api.jobs.clear()
        self.client = Client(headers={"host": "localhost"})

    def start(self, headers=TOKEN, **change):
        return self.client.post(URL, json.dumps({**SEARCH, **change}), "application/json", headers=headers)

    def wait(self, key):
        for _ in range(100):
            answer = self.client.get(f"{URL}{key}/", headers=TOKEN).json()
            if answer["status"] != "running":
                return answer
            time.sleep(0.02)
        self.fail("The search did not end")

    def test_token(self):
        self.assertEqual(self.start(headers={}).status_code, 401)
        self.assertEqual(self.client.get(URL + "abc/", headers={"Authorization": "Bearer no"}).status_code, 401)
        with patch.object(api, "API_TOKEN", ""), patch.object(api.settings, "DEBUG", False), \
                patch.object(api.settings, "ALLOWED_HOSTS", ["localhost"]):
            self.assertEqual(self.start().status_code, 401)

    def test_wrong_input(self):
        self.assertEqual(self.start(product="shoes").status_code, 422)
        self.assertEqual(self.start(level="extreme").status_code, 422)
        self.assertEqual(self.start(level=["low"]).status_code, 422)
        self.assertEqual(self.client.post(URL, "[]", "application/json", headers=TOKEN).status_code, 400)

    def test_private_links(self):
        for link in ("http://127.0.0.1/a", "http://169.254.169.254/latest/meta-data", "http://10.0.0.5/x", "http://[::1]/x",
                     "http:/127.0.0.1/a", "http:127.0.0.1/a", "http:\\\\127.0.0.1/a", "http://127.0.0.1\\@shop.example/a"):
            self.assertEqual(self.start(product=link).status_code, 422, link)

    def test_shop_links(self):
        address = [(None, None, None, "", ("8.8.8.8", 0))]
        with patch.object(pc.socket, "getaddrinfo", return_value=address), patch.object(pc, "compare", return_value=EMPTY) as compare:
            for link in ("https://www.shop.example/dp/B0?th=1#a", "https://shop.example", "http://shop.example:8080/a"):
                self.wait(self.start(product=f" {link} ").json()["id"])
                self.assertEqual(compare.call_args.args[0], link)

    def test_other_website_in_the_browser(self):
        with patch.object(api, "API_TOKEN", ""), patch.object(api.settings, "DEBUG", True), patch.object(pc, "compare", return_value=EMPTY):
            self.assertEqual(self.start(headers={"Origin": "https://other.example"}).status_code, 401)
            self.assertEqual(self.start(headers={}).status_code, 202)

    def test_result_has_plain_links(self):
        with patch.object(pc, "compare", return_value=EMPTY):
            answer = self.wait(self.start().json()["id"])
        self.assertEqual(answer["status"], "done")
        self.assertEqual(answer["result"]["unread"], [{"url": "https://shop.example/a?b=1&c=2", "name": "shop.example", "refused": False}])

    def test_page_that_cannot_be_read(self):
        with patch.object(pc, "compare", return_value=None):
            self.assertEqual(self.wait(self.start().json()["id"]), {"status": "failed", "messages": [], "error": pc.NOT_READABLE})

    def test_crash_shows_no_details(self):
        with patch.object(pc, "compare", side_effect=RuntimeError("secret path")), patch.object(pc.console, "print_exception"):
            self.assertNotIn("secret", self.wait(self.start().json()["id"])["error"])

    def test_too_many(self):
        api.jobs.update({str(n): {"status": "running", "messages": [], "runs": False} for n in range(api.MAX_WAITING)})
        self.assertEqual(self.start().status_code, 429)

    def test_unknown_search(self):
        self.assertEqual(self.client.get(URL + "nothing/", headers=TOKEN).status_code, 404)


if __name__ == "__main__":
    unittest.main()
