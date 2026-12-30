"""
Tests of several keys for one API, and of the countries in the APIs. No internet, no real keys:
    python test_keys.py
"""

import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
import django

django.setup()
logging.disable()

import developer as dev
from comparison import countries
from comparison import search_apis as apis

FOLDER = Path(tempfile.mkdtemp())
apis.KEYS_FILE = FOLDER / ".env.local"              # never touch your real keys
apis.HITS_FILE = FOLDER / "api_hits.json"           # api_keys_state.json is next to it
for name in [name for name in os.environ if name.startswith(tuple(needed[0] for needed in dev.all_apis().values()))]:
    del os.environ[name]
ONE, TWO, THREE = "made-up-key-one-1111", "made-up-key-two-2222", "made-up-key-three-3333"
SERPAPI = ("SerpApi", apis.serpapi_shopping, ["SERPAPI_API_KEY"])
SERPER = ("Serper", apis.serper_web, ["SERPER_API_KEY"])
SHOP = {"title": "A", "price": "₹500", "source": "Croma", "product_link": "u"}
GOOD = {"shopping_results": [SHOP], "organic": [{"title": "A", "link": "u", "url": "u"}]}
NO_CREDITS = (429, {"error": "Your account has run out of searches."})


class Reply:
    """What a provider sends back."""
    def __init__(self, number, data):
        self.status_code, self.ok, self.text, self.data = number, number < 400, json.dumps(data), data

    def json(self):
        return self.data


@contextmanager
def fake_internet(answer, **keys):
    """answer(address, everything that was sent) -> (number, data). Gives the list of all calls and an empty start."""
    for file in (apis.KEYS_FILE, apis.HITS_FILE, apis.state_file()):
        file.unlink(missing_ok=True)
    calls = []

    def request(method, url, **sent):
        calls.append((url, sent))
        return Reply(*answer(url, str(sent)))
    with patch.object(apis.requests, "request", request), patch.object(apis, "KEYS", keys), patch.object(apis.time, "sleep"):
        yield calls


def quiet(text):
    pass


def code(value, name="SERPAPI_API_KEY"):
    return apis.fingerprint({name: value})


def kind_of(url, number, data):
    """The kind of problem that call() finds in this answer. '' = no problem."""
    with fake_internet(lambda address, sent: (number, data)):
        try:
            apis.call("GET", url)
        except apis.ApiError as error:
            return error.kind
    return ""


# ---------- Which key ----------
def test_finished_key_gives_the_next_key():
    lines = []
    with fake_internet(lambda url, sent: NO_CREDITS if ONE in sent else (200, GOOD), SERPAPI_API_KEY=ONE, SERPAPI_API_KEY_3=THREE) as calls:
        assert len(apis.run_api(SERPAPI, "x", lines.append)[1]) == 1
        assert [ONE in str(sent) for url, sent in calls] == [True, False]
        apis.run_api(SERPAPI, "x", lines.append)
        assert len(calls) == 3                          # the finished key is not tried again
        assert apis.count_hits("SerpApi") == 3 and list(apis.key_info(code(THREE))["hits"].values()) == [2]
        for text in ("\n".join(lines), apis.state_file().read_text(encoding="utf-8")):
            assert "made-up-key" not in text


def test_wrong_key_is_skipped():
    for api, name in ((SERPAPI, "SERPAPI_API_KEY"), (SERPER, "SERPER_API_KEY")):        # also for Serper
        wrong = (403 if api is SERPER else 401, {"message": "Unauthorized."})
        with fake_internet(lambda url, sent: wrong if ONE in sent else (200, GOOD), **{name: ONE, name + "_2": TWO}) as calls:
            assert apis.run_api(api, "x", quiet)[1]
            assert apis.key_state(code(ONE)) == "invalid" and len(calls) == 2
            assert apis.ready_slots(api[0], api[2]) == [2]


