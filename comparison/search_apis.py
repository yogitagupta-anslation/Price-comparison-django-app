"""
Optional search APIs for price_compare.py.

Every API here is OFF until you put its key in the file .env.local
(copy .env.local.example to .env.local and fill in the keys you have).

See which APIs are on:      python comparison/search_apis.py
Test your keys for real:    python comparison/search_apis.py "iPhone 16 128GB"     (uses 1 or more searches per API)

APIs in the same group give almost the same data. So we normally try them one by one and
stop at the first one that works. This saves your free credits. (Level "ultra" runs them together.)
Which level uses which API: see LEVEL_APIS in price_compare.py.
Different groups run at the same time, each in its own worker (thread).

To see how much is left, or to replace a key, see developer.py.
"""

import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).parent.parent         # the project folder
KEYS_FILE = ROOT / ".env.local"
HITS_FILE = ROOT / "api_hits.json"          # how often we called each API
COUNTRY = "in"                  # India
AMAZON_SITE = "amazon.in"
DATAFORSEO_COUNTRY = 2356       # DataForSEO's number for India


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


def key(name):
    return KEYS.get(name) or os.environ.get(name, "")


# =====================================================================
# COUNT OUR HITS (shown in developer mode)
# =====================================================================
hits_lock = threading.Lock()        # only one worker may change the file at a time


def load_hits():
    """{'2026-12': {'Serper': 12}}"""
    try:
        return json.loads(HITS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):       # no file yet, or a broken one
        return {}


def count_hits(api):
    return load_hits().get(time.strftime("%Y-%m"), {}).get(api, 0)


def add_hit(api):
    with hits_lock:
        hits = load_hits()
        month = hits.setdefault(time.strftime("%Y-%m"), {})
        month[api] = month.get(api, 0) + 1
        HITS_FILE.write_text(json.dumps(hits, indent=2), encoding="utf-8")


# =====================================================================
# HELPERS
# =====================================================================
class ApiError(Exception):
    """Something went wrong. The message never contains your key."""


def call(method, url, **options):
    """Call an API and return its JSON answer."""
    try:
        reply = requests.request(method, url, timeout=40, **options)
    except requests.RequestException:
        raise ApiError("could not connect") from None       # hide the link, it can contain a key
    if "40104" in reply.text[:300] and "dataforseo" in url:
        raise ApiError("verify your account on app.dataforseo.com first")
    if reply.status_code in (401, 403) or "TOKEN_INVALID" in reply.text[:300]:     # 2nd one is Brave
        raise ApiError(f"key not accepted, or no access to this API ({reply.status_code})")
    if reply.status_code in (402, 429):
        raise ApiError(f"no credits left, or too many calls ({reply.status_code})")
    if not reply.ok:
        raise ApiError(f"error {reply.status_code}")
    try:
        return reply.json()
    except ValueError:
        raise ApiError("answer is not JSON") from None


def read_money(value):
    """'₹69,900.00' -> (69900.0, 'INR')"""
    text = str(value or "")
    number = re.search(r"\d[\d,]*(\.\d+)?", text)
    currency = ""
    for sign, name in (("₹", "INR"), ("Rs", "INR"), ("INR", "INR"), ("$", "USD"), ("£", "GBP"), ("€", "EUR")):
        if sign in text:
            currency = name
            break
    return (float(number.group().replace(",", "")) if number else None), currency


def read_count(value):
    """'(3,294)' -> 3294 and '4.6K' -> 4600"""
    match = re.search(r"([\d,.]+)\s*([kKmM]?)", str(value or ""))
    if not match or not re.search(r"\d", match.group(1)):
        return 0
    number = float(match.group(1).replace(",", "").rstrip("."))
    return int(number * {"k": 1000, "m": 1000000}.get(match.group(2).lower(), 1))


def make_offer(title, url, seller, price, currency="", mrp=None, stock="Unknown",
               rating=None, rating_count=None):
    """Every API uses different names. Turn them all into the same simple dictionary."""
    amount, found_currency = read_money(price)
    return {"title": title or "", "url": (url or "").replace(" ", "%20"), "seller": seller or "", "price": amount,
            "currency": currency or found_currency, "mrp": read_money(mrp)[0], "stock": stock,
            "rating": read_money(rating)[0], "rating_count": read_count(rating_count)}


# =====================================================================
# GROUP 1: GOOGLE SHOPPING (many shops at once)
# =====================================================================
def openwebninja_shopping(query):
    data = call("GET", "https://api.openwebninja.com/realtime-product-search/v2/search",
                headers={"x-api-key": key("OPENWEBNINJA_API_KEY")},
                params={"q": query, "country": COUNTRY, "language": "en", "limit": 40}).get("data") or {}
    return [make_offer(item.get("product_title"), item.get("product_page_url"), item.get("store_name"),
                       item.get("price"), mrp=str(item.get("original_price") or "").split("off")[-1],   # "2% off₹1,64,900"
                       rating=item.get("product_rating"), rating_count=item.get("product_num_reviews"))
            for item in data.get("products") or []]


