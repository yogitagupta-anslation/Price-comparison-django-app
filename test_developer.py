"""Tests of the API keys page, with made-up keys and without internet:  python -m unittest test_developer"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django

django.setup()

from django.test import Client

import developer
from comparison import developer_views, search_apis

URL, KEY = "/developer/", "made-up-key-1234567"


class DeveloperPageTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = folder / ".env.local"           # so your real keys are never touched
        self.enterContext(patch.object(search_apis, "KEYS_FILE", self.file))
        self.enterContext(patch.object(search_apis, "HITS_FILE", folder / "hits.json"))
        self.enterContext(patch.dict(search_apis.KEYS, {"SERPAPI_API_KEY": KEY}, clear=True))
        self.enterContext(patch.dict(os.environ, {"DEVELOPER_PASSWORD": ""}))
        self.answer = {"total_searches_left": 40, "searches_per_month": 250, "plan_renewal_date": "2099-01-05"}
        self.call = self.enterContext(patch.object(developer, "call", side_effect=lambda *a, **b: self.answer))
        self.client = Client(headers={"host": "localhost"})

    def text(self, address=URL):
        return self.client.get(address).content.decode()

    def test_page_opens_without_asking_the_providers(self):
        self.assertIn("Checking", self.text())
        self.call.assert_not_called()

    def test_usage(self):
        search_apis.HITS_FILE.write_text('{"2020-01": {"SerpApi": 5}}', encoding="utf-8")
        search_apis.add_hit("SerpApi")
        page = self.text(URL + "usage/")
        for part in ("...4567", "6 in total", "5 Jan 2099", "of 250", "--left: 16%"):
            self.assertIn(part, page)
        self.assertNotIn(KEY, page)

    def test_browser_gets_the_newest_design(self):
        self.assertRegex(self.text(), r"style\.css\?v=\d+")
        self.assertIn('comparison/icons/check.json"', self.text())

    def test_modes(self):
        self.assertEqual(developer_views.used_in("Serper"), ["Medium", "High", "Ultra"])
        self.assertEqual(developer_views.used_in("SerpApi"), ["Medium (backup)", "High", "Ultra"])
        self.assertEqual(developer_views.used_in("Brave"), [])

    def test_renew_text(self):
        row = {"api": "SearchApi", "renews": None}
        self.assertEqual(developer_views.renew_text(row), "The provider does not show a date")
        self.assertIn("already over", developer_views.renew_text({**row, "renews": "2020-01-05T00:00:00Z"}))

    def test_new_key(self):
        reply = self.client.post(URL + "key/", {"api": "SerpApi", "SERPAPI_API_KEY": "another-key-7654321"})
        self.assertTrue(reply.json()["saved"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "SERPAPI_API_KEY=another-key-7654321\n")
        self.assertNotIn("another-key", reply.content.decode())
        self.assertFalse(self.client.post(URL + "key/", {"api": "nothing"}).json()["saved"])

    def act(self, **fields):
        return self.client.post(URL + "key/", {"api": "SerpApi", **fields}).json()

    def test_several_keys(self):
        """Add, rename, test and remove. The page shows every key, but never a full one."""
        self.assertTrue(self.act(action="add", SERPAPI_API_KEY="another-key-7654321")["saved"])
        self.assertTrue(self.act(action="rename", slot="2", label="<b>Office</b>")["saved"])
        page = self.text(URL + "usage/")
        for part in ("...4567", "...4321", "Key 1", "&lt;b&gt;Office", 'data-slot="2"', "Add another key"):
            self.assertIn(part, page)
        self.assertEqual(page.count("In use"), 1)
        for full_key in (KEY, "another-key"):
            self.assertNotIn(full_key, page + self.text())
        self.assertIn("Left: 40", self.act(action="test", slot="2")["message"])
        self.assertTrue(self.act(action="remove", slot="2")["saved"])
        self.assertNotIn("another-key", self.file.read_text(encoding="utf-8"))
        for wrong in ({"action": "remove", "slot": "2"}, {"action": "remove", "slot": "x"}, {"action": "sell"}, {"action": "test", "api": "nothing"}):
            self.assertFalse(self.act(**wrong)["saved"])

    def test_finished_and_wrong_keys(self):
        search_apis.KEYS.update({"SERPAPI_API_KEY_2": "another-key-7654321", "SERPER_API_KEY": "serper-key-7777777"})
        self.answer["total_searches_left"] = 0
        search_apis.mark_key("Serper", search_apis.fingerprint({"SERPER_API_KEY": "serper-key-7777777"}), "invalid")
        page = self.text(URL + "usage/")
        self.assertEqual((page.count("Finished</span>"), page.count("Wrong key</span>"), page.count("In use")), (2, 1, 0))
        self.assertEqual(page.count("does not allow several accounts"), 1)           # Serper yes, SerpApi no
        self.assertIn("Image search (Ultra)", page)

    def test_who_may_open_it(self):
        self.assertEqual(self.client.get(URL, REMOTE_ADDR="192.168.1.5").status_code, 404)
        strict = Client(enforce_csrf_checks=True, headers={"host": "localhost"})
        self.assertEqual(strict.post(URL + "key/", {"api": "SerpApi", "SERPAPI_API_KEY": "x"}).status_code, 403)
        self.assertEqual(self.client.get(URL + "key/").status_code, 405)

    def test_password(self):
        search_apis.KEYS["DEVELOPER_PASSWORD"] = "open sesame"
        for address in (URL, URL + "usage/"):
            self.assertEqual(self.client.get(address).status_code, 403)
        self.assertEqual(self.client.post(URL + "key/", {"api": "SerpApi", "SERPAPI_API_KEY": "x"}).status_code, 403)
        with patch.object(developer_views.time, "sleep"):
            self.assertEqual(self.client.post(URL + "login/", {"password": "wrong"}).status_code, 403)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.post(URL + "login/", {"password": "open sesame"}).status_code, 302)
        self.assertEqual(self.client.get(URL).status_code, 200)


if __name__ == "__main__":
    unittest.main()