def test_one_account_only():
    """Serper has no credits: the next PROVIDER is used, never key 2."""
    keys = {"SERPER_API_KEY": ONE, "SERPER_API_KEY_2": TWO, "ZENSERP_API_KEY": THREE}
    group = [SERPER, ("Zenserp", apis.zenserp_web, ["ZENSERP_API_KEY"])]
    with fake_internet(lambda url, sent: (400, {"message": "Not enough credits"}) if "serper" in url else (200, GOOD), **keys) as calls:
        for number in range(2):                         # also in the next search
            assert apis.run_group(group, "x", quiet)[0][0] == "Zenserp"
        assert TWO not in str(calls) and len(calls) == 3
        assert apis.ready_slots("Serper", SERPER[2]) == []
    for name in ("Brave", "SearchApi"):
        assert name in apis.ONE_ACCOUNT_ONLY


def test_busy_and_no_access_do_not_rotate():
    for number in (403, 429):
        with fake_internet(lambda url, sent: (number, {}), SERPAPI_API_KEY=ONE, SERPAPI_API_KEY_2=TWO) as calls:
            assert apis.run_api(SERPAPI, "x", quiet)[1] == [] and len(calls) == 1
            assert apis.ready_slots("SerpApi", SERPAPI[2]) == [1, 2]


def test_busy_for_a_second():
    """Too many calls in one second: wait, then the same key once more."""
    brave, answers = ("Brave", apis.brave_web, ["BRAVE_API_KEY"]), [(429, {"error": {"code": "RATE_LIMITED"}})] * 2
    good = (200, {"web": {"results": [{"title": "A", "url": "u"}]}})
    for replies, results, calls_wanted in ((answers[:1] + [good], 1, 2), (answers + [good], 0, 2)):
        replies = iter(replies)
        with fake_internet(lambda url, sent: next(replies), BRAVE_API_KEY=ONE, BRAVE_API_KEY_2=TWO) as calls:
            assert len(apis.run_api(brave, "x", quiet)[1]) == results
            assert len(calls) == calls_wanted and TWO not in str(calls)


def test_every_key_only_once():
    with fake_internet(lambda url, sent: NO_CREDITS, SERPAPI_API_KEY=ONE, SERPAPI_API_KEY_2=TWO, SERPAPI_API_KEY_3=THREE) as calls:
        apis.run_api(SERPAPI, "x", quiet)
        apis.run_api(SERPAPI, "x", quiet)
        assert len(calls) == 3


def test_workers_do_not_mix_keys():
    """20 workers at the same time, each with its own key. The barrier makes them all wait inside."""
    barrier, seen = threading.Barrier(20, timeout=5), []

    def worker(slot):
        with apis.use_slot(slot):
            barrier.wait()
            seen.append((slot, apis.key("SERPAPI_API_KEY")))
    keys = {apis.slot_name("SERPAPI_API_KEY", slot): f"key-{slot}" for slot in range(1, 10)}
    with patch.object(apis, "KEYS", keys):
        with apis.ThreadPoolExecutor(20) as pool:
            list(pool.map(worker, [number % 9 + 1 for number in range(20)]))
        assert len(seen) == 20 and all(value == f"key-{slot}" for slot, value in seen)
        assert apis.key("SERPAPI_API_KEY") == "key-1"


def test_ultra_with_a_finished_key():
    """All APIs together. SerpApi must go on with key 2, all others stay at key 1."""
    keys = {"SERPAPI_API_KEY": ONE, "SERPAPI_API_KEY_2": TWO, "SEARCHAPI_API_KEY": THREE, "SERPER_API_KEY": THREE}
    with fake_internet(lambda url, sent: NO_CREDITS if ONE in sent else (200, {**GOOD, "shopping": [SHOP], "organic_results": [{**SHOP, "asin": "B1"}]}),
                       **keys) as calls:
        names = {"Google Shopping": ["SerpApi", "Serper", "SearchApi"], "Amazon": ["SerpApi", "SearchApi"]}
        offers = apis.find_offers("x", names, quiet, use_all=True)
        assert len(offers) == 5
        assert all((TWO in str(sent) or ONE in str(sent)) == ("serpapi.com" in url) for url, sent in calls)