def serpapi_shopping(query):
    data = call("GET", "https://serpapi.com/search",
                params={"engine": "google_shopping", "q": query, "gl": COUNTRY, "hl": "en",
                        "api_key": key("SERPAPI_API_KEY")})
    return [make_offer(item.get("title"), item.get("product_link"), item.get("source"), item.get("price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"))
            for item in data.get("shopping_results") or []]


def serper_shopping(query):
    data = call("POST", "https://google.serper.dev/shopping",
                headers={"X-API-KEY": key("SERPER_API_KEY")}, json={"q": query, "gl": COUNTRY})
    return [make_offer(item.get("title"), item.get("link"), item.get("source"), item.get("price"),
                       rating=item.get("rating"), rating_count=item.get("ratingCount"))
            for item in data.get("shopping") or []]


def searchapi_shopping(query):
    data = call("GET", "https://www.searchapi.io/api/v1/search",
                headers={"Authorization": f"Bearer {key('SEARCHAPI_API_KEY')}"},
                params={"engine": "google_shopping", "q": query, "gl": COUNTRY, "hl": "en"})
    return [make_offer(item.get("title"), item.get("product_link"), item.get("seller"),
                       item.get("price"), mrp=item.get("original_price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"))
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
                                 rating_count=item.get("ratings_count") or item.get("reviews_count")))
    return offers


def search1api_shopping(query):
    return search1api_items("google_shopping", query, country=COUNTRY)


def scrapingdog_shopping(query):
    data = call("GET", "https://api.scrapingdog.com/google_shopping",
                params={"api_key": key("SCRAPINGDOG_API_KEY"), "query": query, "country": COUNTRY})
    return [make_offer(item.get("title"), item.get("product_link"), item.get("source"), item.get("price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"))
            for item in data.get("shopping_results") or []]


# =====================================================================
# GROUP 2: AMAZON
# =====================================================================
def amazon_creators(query):
    """Official Amazon API. Needs an approved Associates account with recent sales."""
    token = call("POST", "https://api.amazon.co.uk/auth/o2/token", json={
        "grant_type": "client_credentials", "scope": "creatorsapi::default",
        "client_id": key("AMAZON_CREDENTIAL_ID"), "client_secret": key("AMAZON_CREDENTIAL_SECRET")})
    data = call("POST", "https://creatorsapi.amazon/catalog/v1/searchItems",
                headers={"Authorization": f"Bearer {token.get('access_token')}",
                         "x-marketplace": f"www.{AMAZON_SITE}"},
                json={"keywords": query, "partnerTag": key("AMAZON_PARTNER_TAG"),
                      "marketplace": f"www.{AMAZON_SITE}",
                      "resources": ["itemInfo.title", "offersV2.listings.price",
                                    "offersV2.listings.availability"]})
    offers = []
    for item in (data.get("searchResult") or {}).get("items") or []:
        listing = ((item.get("offersV2") or {}).get("listings") or [{}])[0]
        money = (listing.get("price") or {}).get("money") or {}
        in_stock = (listing.get("availability") or {}).get("type") == "IN_STOCK"
        title = ((item.get("itemInfo") or {}).get("title") or {}).get("displayValue")
        offers.append(make_offer(title, item.get("detailPageURL"), AMAZON_SITE, money.get("amount"),
                                 money.get("currency"), stock="In stock" if in_stock else "Unknown"))
    return offers


def scrapingdog_amazon(query):
    data = call("GET", "https://api.scrapingdog.com/amazon/search",
                params={"api_key": key("SCRAPINGDOG_API_KEY"), "domain": "in", "country": COUNTRY,
                        "query": query, "page": 1})
    return [make_offer(item.get("title"), f"https://www.{AMAZON_SITE}/dp/{item['asin']}", AMAZON_SITE,
                       item.get("price_string"), mrp=item.get("old_price"),
                       rating=item.get("stars"), rating_count=item.get("total_reviews"))
            for item in data.get("results") or [] if item.get("asin")]


def serpapi_amazon(query):
    data = call("GET", "https://serpapi.com/search",
                params={"engine": "amazon", "k": query, "amazon_domain": AMAZON_SITE,
                        "api_key": key("SERPAPI_API_KEY")})
    return [make_offer(item.get("title"), f"https://www.{AMAZON_SITE}/dp/{item['asin']}", AMAZON_SITE,
                       item.get("price"), rating=item.get("rating"), rating_count=item.get("reviews"))
            for item in data.get("organic_results") or [] if item.get("asin")]


def searchapi_amazon(query):
    data = call("GET", "https://www.searchapi.io/api/v1/search",
                headers={"Authorization": f"Bearer {key('SEARCHAPI_API_KEY')}"},
                params={"engine": "amazon_search", "q": query, "amazon_domain": AMAZON_SITE})
    return [make_offer(item.get("title"), f"https://www.{AMAZON_SITE}/dp/{item['asin']}", AMAZON_SITE,
                       item.get("price"), mrp=item.get("original_price"),
                       rating=item.get("rating"), rating_count=item.get("reviews"))
            for item in data.get("organic_results") or [] if item.get("asin")]


