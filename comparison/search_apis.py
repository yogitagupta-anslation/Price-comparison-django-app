"""
Optional search APIs for price_compare.py.

Every API here is OFF until you put its key in the file .env.local
(copy .env.local.example to .env.local and fill in the keys you have).

See which APIs are on:      python -m comparison.search_apis
Test your keys for real:    python -m comparison.search_apis "iPhone 16 128GB"     (uses 1 or more searches per API)

APIs in the same group give almost the same data. So we normally try them one by one and
stop at the first one that works. This saves your free credits. (Level "ultra" runs them together.)
Which level uses which API: see LEVEL_APIS in price_compare.py.
Different groups run at the same time, each in its own worker (thread).

An API can have up to 9 keys: SERPAPI_API_KEY, SERPAPI_API_KEY_2, SERPAPI_API_KEY_3 ...
If a key has no credits left or is wrong, run_api() uses the next one. See ONE_ACCOUNT_ONLY below for the exceptions.

To see how much is left, or to add or replace a key, see developer.py.
"""

import hashlib
import inspect
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from comparison import countries

ROOT = Path(__file__).parent.parent         # the project folder
KEYS_FILE = ROOT / ".env.local"
HITS_FILE = ROOT / "api_hits.json"          # how often we called each API
INDIA = countries.get("IN")
DAILY_CALLS = 50                            # of each API, for all visitors together. Another number: DAILY_API_CALLS in .env.local
MAX_KEYS = 9                                # keys for one API

# THE ROTATION RULE. These providers forbid or limit several accounts for one user. So if the credits of a key are over,
# we do NOT use the next key of the same provider. We use the next provider.
# (A WRONG key may always be replaced by the next key, for every provider.)
ONE_ACCOUNT_ONLY = ("Serper", "Brave", "SearchApi")
LIMIT_PER_SECOND = ("Serper", "Brave")      # "too many calls" is over after a second here, so try once more


# =====================================================================
# KEYS
# =====================================================================
def load_keys():
    """Read lines like NAME=value from .env.local"""
    keys = {}
    if KEYS_FILE.exists():
        for line in KEYS_FILE.read_text(encoding="utf-8-sig").splitlines():
            name, sign, value = line.partition("=")
            if sign and not name.strip().startswith("#"):
                keys[name.strip()] = value.strip().strip("\"'")
    return keys


KEYS = load_keys()


this_thread = threading.local()     # .slot = which key this worker uses now. Every worker has its own


def slot_name(name, slot):
    """('SERPER_API_KEY', 1) -> 'SERPER_API_KEY'    ('SERPER_API_KEY', 2) -> 'SERPER_API_KEY_2'"""
    return name if slot == 1 else f"{name}_{slot}"


def read_key(name):
    return KEYS.get(name) or os.environ.get(name, "")


def key(name):
    """The key that this worker must use now. Normally the first one, see use_slot()."""
    return read_key(slot_name(name, getattr(this_thread, "slot", 1)))


@contextmanager
def use_slot(slot):
    """with use_slot(2): key("SERPER_API_KEY") gives SERPER_API_KEY_2"""
    before = getattr(this_thread, "slot", 1)
    this_thread.slot = slot
    try:
        yield
    finally:
        this_thread.slot = before


def slot_keys(needed_keys, slot):
    """(['SERPER_API_KEY'], 2) -> {'SERPER_API_KEY': 'the second key'}"""
    return {name: read_key(slot_name(name, slot)) for name in needed_keys}


def find_slots(needed_keys):
    """[1, 3] = there is a first and a third key. An API with 2 parts (login and password) needs both."""
    if not needed_keys:
        return [1]
    return [slot for slot in range(1, MAX_KEYS + 1) if all(slot_keys(needed_keys, slot).values())]


def fingerprint(keys):
    """{'SERPER_API_KEY': 'abc'} -> 'ba7816bf'. This is how our files name a key. Nobody can get the key back from it."""
    text = "\n".join(keys.values())
    return hashlib.sha256(text.encode()).hexdigest()[:8] if text else ""