def test_two_part_keys():
    needed = ["DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD"]
    api = ("DataForSEO", apis.dataforseo_web, needed)
    good = {"status_code": 20000, "tasks": [{"status_code": 20000, "result": [{"items": [{"title": "A", "url": "u"}]}]}]}
    empty = {"status_code": 20000, "tasks": [{"status_code": 40200, "result": None}]}
    keys = {"DATAFORSEO_LOGIN": "a@b.c", "DATAFORSEO_PASSWORD": ONE, "DATAFORSEO_LOGIN_2": "only half", "DATAFORSEO_LOGIN_3": "d@e.f",
            "DATAFORSEO_PASSWORD_3": THREE}
    with fake_internet(lambda url, sent: (200, empty) if ONE in sent else (200, good), **keys) as calls:
        assert apis.find_slots(needed) == [1, 3]        # key 2 has no password
        assert apis.run_api(api, "x", quiet)[1] == [{"title": "A", "href": "u"}]
        assert [sent["auth"] for url, sent in calls] == [("a@b.c", ONE), ("d@e.f", THREE)]


# ---------- What went wrong ----------
def test_kinds():
    serpapi, brave, dataforseo = "https://serpapi.com/search", "https://api.search.brave.com/res", "https://api.dataforseo.com/v3/x"
    ninja, dog, zenserp, serper = ("https://api.openwebninja.com/x", "https://api.scrapingdog.com/x", "https://app.zenserp.com/x", "https://google.serper.dev/x")
    for url, number, data, kind in (
            (serpapi, *NO_CREDITS, "finished"), (serpapi, 429, {"error": "too fast"}, "busy"), (serpapi, 401, {}, "invalid"), (serpapi, 403, {}, "no_access"),
            (serpapi, 200, {"title": "run out of searches"}, ""), (serpapi, 500, {}, "other"),
            (ninja, 429, {}, "finished"), (ninja, 401, {}, "invalid"), (ninja, 403, {}, "no_access"),
            (brave, 429, {"code": "QUOTA_LIMITED"}, "finished"), (brave, 402, {"code": "CREDIT_EXHAUSTED"}, "finished"),
            (brave, 402, {"code": "USAGE_LIMIT_EXCEEDED"}, "finished"), (brave, 429, {"code": "RATE_LIMITED"}, "busy"),
            (brave, 422, {"code": "SUBSCRIPTION_TOKEN_INVALID"}, "invalid"),
            (dataforseo, 402, {}, "finished"), (dataforseo, 401, {}, "invalid"), (dataforseo, 401, {"status_code": 40100}, "invalid"),
            (dataforseo, 403, {"status_code": 40104}, "no_access"), (dataforseo, 200, {"status_code": 40210}, "finished"),
            (dataforseo, 200, {"status_code": 20000, "tasks": [{"status_code": 40203}]}, "finished"),
            (dataforseo, 200, {"status_code": 20000, "tasks": [{"status_code": 40201}]}, "no_access"),
            (dataforseo, 200, {"status_code": 20000, "tasks": [{"status_code": 40202}]}, "busy"),
            (dataforseo, 200, {"status_code": 20000, "tasks": [{"status_code": 40501}]}, "other"),
            (dog, 401, {}, "invalid"), (dog, 403, {}, "no_access"), (dog, 429, {}, "busy"),
            (zenserp, 403, {}, "no_access"), (serper, 400, {"message": "Not enough credits"}, "finished"), (serper, 400, {}, "other"), (serper, 403, {}, "invalid")):
        assert kind_of(url, number, data) == kind, (url, number, data)


def test_unclear_error_asks_the_free_page():
    """Zenserp sends 403 for no credits and for other problems. Its free status page tells which one it is."""
    api = ("Zenserp", apis.zenserp_web, ["ZENSERP_API_KEY"])
    for left, slots in ((0, [2]), (30, [1, 2])):
        def answer(url, sent):
            return (200, {"remaining_requests": left}) if "status" in url else (403, {}) if ONE in sent else (200, GOOD)
        with fake_internet(answer, ZENSERP_API_KEY=ONE, ZENSERP_API_KEY_2=TWO) as calls:
            assert bool(apis.run_api(api, "x", quiet)[1]) == (left == 0)
            assert apis.ready_slots("Zenserp", api[2]) == slots and "status" in calls[1][0]