# =====================================================================
# GROUP 3: FLIPKART
# =====================================================================
def flipkart_affiliate(query):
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


def search1api_flipkart(query):
    return search1api_items("flipkart", query)


# =====================================================================
# GROUP 4: NORMAL WEB SEARCH (gives links only, no prices)
# =====================================================================
def make_result(title, url):
    return {"title": title or "", "href": url or ""}


def brave_web(query):
    data = call("GET", "https://api.search.brave.com/res/v1/web/search",
                headers={"X-Subscription-Token": key("BRAVE_API_KEY"), "Accept": "application/json"},
                params={"q": query, "country": COUNTRY.upper(), "count": 20})
    return [make_result(item.get("title"), item.get("url"))
            for item in (data.get("web") or {}).get("results") or []]


def serper_web(query):
    data = call("POST", "https://google.serper.dev/search",
                headers={"X-API-KEY": key("SERPER_API_KEY")}, json={"q": query, "gl": COUNTRY})
    return [make_result(item.get("title"), item.get("link")) for item in data.get("organic") or []]


def dataforseo_web(query):
    data = call("POST", "https://api.dataforseo.com/v3/serp/google/organic/live/regular",
                auth=(key("DATAFORSEO_LOGIN"), key("DATAFORSEO_PASSWORD")),
                json=[{"keyword": query, "location_code": DATAFORSEO_COUNTRY, "language_code": "en"}])
    results = []
    for task in data.get("tasks") or []:
        if task.get("status_code") != 20000:
            raise ApiError(f"error {task.get('status_code')}")
        for result in task.get("result") or []:
            results += [make_result(item.get("title"), item.get("url"))
                        for item in result.get("items") or [] if item.get("url")]
    return results


def zenserp_web(query):
    data = call("GET", "https://app.zenserp.com/api/v2/search",
                headers={"apikey": key("ZENSERP_API_KEY")}, params={"q": query, "gl": COUNTRY})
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
    return all(key(name) for name in needed_keys)


def run_api(api, query, log):
    """Run one API safely. Returns (api name, results). A problem gives an empty list."""
    name, function, needed_keys = api
    try:
        add_hit(name)
        results = function(query)
    except ApiError as error:
        log(f"[API: {name}] {query}\n    Failed: {error}")
        return name, []
    except Exception as error:          # the API changed its format. Do not stop the others.
        log(f"[API: {name}] {query}\n    Failed: unexpected answer ({type(error).__name__})")
        return name, []
    log(f"[API: {name}] {query}\n    Returned {len(results)} results.")
    return name, results


def run_group(group, query, log, use_all=False):
    """Returns [(api name, results)].
    Normal:  try the APIs one by one and stop at the first one that returns something.
    use_all: run every API of the group at the same time (level "ultra")."""
    apis = [api for api in group if is_on(api[2])]
    if use_all and apis:
        with ThreadPoolExecutor(max_workers=len(apis)) as pool:
            return list(pool.map(lambda api: run_api(api, query, log), apis))
    for api in apis:
        name, results = run_api(api, query, log)
        if results:
            return [(name, results)]
    return []


def find_offers(query, apis, log=print, use_all=False):
    """Get prices. The groups run at the same time.
    apis = the APIs of this level, like {"Amazon": ["Scrapingdog", "SerpApi"]}"""
    def offers_of(group_name):
        # An offer without a price can still have a rating
        return [{**offer, "source": name, "group": group_name}
                for name, results in run_group(pick_apis(PRICE_GROUPS[group_name], apis[group_name]),
                                               query, log, use_all)
                for offer in results if offer["price"] or offer["rating"]]

    names = [name for name in PRICE_GROUPS if name in apis]
    with ThreadPoolExecutor(max_workers=len(PRICE_GROUPS)) as pool:
        return [offer for offers in pool.map(offers_of, names) for offer in offers]


def find_links(query, apis, log=print, use_all=False):
    """Get normal web search links. These are never saved, because Brave does not allow it."""
    group = pick_apis(WEB_GROUP, apis.get("Web search", []))
    return [link for name, results in run_group(group, query, log, use_all) for link in results
            if not link["href"].startswith("https://www.google.")]         # a Google page is not a shop


# =====================================================================
# RUN THIS FILE TO CHECK YOUR KEYS
# =====================================================================
def check_keys(query):
    """Show which APIs are on. If a query is given, test each of them once."""
    for group_name, group in [*PRICE_GROUPS.items(), ("Web search", WEB_GROUP)]:
        print(f"\n{group_name}")
        for api in group:
            missing = [name for name in api[2] if not key(name)]
            if missing:
                print(f"  OFF  {api[0]}: add {', '.join(missing)}")
            elif query:
                run_api(api, query, print)
            else:
                print(f"  ON   {api[0]}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    check_keys(" ".join(sys.argv[1:]))