# =====================================================================
# OUR TWO SMALL FILES (shown in developer mode)
# api_hits.json          how often we called each API
# api_keys_state.json    what we know about each key: its label, hits, and if it is finished or wrong
# =====================================================================
files_lock = threading.RLock()      # only one worker may use the files at a time. Never hold it while you call an API
NEW_KEY = {"label": "", "hits": {}, "state": "", "until": 0, "renews": ""}


def state_file():
    return HITS_FILE.with_name("api_keys_state.json")


def read_file(file):
    """A missing or broken file gives {}, so it never stops a search."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return {name: value for name, value in data.items() if isinstance(value, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def write_file(file, data):
    try:
        file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass            # the search is more important than our notes


def load_hits():
    """{'2026-12': {'Serper': 12}}"""
    with files_lock:
        return read_file(HITS_FILE)


def count_hits(api):
    return load_hits().get(time.strftime("%Y-%m"), {}).get(api, 0)


def add_hit(api, code=""):
    """Count one call of this API, and of this key (code = its fingerprint)."""
    month = time.strftime("%Y-%m")
    with files_lock:
        hits = load_hits()
        hits.setdefault(month, {})[api] = count_hits(api) + 1
        write_file(HITS_FILE, hits)
        if code:
            of_key = key_info(code)["hits"]
            change_key(code, hits={**of_key, month: of_key.get(month, 0) + 1})


def today_file():
    return HITS_FILE.with_name("api_hits_today.json")


def hits_today(api):
    return read_file(today_file()).get(time.strftime("%Y-%m-%d"), {}).get(api, 0)


def calls_per_day():
    limit = read_key("DAILY_API_CALLS")
    return int(limit) if limit.isdecimal() else DAILY_CALLS


def take_call(api):
    """Count one call of today. False = this API was already used enough today, so some credits stay for tomorrow."""
    with files_lock:
        today = time.strftime("%Y-%m-%d")
        hits = read_file(today_file()).get(today, {})
        if hits.get(api, 0) >= calls_per_day():
            return False
        write_file(today_file(), {today: {**hits, api: hits.get(api, 0) + 1}})
        return True


def load_state():
    """{'ba7816bf': {'label': 'Office', 'hits': {'2026-12': 3}, 'state': 'finished', 'until': 1798761600, 'renews': '2027-01-01'}}"""
    with files_lock:
        return {code: info for code, info in read_file(state_file()).items()
                if all(isinstance(info.get(name), type(value)) for name, value in NEW_KEY.items())}


def key_info(code):
    return load_state().get(code, NEW_KEY)


def change_key(code, **changes):
    """change_key('ba7816bf', label='Office')"""
    with files_lock:
        write_file(state_file(), {**load_state(), code: {**key_info(code), **changes}})


def forget_key(code):
    with files_lock:
        write_file(state_file(), {other: info for other, info in load_state().items() if other != code})


def key_state(code):
    """'finished' (no credits), 'invalid' (wrong key), or '' = can be used."""
    info = key_info(code)
    is_over = info["state"] == "finished" and time.time() >= info["until"]
    return "" if is_over else info["state"]


def finished_until(api, renews):
    """When to try a finished key again: on its renewal date, or tomorrow if we do not know the date."""
    now = datetime.now(timezone.utc)
    if api == "Brave":                      # always the first day of the next month
        renews = (now.replace(day=1) + timedelta(days=32)).strftime("%Y-%m-01")
    try:
        day = datetime.fromisoformat(renews)
        day = day if day.tzinfo else day.replace(tzinfo=timezone.utc)
    except ValueError:
        day = now
    return int((day if day > now else now + timedelta(days=1)).timestamp())


def mark_key(api, code, state):
    """Remember that a key is 'finished' or 'invalid', so the next search does not try it."""
    until = finished_until(api, key_info(code)["renews"]) if state == "finished" else 0
    change_key(code, state=state, until=until)


# =====================================================================
# HELPERS
# =====================================================================
class ApiError(Exception):
    """Something went wrong. The message never contains your key.
    kind: finished = no credits left, invalid = wrong key, no_access = the account may not use this API,
          busy = too many calls now, other. unclear = the provider was not clear, so ask how much is left."""

    def __init__(self, message, kind="other", unclear=False):
        super().__init__(message)
        self.kind, self.unclear = kind, unclear


MESSAGES = {"finished": "no credits left", "invalid": "key not accepted", "no_access": "no access to this API",
            "busy": "too many calls now", "other": "error"}

# Words in an error answer that tell exactly what is wrong: (website, words, kind)
ERROR_WORDS = (
    ("serpapi.com", "run out of searches", "finished"), ("serper.dev", "not enough credits", "finished"),
    ("brave.com", "quota_limited", "finished"), ("brave.com", "credit_exhausted", "finished"),
    ("brave.com", "usage_limit_exceeded", "finished"), ("brave.com", "rate_limited", "busy"),
    ("brave.com", "token_invalid", "invalid"),
    ("generativelanguage.google", "quota_exceeded", "finished"), ("generativelanguage.google", "api key not valid", "invalid"),
)
# What the number of an error means at each provider
ERROR_NUMBERS = {
    "serpapi.com": {403: "no_access", 429: "busy"},
    "openwebninja.com": {403: "no_access", 429: "finished"},
    "scrapingdog.com": {403: "no_access", 429: "busy"},
    "serper.dev": {403: "invalid", 429: "busy"},
}
UNCLEAR_NUMBERS = {402: "finished", 403: "no_access", 429: "busy"}         # our best guess for all others
DATAFORSEO_CODES = {40200: "finished", 40203: "finished", 40210: "finished", 40100: "invalid",
                    40104: "no_access", 40201: "no_access", 40207: "no_access", 40202: "busy", 40209: "busy"}


def find_problem(url, number, text):
    """An error answer -> ApiError: ('https://google.serper.dev/search', 400, 'Not enough credits') -> kind 'finished'"""
    for website, words, kind in ERROR_WORDS:
        if website in url and words in text.lower():
            return ApiError(f"{MESSAGES[kind]} ({number})", kind)
    known = next((numbers for website, numbers in ERROR_NUMBERS.items() if website in url), {})
    kind = known.get(number) or UNCLEAR_NUMBERS.get(number) or ("invalid" if number == 401 else "other")
    return ApiError(f"{MESSAGES[kind]} ({number})" if kind != "other" else f"error {number}", kind,
                    unclear=number in UNCLEAR_NUMBERS and number not in known)


def check_dataforseo(reply):
    """DataForSEO writes its errors inside the answer, also when the answer looks fine (200)."""
    try:
        data = reply.json()
        codes = [part.get("status_code", 20000) for part in [data, *(data.get("tasks") or [])]]
    except (ValueError, AttributeError):
        return
    for code in codes:
        if code == 40104:
            raise ApiError("verify your account on app.dataforseo.com first", "no_access")
        if code != 20000:
            kind = DATAFORSEO_CODES.get(code, "other")
            raise ApiError(f"{MESSAGES[kind]} ({code})", kind)


def call(method, url, **options):
    """Call an API and return its JSON answer."""
    try:
        reply = requests.request(method, url, timeout=40, **options)
    except requests.RequestException:
        raise ApiError("could not connect") from None       # hide the link, it can contain a key
    if "dataforseo.com" in url:
        check_dataforseo(reply)
    if not reply.ok:
        raise find_problem(url, reply.status_code, reply.text)
    try:
        return reply.json()
    except ValueError:
        raise ApiError("answer is not JSON") from None


def read_money(value, country="IN"):
    """'₹69,900.00' -> (69900.0, 'INR'). country tells which dollar a '$' is."""
    text = str(value or "")
    number = re.search(r"\d[\d,]*(\.\d+)?", text)
    return (float(number.group().replace(",", "")) if number else None), countries.read_currency(text, country)


def read_count(value):
    """'(3,294)' -> 3294 and '4.6K' -> 4600"""
    match = re.search(r"([\d,.]+)\s*([kKmM]?)", str(value or ""))
    if not match or not re.search(r"\d", match.group(1)):
        return 0
    number = float(match.group(1).replace(",", "").rstrip("."))
    return int(number * {"k": 1000, "m": 1000000}.get(match.group(2).lower(), 1))


def first_photo(photos):
    return photos[0] if isinstance(photos, list) and photos else photos


def make_offer(title, url, seller, price, currency="", mrp=None, stock="Unknown",
               rating=None, rating_count=None, country=INDIA, image=""):
    """Every API uses different names. Turn them all into the same simple dictionary."""
    amount, found_currency = read_money(price, country.code)
    return {"title": title or "", "url": (url or "").replace(" ", "%20"), "seller": seller or "", "price": amount,
            "currency": currency or found_currency, "mrp": read_money(mrp)[0], "stock": stock,
            "rating": read_money(rating)[0], "rating_count": read_count(rating_count),
            "image": image if str(image).startswith("http") else ""}         # some send the picture itself, that is too big


# =====================================================================
# GROUP 1: GOOGLE SHOPPING (many shops at once)
# =====================================================================
def openwebninja_shopping(query, country=INDIA):
    data = call("GET", "https://api.openwebninja.com/realtime-product-search/v2/search",
                headers={"x-api-key": key("OPENWEBNINJA_API_KEY")},
                params={"q": query, "country": country.google, "language": "en", "limit": 40}).get("data") or {}
    return [make_offer(item.get("product_title"), item.get("product_page_url"), item.get("store_name"),
                       item.get("price"), mrp=str(item.get("original_price") or "").split("off")[-1],   # "2% off₹1,64,900"
                       rating=item.get("product_rating"), rating_count=item.get("product_num_reviews"), country=country,
                       image=first_photo(item.get("product_photos")))
            for item in data.get("products") or []]


def serpapi_shopping(query, country=INDIA):
    data = call("GET", "https://serpapi.com/search",
                params={"engine": "google_shopping", "q": query, "gl": country.google, "hl": "en",
                        "api_key": key("SERPAPI_API_KEY")})
    return [make_offer(item.get("title"), item.get("product_link"), item.get("source"), item.get("price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"), country=country, image=item.get("thumbnail"))
            for item in data.get("shopping_results") or []]


def serper_shopping(query, country=INDIA):
    data = call("POST", "https://google.serper.dev/shopping",
                headers={"X-API-KEY": key("SERPER_API_KEY")}, json={"q": query, "gl": country.google})
    return [make_offer(item.get("title"), item.get("link"), item.get("source"), item.get("price"),
                       rating=item.get("rating"), rating_count=item.get("ratingCount"), country=country, image=item.get("imageUrl"))
            for item in data.get("shopping") or []]


def searchapi_shopping(query, country=INDIA):
    data = call("GET", "https://www.searchapi.io/api/v1/search",
                headers={"Authorization": f"Bearer {key('SEARCHAPI_API_KEY')}"},
                params={"engine": "google_shopping", "q": query, "gl": country.google, "hl": "en"})
    return [make_offer(item.get("title"), item.get("product_link"), item.get("seller"),
                       item.get("price"), mrp=item.get("original_price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"), country=country, image=item.get("thumbnail"))
            for item in data.get("shopping_results") or []]


def search1api_items(shop, query, **extra):
    """Search1API uses the same format for every shop."""
    data = call("GET", f"https://api.search1api.com/ecommerce/{shop}/search",
                headers={"Authorization": f"Bearer {key('SEARCH1API_KEY')}"},
                params={"query": query, **extra})
    offers = []
    for item in (data.get("data") or {}).get("items") or []:
        price = item.get("price") or {}
        offers.append(make_offer(item.get("title"), item.get("url"), (item.get("seller") or {}).get("name"),
                                 price.get("amount"), price.get("currency"),
                                 mrp=(item.get("original_price") or {}).get("amount"),
                                 rating=item.get("rating"),
                                 rating_count=item.get("ratings_count") or item.get("reviews_count"),
                                 image=item.get("image_url") or item.get("image")))
    return offers


def search1api_shopping(query, country=INDIA):
    return search1api_items("google_shopping", query, country=country.google)


def scrapingdog_shopping(query, country=INDIA):
    data = call("GET", "https://api.scrapingdog.com/google_shopping",
                params={"api_key": key("SCRAPINGDOG_API_KEY"), "query": query, "country": country.google})
    return [make_offer(item.get("title"), item.get("product_link"), item.get("source"), item.get("price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"), country=country, image=item.get("thumbnail"))
            for item in data.get("shopping_results") or []]


# =====================================================================
# GROUP 2: AMAZON
# =====================================================================
def amazon_creators(query, country=INDIA):
    """Official Amazon API. Needs an approved Associates account with recent sales in this country."""
    login_site = "api.amazon.com" if country.code == "US" else "api.amazon.co.uk"
    token = call("POST", f"https://{login_site}/auth/o2/token", json={
        "grant_type": "client_credentials", "scope": "creatorsapi::default",
        "client_id": key("AMAZON_CREDENTIAL_ID"), "client_secret": key("AMAZON_CREDENTIAL_SECRET")})
    data = call("POST", "https://creatorsapi.amazon/catalog/v1/searchItems",
                headers={"Authorization": f"Bearer {token.get('access_token')}",
                         "x-marketplace": f"www.{country.amazon}"},
                json={"keywords": query, "partnerTag": key("AMAZON_PARTNER_TAG"),
                      "marketplace": f"www.{country.amazon}",
                      "resources": ["itemInfo.title", "offersV2.listings.price",
                                    "offersV2.listings.availability"]})
    offers = []
    for item in (data.get("searchResult") or {}).get("items") or []:
        listing = ((item.get("offersV2") or {}).get("listings") or [{}])[0]
        money = (listing.get("price") or {}).get("money") or {}
        in_stock = (listing.get("availability") or {}).get("type") == "IN_STOCK"
        title = ((item.get("itemInfo") or {}).get("title") or {}).get("displayValue")
        offers.append(make_offer(title, item.get("detailPageURL"), country.amazon, money.get("amount"),
                                 money.get("currency"), stock="In stock" if in_stock else "Unknown"))
    return offers


def scrapingdog_amazon(query, country=INDIA):
    data = call("GET", "https://api.scrapingdog.com/amazon/search",
                params={"api_key": key("SCRAPINGDOG_API_KEY"), "domain": country.amazon.removeprefix("amazon."), "country": country.google,
                        "query": query, "page": 1})
    return [make_offer(item.get("title"), f"https://www.{country.amazon}/dp/{item['asin']}", country.amazon,
                       item.get("price_string"), mrp=item.get("old_price"),
                       rating=item.get("stars"), rating_count=item.get("total_reviews"), country=country, image=item.get("image"))
            for item in data.get("results") or [] if item.get("asin")]


def serpapi_amazon(query, country=INDIA):
    data = call("GET", "https://serpapi.com/search",
                params={"engine": "amazon", "k": query, "amazon_domain": country.amazon,
                        "api_key": key("SERPAPI_API_KEY")})
    return [make_offer(item.get("title"), f"https://www.{country.amazon}/dp/{item['asin']}", country.amazon,
                       item.get("price"), rating=item.get("rating"), rating_count=item.get("reviews"), country=country, image=item.get("thumbnail"))
            for item in data.get("organic_results") or [] if item.get("asin")]


def searchapi_amazon(query, country=INDIA):
    data = call("GET", "https://www.searchapi.io/api/v1/search",
                headers={"Authorization": f"Bearer {key('SEARCHAPI_API_KEY')}"},
                params={"engine": "amazon_search", "q": query, "amazon_domain": country.amazon})
    return [make_offer(item.get("title"), f"https://www.{country.amazon}/dp/{item['asin']}", country.amazon,
                       item.get("price"), mrp=item.get("original_price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"), country=country, image=item.get("thumbnail"))
            for item in data.get("organic_results") or [] if item.get("asin")]


# =====================================================================
# GROUP 3: FLIPKART
# =====================================================================
def flipkart_affiliate(query, country=INDIA):
    """Official Flipkart API. Read the warning about its terms in .env.local.example."""
    data = call("GET", "https://affiliate-api.flipkart.net/affiliate/1.0/search.json",
                headers={"Fk-Affiliate-Id": key("FLIPKART_AFFILIATE_ID"),
                         "Fk-Affiliate-Token": key("FLIPKART_AFFILIATE_TOKEN")},
                params={"query": query, "resultCount": 10})
    offers = []
    for product in data.get("products") or data.get("productInfoList") or []:
        item = product.get("productBaseInfoV1") or {}
        price = item.get("flipkartSellingPrice") or {}
        offers.append(make_offer(item.get("title"), item.get("productUrl"), "flipkart.com",
                                 price.get("amount"), price.get("currency"),
                                 mrp=(item.get("maximumRetailPrice") or {}).get("amount"),
                                 stock="In stock" if item.get("inStock") else "Out of stock"))
    return offers


def search1api_flipkart(query, country=INDIA):
    return search1api_items("flipkart", query)


# =====================================================================
# GROUP 4: NORMAL WEB SEARCH (gives links only, no prices)
# =====================================================================
def make_result(title, url):
    return {"title": title or "", "href": url or ""}


def brave_web(query, country=INDIA):
    code = "ALL" if country.code == "AE" else country.code         # Brave does not know the Emirates
    data = call("GET", "https://api.search.brave.com/res/v1/web/search",
                headers={"X-Subscription-Token": key("BRAVE_API_KEY"), "Accept": "application/json"},
                params={"q": query, "country": code, "count": 20})
    return [make_result(item.get("title"), item.get("url"))
            for item in (data.get("web") or {}).get("results") or []]


def serper_web(query, country=INDIA):
    data = call("POST", "https://google.serper.dev/search",
                headers={"X-API-KEY": key("SERPER_API_KEY")}, json={"q": query, "gl": country.google})
    return [make_result(item.get("title"), item.get("link")) for item in data.get("organic") or []]


def shop_of(item):
    """The website of a DataForSEO result. Its link is often 'https://google.com/goto?url=...', but the line above the title tells the shop:
    'https://www.croma.com › headphones' -> 'croma.com'"""
    found = re.match(r"(?:https?://)?(?:www\.)?([\w-]+(?:\.[\w-]+)+)", item.get("breadcrumb") or "")
    return found[1].lower() if found else ""


def dataforseo_web(query, country=INDIA):
    data = call("POST", "https://api.dataforseo.com/v3/serp/google/organic/live/advanced",
                auth=(key("DATAFORSEO_LOGIN"), key("DATAFORSEO_PASSWORD")),
                json=[{"keyword": query, "location_code": country.dataforseo, "language_code": "en"}])
    results = []
    for task in data.get("tasks") or []:
        for result in task.get("result") or []:
            for item in result.get("items") or []:
                if item.get("type", "organic") == "organic" and item.get("url"):
                    price = item.get("price") or {}         # the price that Google shows under the link. Not for every shop
                    exact = {} if price.get("is_price_range") or not price.get("current") else {"price": price["current"], "currency": price.get("currency"), "shop": shop_of(item)}
                    results.append({**make_result(item.get("title"), item["url"]), **exact})
    return results


def zenserp_web(query, country=INDIA):
    data = call("GET", "https://app.zenserp.com/api/v2/search",
                headers={"apikey": key("ZENSERP_API_KEY")}, params={"q": query, "gl": country.google})
    return [make_result(item.get("title"), item.get("url"))
            for item in data.get("organic") or [] if item.get("url")]


# =====================================================================
# ALL APIS: (name, function, keys it needs)
# =====================================================================
AMAZON_KEYS = ["AMAZON_CREDENTIAL_ID", "AMAZON_CREDENTIAL_SECRET", "AMAZON_PARTNER_TAG"]
PRICE_GROUPS = {
    "Google Shopping": [
        ("OpenWeb Ninja", openwebninja_shopping, ["OPENWEBNINJA_API_KEY"]),
        ("SerpApi", serpapi_shopping, ["SERPAPI_API_KEY"]),
        ("Serper", serper_shopping, ["SERPER_API_KEY"]),
        ("SearchApi", searchapi_shopping, ["SEARCHAPI_API_KEY"]),
        ("Search1API", search1api_shopping, ["SEARCH1API_KEY"]),
        ("Scrapingdog", scrapingdog_shopping, ["SCRAPINGDOG_API_KEY"]),
    ],
    "Amazon": [
        ("Amazon Creators API", amazon_creators, AMAZON_KEYS),
        ("Scrapingdog", scrapingdog_amazon, ["SCRAPINGDOG_API_KEY"]),
        ("SerpApi", serpapi_amazon, ["SERPAPI_API_KEY"]),
        ("SearchApi", searchapi_amazon, ["SEARCHAPI_API_KEY"]),
    ],
    "Flipkart": [
        ("Flipkart Affiliate", flipkart_affiliate, ["FLIPKART_AFFILIATE_ID", "FLIPKART_AFFILIATE_TOKEN"]),
        ("Search1API", search1api_flipkart, ["SEARCH1API_KEY"]),
    ],
}
GEMINI_KEYS = ["GEMINI_API_KEY"]          # only for photos, see vision.py
WEB_GROUP = [
    ("Brave", brave_web, ["BRAVE_API_KEY"]),
    ("Serper", serper_web, ["SERPER_API_KEY"]),
    ("DataForSEO", dataforseo_web, ["DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD"]),
    ("Zenserp", zenserp_web, ["ZENSERP_API_KEY"]),
]

def pick_apis(group, names):
    """Only the APIs with these names, in the order of the names."""
    by_name = {api[0]: api for api in group}
    return [by_name[name] for name in names]


def is_on(needed_keys):
    return bool(find_slots(needed_keys))


# =====================================================================
# RUN THE APIS, WITH THE RIGHT KEY
# =====================================================================
def ready_slots(name, needed_keys):
    """The keys to try, in this order: [2, 3] = key 1 is finished or wrong. The first one is "in use"."""
    ready = []
    for slot in find_slots(needed_keys):
        state = key_state(fingerprint(slot_keys(needed_keys, slot)))
        if state == "finished" and name in ONE_ACCOUNT_ONLY:
            break                           # see THE ROTATION RULE
        if not state:
            ready.append(slot)
    return ready


def find_kind(error, name, keys):
    """The kind of this error. If the provider was not clear, its free usage page tells if the credits are over."""
    if not error.unclear:
        return error.kind
    import developer                        # here and not at the top, because developer.py imports this file
    left = developer.ask_provider(name, keys).get("left")
    return "finished" if left is not None and left <= 0 else error.kind


def try_key(api, query, slot, log, again=True):
    """Run one API with one key. Returns (results, kind of problem). No problem = ''"""
    name, function, needed_keys = api
    keys = slot_keys(needed_keys, slot)
    title = f"[API: {name}] {query}\n   " + (f" Key {slot}:" if slot > 1 else "")
    if not take_call(name):
        log(f"{title} Skipped: the limit for today is reached.")
        return [], "limit"
    add_hit(name, fingerprint(keys))
    try:
        with use_slot(slot):
            results = function(query)
    except ApiError as error:
        log(f"{title} Failed: {error}")
        kind = find_kind(error, name, keys)
    except Exception as error:              # the API changed its format. Do not stop the others.
        log(f"{title} Failed: unexpected answer ({type(error).__name__})")
        return [], "other"
    else:
        log(f"{title} Returned {len(results)} results.")
        return results, ""

    if kind in ("finished", "invalid") and keys:
        mark_key(name, fingerprint(keys), kind)
    if kind == "busy" and again and name in LIMIT_PER_SECOND:
        time.sleep(1)
        return try_key(api, query, slot, log, again=False)
    return [], kind


def run_api(api, query, log):
    """Run one API safely. Returns (api name, results). A problem gives an empty list.
    If a key is finished or wrong, the next key is tried. Every key only once."""
    name, function, needed_keys = api
    slots = ready_slots(name, needed_keys)
    if not slots:
        log(f"[API: {name}] {query}\n    Skipped: no credits left, or the key is wrong.")
    for slot in slots:
        results, kind = try_key(api, query, slot, log)
        if kind not in ("finished", "invalid"):
            return name, results
        if kind == "finished" and name in ONE_ACCOUNT_ONLY:
            break                           # see THE ROTATION RULE
    return name, []


def with_country(api, country):
    """The same API, but its function already knows the country, so it only needs the query."""
    name, function, needed_keys = api
    if len(inspect.signature(function).parameters) == 1:        # this one is the same in every country
        return api
    return name, lambda query: function(query, country), needed_keys


def run_group(group, query, log, use_all=False, country="IN"):
    """Returns [(api name, results)].
    Normal:  try the APIs one by one and stop at the first one that returns something.
    use_all: run every API of the group at the same time (level "ultra")."""
    apis = [with_country(api, countries.get(country)) for api in group if is_on(api[2])]
    if use_all and apis:
        with ThreadPoolExecutor(max_workers=len(apis)) as pool:
            return list(pool.map(lambda api: run_api(api, query, log), apis))
    for api in apis:
        name, results = run_api(api, query, log)
        if results:
            return [(name, results)]
    return []


def limited_today(apis):
    """['Serper'] = the APIs of this level that we may not call any more today. apis = like in find_offers()"""
    groups = {**PRICE_GROUPS, "Web search": WEB_GROUP}
    used = {api[0] for name, names in apis.items() for api in pick_apis(groups[name], names) if is_on(api[2])}
    return sorted(name for name in used if hits_today(name) >= calls_per_day())


def find_offers(query, apis, log=print, use_all=False, country="IN"):
    """Get prices. The groups run at the same time.
    apis = the APIs of this level, like {"Amazon": ["Scrapingdog", "SerpApi"]}"""
    def offers_of(group_name):
        # An offer without a price can still have a rating
        return [{**offer, "source": name, "group": group_name}
                for name, results in run_group(pick_apis(PRICE_GROUPS[group_name], apis[group_name]),
                                               query, log, use_all, country)
                for offer in results if offer["price"] or offer["rating"]]

    is_india = countries.get(country).code == "IN"              # Flipkart only sells in India
    names = [name for name in PRICE_GROUPS if name in apis and (is_india or name != "Flipkart")]
    with ThreadPoolExecutor(max_workers=len(PRICE_GROUPS)) as pool:
        return [offer for offers in pool.map(offers_of, names) for offer in offers]


def offers_of_links(links):
    """Some web results already show a price. That helps for shops that do not let us read their page."""
    return [{**make_offer(link["title"], link["href"], link["shop"], link["price"], link["currency"]), "source": "Google search", "group": "Web search"}
            for link in links if link.get("price")]


def find_links(query, apis, log=print, use_all=False, country="IN"):
    """Get normal web search links. These are never saved, because Brave does not allow it."""
    group = pick_apis(WEB_GROUP, apis.get("Web search", []))
    return [link for name, results in run_group(group, query, log, use_all, country) for link in results
            if not link["href"].startswith("https://www.google.")]         # a Google page is not a shop


# =====================================================================
# RUN THIS FILE TO CHECK YOUR KEYS
# =====================================================================
def check_keys(query, country=INDIA):
    """Show which APIs are on. If a query is given, test each of them once."""
    for group_name, group in [*PRICE_GROUPS.items(), ("Web search", WEB_GROUP)]:
        print(f"\n{group_name}")
        for api in group:
            slots = find_slots(api[2])
            if not slots:
                print(f"  OFF  {api[0]}: add {', '.join(name for name in api[2] if not key(name))}")
            elif query:
                run_api(api, query, print)
            else:
                print(f"  ON   {api[0]}" + (f" ({len(slots)} keys)" if len(slots) > 1 else ""))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from comparison import search_apis      # the same copy that developer.py uses
    search_apis.check_keys(" ".join(sys.argv[1:]))