# ---------- What we remember ----------
def test_state_is_over_after_a_while():
    with fake_internet(lambda url, sent: NO_CREDITS, SERPAPI_API_KEY=ONE):
        apis.run_api(SERPAPI, "x", quiet)
        assert abs(apis.key_info(code(ONE))["until"] - time.time() - 24 * 3600) < 60
        apis.change_key(code(ONE), until=int(time.time()) - 1)
        assert apis.ready_slots("SerpApi", SERPAPI[2]) == [1]
        apis.change_key(code(ONE), state="invalid")     # a wrong key stays wrong
        assert apis.ready_slots("SerpApi", SERPAPI[2]) == []


def test_until_the_renewal_date():
    assert apis.finished_until("SerpApi", "2099-01-05") == datetime(2099, 1, 5, tzinfo=timezone.utc).timestamp()
    for unknown in ("", "2020-01-05", "soon"):
        assert abs(apis.finished_until("SerpApi", unknown) - time.time() - 24 * 3600) < 60
    day = datetime.fromtimestamp(apis.finished_until("Brave", ""), timezone.utc)
    assert (day.day, day.hour) == (1, 0) and 0 < day.timestamp() - time.time() < 32 * 24 * 3600


def test_broken_files():
    for text in ("{", "[]", '{"x": 1}', json.dumps({code(ONE): {"state": ["finished"]}}), json.dumps({time.strftime("%Y-%m"): []})):
        with fake_internet(lambda url, sent: (200, GOOD), SERPAPI_API_KEY=ONE):
            apis.HITS_FILE.write_text(text, encoding="utf-8")
            apis.state_file().write_text(text, encoding="utf-8")
            assert apis.run_api(SERPAPI, "x", quiet)[1], text
            assert apis.count_hits("SerpApi") == 1


def test_no_lock_during_a_call():
    """Another worker must be able to use the files while a provider is thinking."""
    def answer(url, sent):
        worker = threading.Thread(target=apis.load_state, daemon=True)
        worker.start()
        worker.join(2)
        assert not worker.is_alive()
        return 200, {**GOOD, "total_searches_left": 5}
    with fake_internet(answer, SERPAPI_API_KEY=ONE):
        assert apis.run_api(SERPAPI, "x", quiet)[1]
        assert dev.check_key("SerpApi", 1)["left"] == 5
        assert dev.update_keys("SerpApi", {"SERPAPI_API_KEY": TWO}, None)[0]


# ---------- Developer mode ----------
def test_add_rename_and_remove():
    with fake_internet(lambda url, sent: (200, {"total_searches_left": 40}), SERPAPI_API_KEY=ONE, SERPAPI_API_KEY_3=THREE):
        assert dev.update_keys("SerpApi", {"SERPAPI_API_KEY": TWO}, None)[0]
        assert apis.KEYS["SERPAPI_API_KEY_2"] == TWO                                    # the first free place
        assert not dev.update_keys("SerpApi", {"SERPAPI_API_KEY": THREE}, None)[0]      # already there
        assert dev.rename_key("SerpApi", 2, " Office ")[0] and not dev.rename_key("SerpApi", 2, TWO)[0] and not dev.rename_key("SerpApi", 7, "a")[0]
        assert dev.update_keys("SerpApi", {"SERPAPI_API_KEY": "made-up-new-4444"}, 2)[0]
        assert dev.check_key("SerpApi", 2)["label"] == "Office" and code(TWO) not in apis.load_state()

        assert dev.remove_key("SerpApi", 2)[0] and not dev.remove_key("SerpApi", 2)[0]
        assert apis.find_slots(SERPAPI[2]) == [1, 3] and "4444" not in apis.KEYS_FILE.read_text(encoding="utf-8")
        assert code("made-up-new-4444") not in apis.load_state()
        assert [key["in_use"] for key in dev.check_api("SerpApi")["keys"]] == [True, False]


def test_nine_keys():
    with fake_internet(lambda url, sent: (200, {"total_searches_left": 40})):
        with apis.ThreadPoolExecutor(10) as pool:       # all at once: no key may take the place of another one
            saved = list(pool.map(lambda number: dev.update_keys("SerpApi", {"SERPAPI_API_KEY": f"key-{number}"}, None)[0], range(10)))
        assert saved.count(True) == 9 and len(set(apis.KEYS.values())) == 9


def test_key_check_repairs_the_state():
    """The dashboard sees 0 left, and later new credits."""
    answer = {"total_searches_left": 0, "searches_per_month": 250, "plan_renewal_date": "2099-01-05"}
    with fake_internet(lambda url, sent: (200, answer), SERPAPI_API_KEY=ONE):
        assert dev.check_api("SerpApi")["status"] == "Finished" and apis.ready_slots("SerpApi", SERPAPI[2]) == []
        assert apis.key_info(code(ONE))["until"] == datetime(2099, 1, 5, tzinfo=timezone.utc).timestamp()
        answer["total_searches_left"] = 200
        assert dev.test_key("SerpApi", 1)[0] and apis.ready_slots("SerpApi", SERPAPI[2]) == [1]


def test_key_test_is_free():
    """Serper has no free page, so Test does not call it at all."""
    with fake_internet(lambda url, sent: (400, {"message": "Not enough credits"}), SERPER_API_KEY=ONE) as calls:
        apis.run_api(SERPER, "x", quiet)
        assert dev.test_key("Serper", 1)[0] and len(calls) == 1
        assert apis.ready_slots("Serper", SERPER[2]) == [1]         # you have new credits: the next search tries it


# ---------- Countries ----------
def test_country_in_every_api():
    wanted = {"IN": ("in", "amazon.in", "in", 2356), "US": ("us", "amazon.com", "com", 2840),
              "GB": ("gb", "amazon.co.uk", "co.uk", 2826), "AE": ("ae", "amazon.ae", "ae", 2784)}
    for name, (google, amazon, domain, number) in wanted.items():
        country = countries.get(name)

        def sent_by(function):
            with fake_internet(lambda url, sent: (200, {})) as calls:
                function("x", country)
            return calls[-1][1].get("params") or calls[-1][1]["json"]
        for function in (apis.serpapi_shopping, apis.serper_shopping, apis.searchapi_shopping, apis.serper_web, apis.zenserp_web):
            assert sent_by(function)["gl"] == google, function.__name__
        for function in (apis.openwebninja_shopping, apis.search1api_shopping, apis.scrapingdog_shopping, apis.scrapingdog_amazon):
            assert sent_by(function)["country"] == google, function.__name__
        assert sent_by(apis.serpapi_amazon)["amazon_domain"] == sent_by(apis.searchapi_amazon)["amazon_domain"] == amazon
        assert sent_by(apis.scrapingdog_amazon)["domain"] == domain
        assert sent_by(apis.amazon_creators)["marketplace"] == f"www.{amazon}"
        assert sent_by(apis.dataforseo_web)[0]["location_code"] == number
        assert sent_by(apis.brave_web)["country"] == ("ALL" if name == "AE" else name)


def test_country_of_offers():
    dollar = {"organic_results": [{"title": "A", "asin": "B1", "price": "$1,299.50"}]}
    with fake_internet(lambda url, sent: (200, dollar), SERPAPI_API_KEY=ONE):
        offer = apis.find_offers("x", {"Amazon": ["SerpApi"]}, quiet, country="US")[0]
    assert (offer["price"], offer["currency"], offer["seller"], offer["url"]) == (1299.5, "USD", "amazon.com", "https://www.amazon.com/dp/B1")
    for text, name, answer in (("£999", "GB", (999, "GBP")), ("AED 1,299", "AE", (1299, "AED")), ("₹69,900", "US", (69900, "INR"))):
        assert apis.read_money(text, name) == answer


def test_flipkart_only_in_india():
    for name, count in (("IN", 1), ("US", 0), ("AE", 0)):
        with fake_internet(lambda url, sent: (200, {}), SEARCH1API_KEY=ONE) as calls:
            apis.find_offers("x", {"Flipkart": ["Search1API"]}, quiet, country=name)
            assert len(calls) == count


if __name__ == "__main__":
    tests = [(name, test) for name, test in list(globals().items()) if name.startswith("test_")]
    failed = 0
    for name, test in tests:
        try:
            test()
            print("PASS", name)
        except Exception as error:
            failed += 1
            print("FAIL", name, type(error).__name__, error)
    print(f"{len(tests) - failed} of {len(tests)} tests passed")
    raise SystemExit(failed > 0)
