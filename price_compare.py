"""
Price comparison: give a product link or name, get prices and reviews from all over the web.

Install:  pip install -r requirements.txt
          python -m playwright install chromium
Run:      python price_compare.py                              (it asks you 4 questions)
          python price_compare.py "iphone 18 pro" medium 3     (or answer them here)
          python price_compare.py "iphone 18 pro" medium 3 US  (another country, see comparison/countries.py)
Website:  python manage.py runserver                           (then open http://127.0.0.1:8000)

The questions:
    1. Product   a link, or a name like: iphone 18 pro
    2. Level     low, medium, high or ultra (see LEVELS below)
    3. Result    1 = prices, 2 = reviews and ratings, 3 = both
    4. Country   IN, US, GB or AE (India, if you do not say it)

How it works (see compare() and main() at the bottom):
    STEP 1  Read the product from your link (or use the name you typed)
    STEP 2  Search the web for the same product
    STEP 3  Open every website found and read its price
    STEP 4  Show a table, cheapest first
    STEP 5  Show reviews and ratings (see comparison/reviews.py)

What runs at the same time (each worker is a thread):
    STEP 2  one worker for each search engine + one worker for each group of APIs
    STEP 3  8 workers download shop pages, then the browser opens 4 tabs together
            In the background, one more worker finds articles and videos
            The first downloads already start during STEP 2, see EarlyDownloads
    The other scraping libraries (Scrapy, Crawlee, Scrapling ...) are in comparison/scrapers.py
Workers only return results. The main thread puts them together, so nothing gets mixed up.

Test it:  python test_price_compare.py
Extra APIs (optional): see comparison/search_apis.py and .env.local.example
"""

import ipaddress
import json
import re
import socket
import sys
import time
import unicodedata
from statistics import median
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
import urllib3
from bs4 import BeautifulSoup
from ddgs import DDGS
from playwright.sync_api import sync_playwright
from rich.console import Console
from rich.table import Table

from comparison import blocked, countries, polite, reviews, scrapers, search_apis

# =====================================================================
# SETTINGS (change these)
# =====================================================================
DEBUG = True            # True = show every step, False = show only the table

# Everything about a country (currency, shops, language) is in comparison/countries.py.
# product["country"] says where we search: "IN", "US", "GB" or "AE".

SEARCH_ENGINES = ["yandex", "yahoo"]    # free, no API key
MORE_ENGINES = [*SEARCH_ENGINES, "brave"]        # level high and ultra
SEARCHES = [            # more searches = more shops, but slower
    "{product} buy online {country}",
    "{product} price in {country}",
    "{product} add to cart {country}",
    "{product} {words_1}",                  # India: online shopping India EMI free delivery
    "{product} {country} store in stock",
    "{product} {words_2}",                  # India: site:in
]

# The big shops of a country also get a search of their own, because a normal search can miss them.
# This is NOT a limit: every other shop found on the web is checked too.
# For clothes and shoes we search the fashion shops instead, because Croma does not sell jeans.
BIG_SHOPS = countries.get("IN").big_shops           # only India, for all countries see countries.py
FASHION_SHOPS = countries.get("IN").fashion_shops
FASHION_WORDS = {       # without the last s: 'jean' also finds 'jeans'
    "jean", "denim", "shirt", "tshirt", "kurta", "kurti", "saree", "lehenga", "dress", "skirt", "trouser",
    "pant", "legging", "jogger", "jacket", "hoodie", "sweater", "sweatshirt", "blazer", "shoe", "sneaker",
    "sandal", "slipper", "heel", "sock", "handbag",
}

CACHE_FILE = Path(__file__).with_name("search_cache.json")
CACHE_HOURS = 3         # reuse search results for this long (pages with prices: see PAGE_HOURS in comparison/polite.py)

DOWNLOADS = 16          # fast downloads at the same time. Many of them wait, because each shop gets only one visit at a time
BROWSER_TABS = 4        # browser pages to open at the same time
BRAND_SHOPS = {"nike", "adidas", "puma", "reebok", "asics"}       # their links do not say the brand

# How deep to search. A higher level finds more, but is slower and uses more API credits.
#   sentences       how many of the SEARCHES above to use, on every free engine
#   result_pages    result pages to read for each search
#   shop_rounds     2 = if a big shop is not found, search it again on the other engine
#   links_per_site  links to try on each website
#   browser_pages   websites to open in the real browser, if the fast download gave no price
#   articles/videos how many to show
#   apis            which APIs to use, see LEVEL_APIS
#   use_all_apis    True = use every API in the list, False = stop at the first that works
#   libraries       which scraping libraries to use, see LEVEL_LIBRARIES in scrapers.py

# The APIs of each level. The first name is tried first, the next ones are its backup.
# Got a new key later (Brave, Search1API...)? Add the API's name here too. All names are in search_apis.py.
LEVEL_APIS = {
    "low": {},                                                  # free search engines only
    "medium": {                                                 # Serper has the most free searches
        "Google Shopping": ["Serper", "SerpApi"],
        "Web search": ["Serper"]},
    "high": {                                                   # + Amazon prices
        "Google Shopping": ["SerpApi", "OpenWeb Ninja", "Serper"],
        "Amazon": ["Scrapingdog", "SerpApi"],
        "Web search": ["Serper", "DataForSEO"]},
    "ultra": {                                                  # all of these run together
        # Scrapingdog is not used for Google Shopping: it costs 10 credits there, and only 1 for Amazon
        "Google Shopping": ["OpenWeb Ninja", "SerpApi", "Serper", "SearchApi"],
        "Amazon": ["Scrapingdog", "SerpApi", "SearchApi"],
        "Web search": ["Serper", "DataForSEO", "Zenserp"]},
}

LEVELS = {
    "low": {        # free search engines only, no API. The browser opens only a few shops
        "sentences": 2, "result_pages": 1, "shop_rounds": 1, "links_per_site": 2,
        "browser_pages": 3, "articles": 3, "videos": 3,
        "apis": LEVEL_APIS["low"], "use_all_apis": False, "libraries": scrapers.LEVEL_LIBRARIES["low"]},
    "medium": {     # + browser + Serper
        "sentences": 4, "result_pages": 2, "shop_rounds": 2, "links_per_site": 3,
        "browser_pages": 8, "articles": 6, "videos": 5,
        "apis": LEVEL_APIS["medium"], "use_all_apis": False, "libraries": scrapers.LEVEL_LIBRARIES["medium"]},
    "high": {       # + more websites + Amazon prices
        "engines": MORE_ENGINES,
        "sentences": 6, "result_pages": 2, "shop_rounds": 2, "links_per_site": 4,
        "browser_pages": 16, "articles": 6, "videos": 5,
        "apis": LEVEL_APIS["high"], "use_all_apis": False, "libraries": scrapers.LEVEL_LIBRARIES["high"]},
    "ultra": {      # + all APIs at the same time
        "engines": MORE_ENGINES,
        "sentences": 6, "result_pages": 3, "shop_rounds": 2, "links_per_site": 6,
        "browser_pages": 32, "articles": 10, "videos": 10,
        "apis": LEVEL_APIS["ultra"], "use_all_apis": True, "libraries": scrapers.LEVEL_LIBRARIES["ultra"]},
}
DEFAULT_LEVEL = "medium"

# Not shops, so skip them. Every other website is allowed.
SKIP_SITES = (
    "bing.com",         # adverts inside search results
    "youtube.", "facebook.", "instagram.", "pinterest.", "reddit.", "quora.",
    "wikipedia.", "twitter.", "x.com", "tiktok.", "91mobiles.", "smartprix.", "gadgets360.",
    "mysmartprice.", "pricehistory", "gsmarena.", "idealo.", "hotukdeals.",
    "digit.in", "desidime.", "dealchacha.", "dealsdime.", "coupon", "flipshope.",
    "androidauthority.", "androidcentral.", "phonearena.", "pcmag.", "techradar.", "theverge.", "cnet.", "tomsguide.",      # news
    "rtings.", "notebookcheck.", "whathifi.", "soundguys.", "engadget.", "zdnet.", "androidpolice.", "pricehunt.", "cashify.", "gadgetsnow.",
    "pricilio.", "pricebefore.", "pricedropy.", "lootersisland.", "gadgets.",
)

# What the end of a website name says about its money. A "$" on a .ca website is a Canadian dollar.
SITE_CURRENCIES = {**{country.domain: country.currency for country in countries.COUNTRIES.values()},
                   "ca": "CAD", "au": "AUD", "sg": "SGD"}

# =====================================================================
# WORD LISTS (used to decide if two products are the same)
# =====================================================================
COLOURS = {
    "black", "white", "blue", "red", "green", "yellow", "pink", "purple", "grey",
    "gray", "silver", "gold", "orange", "teal", "ultramarine", "beige", "brown",
    "cream", "midnight", "starlight",
}
VERSION_WORDS = {"pro", "max", "plus", "ultra", "mini", "lite", "fe", "air", "se", "xl", "neo", "turbo", "liquid", "platform", "ii", "iii", "iv"}
ACCESSORY_WORDS = {
    "case", "cover", "protector", "charger", "cable", "strap", "skin", "refurbished",
    "renewed", "used", "earpads", "cushion", "replacement", "restored", "housing", "combo", "straps", "tempered", "guard", "pouch", "bumper", "adapter", "holder",
}
USED_WORDS = {"refurbished", "renewed", "preowned", "owned", "secondhand", "restored", "openbox", "preloved"}
SAME_COLOURS = {"grey": "gray", "golden": "gold"}      # different spellings of one colour
GENDERS = {
    "men": "men", "mens": "men", "women": "women", "womens": "women",
    "kids": "kids", "kid": "kids", "jr": "kids", "junior": "kids", "boys": "kids", "girls": "kids",
}
# Common words that do not tell us which product it is
GENERIC_WORDS = {
    "buy", "new", "the", "refurbished", "for", "with", "and", "s", "unisex", "adult",
    "smart", "wireless", "bluetooth", "mobile", "phone", "smartphone", "original",
} | set(GENDERS)
ARTICLE_WORDS = {"review", "reviews", "roundup", "unboxed", "launched", "news", "vs", "blog"}
# Numbers that describe a product but are not its name: 70 hours, 3 jars, 12th Gen, 40dB
FACTS = (r"\b\d[\d.,]*\s*(?:hours?|hrs?|h|th|st|nd|rd|hz|mp|db|v|rpm|jars?|pcs|pieces?|blades?|stars?|minutes?|mins?|years?|days?|months?|mbps|k|pages?|compartments?"
         r"|(?:in )?pack|off)\b|[₹$€£]\s*[\d.,]+|\b(?:rs|inr|aed)\.?\s*[\d.,]+|\b(?:19|20)\d\d\b(?=\s*(?:$|[|,)]))|\b(?:core )?i[3579]\b|\bid:?\s*\d+")
LONG_BRANDS = {"american tourister", "tp link", "new balance", "under armour", "calvin klein", "tommy hilfiger", "ray ban", "louis philippe", "red tape", "la roche"}
UNITS = ["gb", "tb", "ml", "l", "kg", "g", "mah", "w", "inch", "inches", "cm", "mm"]
SIZE_PATTERN = r"[\d.]+(" + "|".join(UNITS) + ")"      # matches 128gb, 750w, 6.1inch

# Makes our request look like a normal browser visit. make_headers() adds the language of the country
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
}

# Use IPv4 only. If IPv6 is broken on a network, requests can hang for minutes.
urllib3.util.connection.HAS_IPV6 = False

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="ignore")       # so Windows can print every symbol
console = Console()
messages = []               # every debug message of the search that runs now

NOT_READABLE = "Could not read this page. Try again with the product name instead of the link."


# =====================================================================
# SMALL HELPERS
# =====================================================================
def log(message):
    """Print a debug message, if DEBUG is on. The website shows the same messages while you wait."""
    messages.append(message.strip("\n ="))
    show(message)


def show(message):
    """Only print. For questions before a search, because the website shows the other messages to the person who searches."""
    if DEBUG:
        console.print(message, markup=False, highlight=False, soft_wrap=True)


def log_step(message):
    """Print a big heading for a new step."""
    log(f"\n===== {message} =====")


def site_name(url):
    """'https://www.amazon.in/dp/123' -> 'amazon.in'   (a broken link gives '')
    The page for phones and the link of the app are the same shop: 'dl.flipkart.com' and 'm.flipkart.com' -> 'flipkart.com'"""
    try:
        return re.sub(r"^(?:(?:www\d?|m|dl|mobile)\.)+(?=[^.]+\.)", "", urlparse(url).netloc.lower())
    except ValueError:              # for example 'https://['
        return ""


def shop_word(site):
    """The name without the rest: 'adidas.co.in' -> 'adidas', 'in.puma.com' -> 'puma'"""
    return re.sub(r"(\.com?)?\.\w+$", "", site).split(".")[-1]


def country_of(product):
    """The record of the country where we search this product."""
    return countries.get(product.get("country"))


def is_one_of(site, shops):
    """('uae.sharafdg.com', ['sharafdg.com']) -> True"""
    return ("." + site).endswith(tuple("." + shop for shop in shops))


def shop_name(product):
    """Prices from an API know their shop. For all others, use the link."""
    return product.get("shop") or site_name(product["url"])


def drop_half_emojis(text):
    """Some shops cut a long text in the middle of an emoji. Python cannot print or send that half."""
    return text.encode("utf-8", "ignore").decode()


def to_number(text):
    """'Rs. 1,29,900.00' -> 129900.0   (None if there is no number)"""
    match = re.search(r"\d[\d,]*(\.\d+)?", str(text or ""))
    if not match:
        return None
    return float(match.group().replace(",", "")) or None


def price_text(product):
    """Price as text for printing: 'INR 69,900.00'"""
    if not product["price"]:
        return "Couldn't fetch"
    return f"{product['currency']} {product['price']:,.2f}".strip()


# =====================================================================
# DOWNLOAD A PAGE
# =====================================================================
# Both ways return (html, problem). If it worked, problem is ''.
def find_block(html):
    """Some websites send a CAPTCHA page instead of the product. Detect that."""
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = title.group(1).lower() if title else ""
    for sign in ("robot check", "just a moment", "access denied", "captcha", "are you human"):
        if sign in title:
            return "anti-bot page"
    if len(html) < 20000 and "captcha" in html.lower():
        return "anti-bot page"
    return ""


def is_article(html):
    """True for news and blog pages. They mention prices but do not sell anything."""
    return bool(re.search(r'"(NewsArticle|BlogPosting|Article)"', html)
                or re.search(r'og:type"[^>]*content="article"', html))


def make_headers(country="IN"):
    return {**HEADERS, "Accept-Language": f"{countries.get(country).language},en;q=0.9"}


def is_public(product):
    """False for a link to this server or to its own network. Everything else, also a name, is fine."""
    if not product.lower().startswith("http"):      # compare() opens everything that starts with http
        return True
    # Only normal links, because a browser also opens strange ones like http:/127.0.0.1
    link = re.match(r"https?://([\w.-]+)(:\d+)?([/?#]|$)", product, re.I)
    try:
        found = socket.getaddrinfo(link.group(1), None) if link else []
        return bool(found) and all(ipaddress.ip_address(item[4][0]).is_global for item in found)
    except (OSError, ValueError):                   # no such website, or a broken link
        return False


def refuse_private(reply, *args, **options):
    """A website may not send us on to an address inside this network."""
    if reply.is_redirect and not is_public(urljoin(reply.url, reply.headers["location"])):
        raise requests.RequestException("private address")


ONLY_PUBLIC = {"response": refuse_private}


def is_home_page(url, real_url):
    """nike.com sends every link to the home page of nike.in"""
    return urlparse(real_url).path in ("", "/") and not urlparse(real_url).query and urlparse(url).path not in ("", "/")


def is_gone(url, real_url):
    """Some shops send you from an old product to a list of other products. Then the number of the product is not in the link any more."""
    numbers = re.findall(r"\d{5,}", urlparse(url).path)
    return is_home_page(url, real_url) or bool(numbers) and not any(number in real_url for number in numbers)


def download_fast(url, country="IN"):
    """Download a page without running JavaScript, with good manners: see polite.py"""
    html = polite.saved_page(url, country)
    if html:
        return html, ""
    problem = polite.find_problem(url)
    if problem:
        return "", problem
    with polite.turn(url):
        problem = polite.find_problem(url)          # the shop can have asked us to wait just now
        if not problem:
            html, problem = download_now(url, country)
    if html:
        polite.save_page(url, country, html)
    return html, problem


def download_now(url, country="IN"):
    """Tries again once if the shop is slow, or if it asks us to wait a moment."""
    problem = ""
    for is_first in (True, False):
        try:
            reply = requests.get(url, headers=make_headers(country), timeout=(5, 8), hooks=ONLY_PUBLIC)      # connect, read
        except requests.Timeout:
            problem = "too slow"
            continue
        except (requests.RequestException, ValueError):         # ValueError = a broken link
            return "", "connection failed"
        if polite.asks_to_wait(reply):
            problem = polite.ASKED_TO_WAIT
            if polite.wait(url, reply, again=is_first):
                continue
            break
        if reply.status_code >= 500:
            problem = f"website error {reply.status_code}"
            continue
        if reply.status_code in (404, 410):
            return "", "page not found"
        if not reply.ok:
            return "", f"refused ({reply.status_code})"
        if is_gone(url, reply.url):
            return "", "product is gone"
        problem = find_block(reply.text)
        return ("" if problem else reply.text), problem
    return "", problem


def download_many_fast(links, country="IN", early=None):
    """Download many pages, 16 at the same time but only one of each shop. Returns {link: (html, problem)}.
    early = the downloads that started during the search, see EarlyDownloads."""
    started = early.started if early else {}
    with ThreadPoolExecutor(max_workers=DOWNLOADS) as pool:
        return dict(zip(links, pool.map(lambda link: started[link].result() if link in started else download_fast(link, country), links)))


class EarlyDownloads:
    """Saves time: while the search engines still work, we already download the pages that they found."""
    def __init__(self, product, level):
        self.product, self.links_per_site, self.country = product, level["links_per_site"], country_of(product).code
        self.shops, self.started, self.lock = {}, {}, Lock()
        self.pool = ThreadPoolExecutor(max_workers=DOWNLOADS)
        self.closed = blocked.shops()               # they do not want us, see blocked.py

    def add(self, results):
        with self.lock:                             # both search engines call this
            add_results(self.shops, results, self.product, self.links_per_site)
            for link in [link for links in self.shops.values() for link in links
                         if link not in self.started and site_name(link) not in self.closed]:
                self.started[link] = self.pool.submit(download_fast, link, self.country)

    def stop(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


def open_tab(browser, url, country="IN"):
    """Open a page in a new browser tab. Returns (tab, problem)."""
    tab = browser.new_page(user_agent=HEADERS["User-Agent"], locale=countries.get(country).language)
    problem = polite.find_problem(url)
    if problem:
        return tab, problem
    try:
        with polite.turn(url):
            reply = tab.goto(url, timeout=5000, wait_until="commit")
        if reply and reply.status == 429:
            polite.info_of(url)["rest_until"] = time.time() + 60
            return tab, polite.ASKED_TO_WAIT
        if reply and reply.url != url and not is_public(reply.url):
            return tab, "refused (private address)"
        return tab, "" if reply and reply.ok else f"refused ({reply.status if reply else 'no reply'})"
    except Exception:       # Playwright raises many kinds of errors here
        return tab, "browser could not open it"


def read_tab(tab):
    """Get the page from an open tab. Returns (html, problem)."""
    try:
        tab.wait_for_load_state("domcontentloaded", timeout=3000)
        html = tab.inner_html("html", timeout=5000)     # tab.content() can wait for ever
    except Exception:
        return "", "browser could not read it"
    problem = find_block(html)
    return ("" if problem else html), problem


# If one of these is on the page, its price is there. Then we do not have to wait longer
PRICE_SIGN = ("xpath=//*[@itemprop='price' or @property='product:price:amount' or @id='corePriceDisplay_desktop_feature_div']"
              "[translate(concat(@content, .), '0123456789', '') != concat(@content, .)]"             # an empty box is not a price yet
              " | //script[@type='application/ld+json'][contains(., '\"price\"')]")


def wait_for_prices(tabs, seconds=5):
    """Wait until every open tab shows a price, but not longer than 5 seconds together."""
    end = time.time() + seconds
    for tab in tabs:
        try:
            tab.wait_for_selector(PRICE_SIGN, state="attached", timeout=max(1, (end - time.time()) * 1000))
        except Exception:           # no price yet: we read the page anyway
            pass


def download_many_with_browser(browser, links, country="IN", only_prices=False):
    """Open a few tabs together, wait, then read them all. only_prices = do not wait for the ratings, they often come later."""
    kind = f"{country} browser{' prices' if only_prices else ''}"
    pages = {link: (html, "") for link in links if (html := polite.saved_page(link, kind))}
    links = [link for link in links if link not in pages]
    for start in range(0, len(links), BROWSER_TABS):
        tabs = {link: open_tab(browser, link, country) for link in links[start:start + BROWSER_TABS]}
        ready = [tab for tab, problem in tabs.values() if not problem]
        if only_prices:
            wait_for_prices(ready)
        elif ready:
            ready[0].wait_for_timeout(5000)
        for link, (tab, problem) in tabs.items():
            problem = problem or ("product is gone" if is_gone(link, tab.url) else "")
            pages[link] = ("", problem) if problem else read_tab(tab)
            if pages[link][0]:
                polite.save_page(link, kind, pages[link][0])
            tab.close()
    return pages


# =====================================================================
# READ THE PRODUCT FROM A PAGE
# =====================================================================
def as_list(value):
    """Shops write some data as a list and some as one item. Always return a list of dicts."""
    items = value if isinstance(value, list) else [value]
    return [item for item in items if isinstance(item, dict)]


def find_product_data(data):
    """Search inside JSON-LD, however deep. Returns a list of all products."""
    if isinstance(data, list):
        return [found for item in data for found in find_product_data(item)]
    if not isinstance(data, dict):
        return []

    kinds = data.get("@type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "ProductGroup" in kinds and data.get("hasVariant"):      # one product, many variants
        shared = {key: data[key] for key in ("name", "aggregateRating", "review") if key in data}
        return [{**shared, **variant} for variant in as_list(data["hasVariant"])]
    if ("Product" in kinds or "ProductGroup" in kinds) and data.get("name"):
        return [data]
    return [found for value in data.values() for found in find_product_data(value)]


def read_microdata(html):
    """Some shops have no JSON-LD, but the same data in the tags of the page: <span itemprop="price">. extruct reads it."""
    if "itemtype" not in html:
        return []
    import extruct          # slow to load, so only when needed
    try:
        return find_product_data(extruct.extract(html, syntaxes=["microdata"], uniform=True, errors="ignore").get("microdata"))
    except Exception:           # a strange page
        return []


def read_hidden_data(soup, html=""):
    """Read JSON-LD: hidden product data that many shops add for Google."""
    products = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            products += find_product_data(json.loads(script.string or "", strict=False))
        except ValueError:      # broken JSON
            continue
    return [product for product in products or read_microdata(html) if product.get("name")]


def is_in_link(item, url):
    """Has this product the same number as the link? '.../p-mp000000016543801' -> 'mp000000016543801'"""
    numbers = re.findall(r"[a-z]*\d{6,}", urlparse(url).path.lower())
    return bool(numbers) and numbers[-1] in json.dumps(item).lower()


def pick_version(items, first, url):
    """Shops list every colour and size of a product. Take the one of the link, and one that has a price."""
    same = [item for item in items if item["name"] == first["name"]]
    versions = [item for item in same if is_in_link(item, url)]
    versions = versions or [first] + [item for item in same if item.get("color") == first.get("color")]
    return next((item for item in versions if pick_offer(item)), versions[0])


def pick_product(items, url, wanted):
    """A page can list many products. Pick the right one."""
    variant = parse_qs(urlparse(url).query).get("variant")      # used by Shopify shops
    if variant:
        for item in items:
            if variant[0] in json.dumps(item):
                return item
    if wanted:
        for item in items:
            other = {"title": str(item["name"]), "barcode": read_barcode(item), "model": ""}
            if compare_products(wanted, other)[0]:
                return pick_version(items, item, url)
    return pick_version(items, items[0], url)


def read_stock(text):
    """'https://schema.org/InStock' -> 'In stock'"""
    text = str(text or "").lower().replace(" ", "")
    if any(sign in text for sign in ("outofstock", "soldout", "unavailable", "discontinued")):
        return "Out of stock"
    if any(sign in text for sign in ("instock", "limitedavailability", "onlineonly")):
        return "In stock"
    return "Unknown"


def is_mrp(spec):
    """True if this price is the MRP (the crossed-out price), not the selling price."""
    kind = str(spec.get("priceType") or "")
    return any(word in kind for word in ("ListPrice", "Strikethrough", "SRP", "MSRP"))


def read_offer(offer):
    """Get price, MRP, currency and stock from one offer."""
    specs = as_list(offer.get("priceSpecification"))
    selling = next((spec for spec in specs if not is_mrp(spec)), {})
    mrp = next((spec for spec in specs if is_mrp(spec)), {})
    return {
        "price": to_number(offer.get("price") or offer.get("lowPrice") or selling.get("price")),
        "mrp": to_number(mrp.get("price")),
        "currency": offer.get("priceCurrency") or selling.get("priceCurrency") or "",
        "stock": read_stock(offer.get("availability")),
    }


def pick_offer(data):
    """Pick the first offer that has a price. Offers in stock go first."""
    offers = as_list(data.get("offers"))
    offers += [inner for offer in offers for inner in as_list(offer.get("offers"))]
    offers = [read_offer(offer) for offer in offers]
    offers = [offer for offer in offers if offer["price"]]
    offers.sort(key=lambda offer: offer["stock"] == "Out of stock")
    return offers[0] if offers else {}


def read_barcode(data):
    for key in ("gtin13", "gtin", "gtin12", "gtin14", "gtin8"):
        if data.get(key):
            return str(data[key]).lstrip("0")
    return ""


def fill_from_hidden_data(product, data):
    """Copy the useful parts of the JSON-LD into our product."""
    product["title"] = str(data["name"])
    product["barcode"] = read_barcode(data)
    product["model"] = str(data.get("mpn") or data.get("model") or "")
    product.update(pick_offer(data))

    condition = json.dumps([data.get("itemCondition"), data.get("offers")])
    if "RefurbishedCondition" in condition or "UsedCondition" in condition:
        product["title"] = "Refurbished " + product["title"]


def first_text(soup, selectors):
    """Return the text of the first selector that exists on the page."""
    for selector in selectors:
        tag = soup.select_one(selector)
        if tag:
            text = tag.get("content") or tag.get_text(" ", strip=True)
            if text:
                return text
    return ""


def read_page_currency(text, site, country):
    """What money is this? text = the currency or the price on the page: 'INR', 'Rs', '$999' or ''."""
    text = str(text or "").strip()
    if re.fullmatch("[A-Za-z]{3}", text):
        return text.upper()
    if any(sign in text for sign, currency in countries.CLEAR_SIGNS):
        return countries.read_currency(text)
    return SITE_CURRENCIES.get(site.split(".")[-1]) or countries.read_currency(text, country)       # a "$", or nothing


def fill_from_html(product, soup):
    """If something is still missing, look for it in the normal HTML."""
    if not product["title"]:
        product["title"] = first_text(soup, [
            "#productTitle",                                    # Amazon
            'meta[property="og:title"]', "h1", "title",
        ])
    price = first_text(soup, [
        'meta[property="product:price:amount"]',
        'meta[property="og:price:amount"]',
        '[itemprop="price"]', '[itemprop="lowPrice"]',
        "#corePrice_feature_div .a-offscreen",                    # Amazon
        "#corePriceDisplay_desktop_feature_div .aok-offscreen",   # Amazon, with the cents
        "#corePriceDisplay_desktop_feature_div .a-price-whole",   # Amazon
    ])
    product["price"] = product["price"] or to_number(price)
    if not product["mrp"]:
        product["mrp"] = to_number(first_text(soup, [
            "#corePriceDisplay_desktop_feature_div .basisPrice .a-offscreen",   # Amazon
        ]))
    if product["stock"] == "Unknown":
        product["stock"] = read_stock(first_text(soup, [
            'meta[property="product:availability"]',
            'meta[property="og:availability"]',
            "#availability",                                                    # Amazon
        ]))
    if not product["currency"]:
        product["currency"] = first_text(soup, [
            'meta[property="product:price:currency"]',
            'meta[property="og:price:currency"]',
            '[itemprop="priceCurrency"]',
        ])
    product["currency"] = read_page_currency(product["currency"] or price, site_name(product["url"]), product["country"])


def read_brand(data, soup):
    """Many titles do not say the brand, for example on Amazon: 'Wireless Doorbell - Long Range...'"""
    brand = data.get("brand")
    brand = brand[0] if isinstance(brand, list) and brand else brand
    brand = brand.get("name") if isinstance(brand, dict) else brand
    if not brand:                                   # Amazon: 'Visit the OXSAM Store' or 'Brand: OXSAM'
        match = re.match(r"(?:Visit the (.+) Store|Brand: (.+))$", first_text(soup, ["#bylineInfo"]))
        brand = match and (match.group(1) or match.group(2))
    return drop_half_emojis(str(brand or "")).strip()


def add_brand(title, brand):
    """Put the brand in front of the title, if it is missing."""
    if not title or not brand or len(brand.split()) > 3 or brand.lower() in ("generic", "unbranded"):
        return title
    return title if words(brand) <= words(title) else f"{brand} {title}"


def photo_link(link, page=""):
    """A full https link to a photo, or ''. Logos and 'no image' pictures are not photos of the product."""
    try:
        link = urljoin(page, str(link or "").strip())
    except ValueError:                              # a broken link
        return ""
    no_photo = r"placeholder|no[-_]?image|\.svg" + ("" if "logo" in page.lower() else r"|(?<![a-z])logo")      # a 'Logo Tee' is a real product
    if not link.startswith("http") or len(link) > 2000 or re.search(no_photo, link.lower()):
        return ""
    return re.sub("^http:", "https:", link)


def read_photo(data, soup, url):
    """The photo of the product: from the JSON-LD, from Amazon's big picture, or the one for sharing the page."""
    photo = data.get("image")
    photo = photo[0] if isinstance(photo, list) and photo else photo
    photo = photo.get("url") or photo.get("contentUrl") if isinstance(photo, dict) else photo
    photo = photo[0] if isinstance(photo, list) and photo else photo
    photo = photo if isinstance(photo, str) else ""
    amazon = soup.select_one("#landingImage, #imgBlkFront") or {}
    links = [photo, amazon.get("data-old-hires"), amazon.get("src"), first_text(soup, ['meta[property="og:image"]'])]
    return next((link for link in (photo_link(link, url) for link in links if link) if link), "")


def read_product(html, url, wanted=None, country="IN"):
    """Turn a page into a simple product dictionary. wanted = the product we look for. country = where we search."""
    product = {"url": url, "country": country, "title": "", "price": None, "mrp": None, "currency": "",
               "stock": "Unknown", "barcode": "", "model": ""}
    soup = BeautifulSoup(html, "lxml")          # lxml = the fast engine of BeautifulSoup

    items = read_hidden_data(soup, html)
    data = pick_product(items, url, wanted) if items else {}
    if data:
        fill_from_hidden_data(product, data)
    fill_from_html(product, soup)
    product.update(reviews.read_rating(soup, html, url, data))

    # Clean the title: remove half emojis, HTML codes like &amp; and extra spaces
    title = BeautifulSoup(drop_half_emojis(product["title"]), "html.parser").get_text()
    title = title.replace("\u200e", "").replace("\u200f", "")     # invisible symbols
    product["title"] = add_brand(" ".join(title.split()), read_brand(data, soup))
    product["image"] = read_photo(data, soup, url)
    return product


# =====================================================================
# BREAK A TITLE INTO PARTS
# =====================================================================
def clean(title):
    """Make titles easy to compare: 'WH-1000 128 GB' -> 'wh1000 128gb'"""
    title = "".join(letter for letter in unicodedata.normalize("NFKD", title.lower()) if not unicodedata.combining(letter))      # Lakmé -> lakme
    title = title.replace('"', " inch ")
    title = re.sub(r"(?<=[a-z0-9])\+(?![\w+])", " plus ", title)                               # s24+ -> s24 plus
    title = re.sub(r"\bce (\d)\b", r"ce\1", title)                                              # Nord CE 4 -> Nord CE4
    title = re.sub(r"\b(open|pre)[ -](box|owned|loved)\b", r"\1\2", title)                          # open box -> openbox
    title = re.sub(r"\b(\d{1,2}) ?(?:gb)? ?[/+] ?(\d{2,4}) ?(gb|tb)\b", r"\1gb ram \2\3", title)     # 8/128gb -> 8gb ram 128gb
    title = re.sub(r"\b(lit(?:re|er)s?|ltrs?)\b", "l", title)
    title = re.sub(r"\bmillilit(?:re|er)s?\b", "ml", title)
    title = re.sub(r"(\d) ?(?:gms?|grams?)\b", r"\1g", title)
    title = re.sub(r"(\d) ?cms\b", r"\1cm", title)
    title = re.sub(r"\b([a-z]) ?(?:&|\band\b) ?([a-z])\b", r"\1and\2", title)    # 'h&m', 'h and m' -> 'handm'
    title = re.sub(r"\bwatts?\b", "w", title)
    title = re.sub(r"(\d)\s*-?(" + "|".join(UNITS) + r")\b", r"\1\2", title)
    return title.replace("-", "")


def word_list(title):
    return re.findall(r"[a-z0-9.]+", clean(title))


def words(title):
    return set(word_list(title))


def get_sizes(title):
    """'iPhone 16 5G 128 GB' -> {'128gb'}   (5g is the network, not 5 grams)"""
    sizes = {word for word in words(title) if re.fullmatch(SIZE_PATTERN, word)}
    return sizes - {"4g", "5g"}


def get_memory(title):
    """'6GB RAM, 128GB' -> ({'6gb'}, {'128gb'})   Returns (ram, storage)."""
    memory = {size for size in get_sizes(title) if size.endswith(("gb", "tb"))}
    ram = set(re.findall(r"([\d.]+gb) (?:[a-z]+ )?ram", clean(title))) & memory
    if not ram and len(memory) > 1:         # '6GB 128GB': the small one is RAM
        smallest = min(memory, key=lambda size: to_number(size) * (1000 if "tb" in size else 1))
        if to_number(smallest) <= 24 and "gb" in smallest:
            ram = {smallest}
    return ram, memory - ram


def get_colours(title):
    colours = words(title) & (COLOURS | set(SAME_COLOURS))
    return {SAME_COLOURS.get(colour, colour) for colour in colours}


def get_shade(title):
    """'iQOO Z11x (Prismatic Green, 128 GB)' -> 'prismatic'"""
    colours = "|".join(COLOURS | set(SAME_COLOURS))
    match = re.search(rf"[(,;]\s*([a-z]+) ({colours})\s*(?:[),;]|$)", clean(title))
    return match.group(1) if match else ""


def get_genders(title):
    return {GENDERS[word] for word in words(title) if word in GENDERS}


def get_model_numbers(title):
    """Words with a digit that are not sizes: 'iPhone 16 128GB' -> {'16'}"""
    numbers = {word for word in words(title) if re.search(r"\d", word) and not re.fullmatch(r"\d+(sq|sqft|sqm)", word)}      # 700sqft = a room
    return numbers - get_sizes(title) - {"4g", "5g"}


def drop_facts(title):
    """'Prestige Iris 3 Jar Mixer' -> 'Prestige Iris  Mixer'"""
    return re.sub(FACTS, " ", title, flags=re.I)


def get_pack(title):
    """'Maggi 280g (Pack of 6)' -> 6, normally 1"""
    found = re.search(r"\b(?:pack|set|bundle|combo) ?of ?(\d+)|\b(\d+) ?(?:pcs?|pieces?) ?set\b", title.lower())
    return int(found[1] or found[2]) if found else 1


def get_region_code(title):
    """'Philips AC0920/60' -> {'60'}. Many shops leave this part out."""
    return set(re.findall(r"[a-z]{2}\d{3,}/(\d\d)(?!\w)", title.lower()))


def short_name(title):
    """'Apple iPhone 16 (Black, 128 GB)' -> 'Apple iPhone 16'   'Philips AC0920 covers small rooms up to 30m' -> 'Philips AC0920'"""
    name = ""
    for part in re.split(r"(?i:[(|,;:\[]| - | with | covers (?=up|small|medium|large|\d)| up ?to (?=\d))", title):
        name = f"{name} {part.strip()}".strip()
        if len(name.split()) >= 2:      # one word, like 'Puma', is not enough
            break
    return name


# =====================================================================
# IS IT THE SAME PRODUCT?   (a = your product, b = the other one)
# =====================================================================
def different_words(a, b, group):
    """True if only one of the titles has a word from the group, like 'pro' or 'case'."""
    a, b = (re.sub(r"(?i)\bair (?=pur|cool|fry|cond|force|heat)", "air", title) for title in (a, b))      # 'Air Purifier' is not a version
    only_in_a = (words(short_name(a)) & group) - words(b)
    only_in_b = (words(short_name(b)) & group) - words(a)
    return bool(only_in_a or only_in_b)


def joined_words(title):
    """All ways to write a model number: 'RX 11' -> 'rx11', 'F-91W-1' -> 'f91w', 'f91w1'"""
    parts, found = word_list(title), set()
    for length in (1, 2, 3):
        found |= {"".join(parts[at:at + length]) for at in range(len(parts) - length + 1)}
    for code in re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)+", title.lower()):
        pieces = re.split("[-/]", code)
        found |= {"".join(pieces[:length]) for length in range(1, len(pieces) + 1)}
    return found


def missing_numbers(a, b):
    """The model numbers of a that are not in b, however they are written."""
    ways_a, ways_b = joined_words(a), joined_words(b)
    return {number for number in get_model_numbers(a) if not any(number in way for way in ways_a & ways_b)}


def different_model_number(a, b):
    """True for 'iPhone 16' and 'iPhone 15'. A longer title may have more numbers: 'boAt Rockerz 450 | 40mm | ID 2853'."""
    name_a, name_b = drop_facts(short_name(a)), drop_facts(short_name(b))
    only_in_a, only_in_b = missing_numbers(name_a, drop_facts(b)), missing_numbers(name_b, drop_facts(a))
    if get_model_numbers(name_a) and not only_in_a and not words(b) & {"vs", "or"}:
        only_in_b = set()
    only_in_b = {number for number in only_in_b if not re.fullmatch(r"\d{6,}", number)}       # the article number of a shop
    if not (get_region_code(a) and get_region_code(b)):         # 'AC0920/60' and 'AC0920' are the same, 'AC0920/10' is not
        only_in_a, only_in_b = only_in_a - get_region_code(a), only_in_b - get_region_code(b)
    return bool(only_in_a or only_in_b)


def no_overlap(a, b):
    """True if both titles give the detail, but with different values."""
    return bool(a and b and not a & b)


def amounts(title, unit):
    """All sizes in one unit. '1 litre' and '1000ml' are both 1000 ml."""
    larger = {"ml": "l", "g": "kg"}.get(unit)
    return {to_number(size) * (1000 if size.strip("0123456789.") == larger else 1)
            for size in get_sizes(title) if size.strip("0123456789.") in (unit, larger) and to_number(size)}


def different_size(a, b):
    """True for '750w' and '500w'. Only sizes with the same unit are compared."""
    for unit in UNITS:
        if unit in ("gb", "tb", "l", "kg"):        # gb and tb: checked by get_memory, l and kg: with ml and g
            continue
        sizes_a, sizes_b = amounts(a, unit), amounts(b, unit)
        if no_overlap(sizes_a, sizes_b):
            return True
    return False


def singular(word):
    """'jeans' -> 'jean', 'dresses' -> 'dress'"""
    if len(word) <= 3 or word.endswith("ss"):
        return word
    return re.sub(r"(?<=ch|sh|ss)es$|s$", "", word)


def join_pairs(word_list_a):
    """['door', 'bell'] -> {'doorbell': ('door', 'bell')}"""
    return {first + second: (first, second) for first, second in zip(word_list_a, word_list_a[1:])}


def common_words(words_a, b):
    """The words of a that are also in title b. Shops write both 'door bell' and 'doorbell', so that counts too."""
    words_b = [singular(word) for word in word_list(b)]
    common = set(words_a) & (set(words_b) | set(join_pairs(words_b)) | joined_words(b))
    for joined, pair in join_pairs(words_a).items():
        if joined in words_b:
            common |= set(pair)
    return common


def get_main_words(title):
    """The first 5 useful words of the name: 'OXSAM Wireless Doorbell - ...' -> ['oxsam', 'doorbell']"""
    return [singular(word) for word in word_list(short_name(title)) if word not in GENERIC_WORDS][:5]


def same_code(a, b):
    """A long model number, like wh1000xm5, is enough on its own."""
    ways_b = joined_words(b)
    return any(len(number) >= 5 and re.search("[a-z]", number) and re.search("[0-9]", number) and number in ways_b
               for number in get_model_numbers(short_name(a)))


def same_name(a, b):
    """Are the brand and model of a also in b?"""
    if same_code(a, b):
        return True

    # Otherwise check the main words of the name
    main_words = get_main_words(a)
    if not main_words:
        return False
    place = 2 if " ".join(main_words[:2]) in LONG_BRANDS else 1
    model = main_words[min(place, len(main_words) - 1)]                 # 'Puma Smashic', 'American Tourister Ivy'
    common = common_words(main_words, b)
    return model in common and len(common) / len(set(main_words)) >= 0.6


def few_common_words(a, b):
    """True if the titles share the brand and the type, but not much more."""
    short, long = sorted((a, b), key=lambda title: len(words(title)))
    useful = [singular(word) for word in word_list(short) if word not in GENERIC_WORDS]
    return len(common_words(useful, long)) < 0.6 * len(set(useful))


def same_model_code(product, other):
    """Do both products have the same manufacturer code?"""
    code = product["model"].lower().replace("-", "")
    other_code = other["model"].lower().replace("-", "")
    is_real_code = len(code) >= 5 and re.search(r"\d", code)
    return bool(is_real_code and (code == other_code or code in words(other["title"])))


def get_processors(title):
    return set(re.findall(r"\bi[3579]\b", title.lower()))


def find_difference(a, b):
    """Return why these are different products, or '' if we see no difference."""
    ram_a, storage_a = get_memory(a)
    ram_b, storage_b = get_memory(b)
    checks = [
        ("version", not same_code(a, b) and different_words(a, b, VERSION_WORDS)),          # iPhone 16 / 16 Pro
        ("type of item", different_words(a, b, ACCESSORY_WORDS)),   # iPhone 16 / 16 case
        ("condition", bool(words(a) & USED_WORDS) != bool(words(b) & USED_WORDS)),  # new / pre-owned
        ("model number", different_model_number(a, b)),             # iPhone 16 / 15
        ("pack size", get_pack(a) != get_pack(b)),                  # 1 / pack of 6
        ("storage", no_overlap(storage_a, storage_b)),              # 128GB / 256GB
        ("RAM", no_overlap(ram_a, ram_b)),                          # 6GB / 8GB
        ("processor", no_overlap(get_processors(a), get_processors(b))),      # i5 / i7
        ("network", no_overlap(words(a) & {"4g", "5g"}, words(b) & {"4g", "5g"})),
        ("size", different_size(a, b)),                             # 750W / 500W
        ("colour", no_overlap(get_colours(a), get_colours(b))),     # black / teal
        ("shade", get_shade(a) and get_shade(b) and get_shade(a) != get_shade(b)),
        ("gender", no_overlap(get_genders(a), get_genders(b)) or ("kids" in get_genders(b)) != ("kids" in get_genders(a))),     # men / women
        ("name", not same_name(a, b)),                              # Smashic / Palermo
    ]
    for name, is_different in checks:
        if is_different:
            return "different " + name
    return ""


def important_sizes(title):
    """The sizes that change the price: 200ml, 750w, 43 inch. Not the battery or the driver inside: '300 mAh battery', '40mm drivers'."""
    title = re.sub(r"(?i)\d[\d.]* ?mah (?:\w+ )?battery\b|\d[\d.]* ?mm (?:dynamic |massive |powerful |bass |titanium )?drivers?\b", " ", title)
    return {(unit, amount) for unit in UNITS if unit not in ("gb", "tb", "l", "kg") for amount in amounts(title, unit)}


def find_unknown(a, b, is_text=False):
    """Return the details that only one of the two titles mentions.
    is_text: you typed a name. Then a detail that you did not ask for, like storage, is fine."""
    ram_a, storage_a = get_memory(a)
    ram_b, storage_b = get_memory(b)
    unknown = []
    if (storage_a and not storage_b) or (storage_b and not storage_a and not is_text):
        unknown.append("storage")
    if (ram_a and not ram_b) or (ram_b and not ram_a and not is_text):
        unknown.append("RAM")
    if get_colours(a) and not get_colours(b):
        unknown.append("colour")
    elif get_shade(a) and get_shade(a) not in words(b):
        unknown.append("shade")
    if important_sizes(a) - important_sizes(b):
        unknown.append("size")
    return ", ".join(unknown)


def compare_products(product, other):
    """Returns (match, reason). match is 'Exact', 'Likely', 'Check details' or ''."""
    a, b = product["title"], other["title"]
    if product["barcode"] and product["barcode"] == other["barcode"]:
        return "Exact", "same barcode"

    difference = find_difference(a, b)
    if difference:
        return "", difference

    unknown = find_unknown(a, b, product.get("is_text"))
    if unknown:
        return "Check details", unknown + " not confirmed"
    if same_model_code(product, other):
        return "Exact", "same model code"
    if not get_model_numbers(short_name(a)):        # no model number, so we must be more careful
        if len(get_main_words(a)) < 2:              # only 'doorbell'
            return "Check details", "brand or model not known"
        if few_common_words(a, b):
            return "Check details", "same brand, but other details"
    return "Likely", "title matches"


# =====================================================================
# STEP 1: READ YOUR PRODUCT
# =====================================================================
def follow_short_link(url, country="IN"):
    """'https://amzn.in/d/00igwnvg' -> 'https://www.amazon.in/dp/B0HG96MZ9P...'
    Short links of all websites work, because we only look where the link leads to."""
    if len(url) > 60:                   # a normal product link
        return url
    try:
        with requests.get(url, headers=make_headers(country), timeout=(5, 12), stream=True, hooks=ONLY_PUBLIC) as reply:     # stream = do not download the page
            real_url = reply.url
    except (requests.RequestException, ValueError):
        return url
    if is_home_page(url, real_url) or urlparse(real_url).netloc.removeprefix("www.") == urlparse(url).netloc.removeprefix("www."):
        return url
    log(f"Your short link leads to: {real_url}")
    return real_url


def name_from_link(url):
    """'https://www.nike.com/in/t/air-force-1-07-shoes-WrLlWX/CW2288-111' -> 'nike air force 1 07 shoes'
    Returns '' if the link has no name in it."""
    names = []
    for part in unquote(urlparse(url).path).split("/"):
        part = re.sub(r"\.\w+$", "", part)                        # .html
        part = re.sub(r"-(?=\w*[a-z])(?=\w*[A-Z])[a-zA-Z]\w*$", "", part) if part[:1].islower() else part     # -WrLlWX
        part = re.sub(r"-(?=[a-z]*\d)[a-z0-9]{6}-\d{7,}$", "", part)      # -mhxt4r-17505417
        part_words = [word for word in re.split(r"[-_+\s]+", part) if word and not re.search(r"\d{6}", word)]
        names.append(" ".join(part_words))
    name = max(names, key=lambda text: len(text.split()))
    name = re.sub(r"^https? www \S+ com ", "", re.sub(r"^h m\b", "h&m", name))
    brand = next((brand for brand in BRAND_SHOPS if brand in site_name(url).split(".")), "")
    name = name if brand in name.lower() else f"{brand} {name}"
    return name if len(re.findall(r"[a-zA-Z]{2,}", name)) >= 2 and len(name.split()) >= 3 else ""      # not only 'mobile phones'


def ask_search_engines(url, country="IN"):
    """The shop does not show us its page, but a search engine often knows the name of it: 'Regular Fit T-shirt'
    We do not use the price there: at Ajio it is the MRP, and it can be old."""
    address = url.split("//")[-1].split("?")[0]
    with ThreadPoolExecutor() as pool:
        answers = list(pool.map(lambda engine: run_search(engine, address, 1, country), SEARCH_ENGINES))
    place = lambda link: (site_name(link), urlparse(link).path.rstrip("/").lower())
    same = [result for results in answers for result in results if place(result["href"]) == place(url)]
    if not same:
        return ""
    return re.sub(r"^(buy|order|shop for|shop) | online\b.*$|\s*\.\.\..*$", "", same[0]["title"].split(" | ")[0], flags=re.I).strip()


def search_by_link_name(url, country="IN"):
    """The shop refused us, but many links say the product name. If not, a search engine can know it. Then search for that name."""
    name = name_from_link(url) or ask_search_engines(url, country)
    if not name:
        return None
    log(f"Could not read your page. Its name is: {name}. Searching for that name...")
    return {**product_from_text(name, country), "from_link": url}


def visible_currency(price, product):
    """The extra libraries only find the money signs of our country. But a "$" can also be another dollar,
    so then the currency that the page names is better."""
    return ("$" in price and product["currency"]) or country_of(product).currency


def find_your_hidden_price(product, html):
    """Last try for your link: Scrapling, Parsel and PyQuery."""
    price, library = scrapers.find_visible_price(html, product["url"], ["Scrapling", "Parsel", "PyQuery"], product["country"])
    if price:
        log(f"Price found by {library}.")
        product.update(price=to_number(price), currency=visible_currency(price, product), found_by=library)


def read_your_product(browser, url, country="IN"):
    """Try the fast download first. Use the browser if there is no price."""
    url = follow_short_link(url, country)
    log("Running fast download...")
    html, problem = download_fast(url, country)
    product = read_product(html, url, country=country)

    if not product["price"]:
        log(f"Returned: {problem or 'page without a price'}. Running real browser...")
        browser_html, _ = download_many_with_browser(browser, [url], country)[url]
        browser_product = read_product(browser_html, url, country=country)
        if browser_product["title"]:
            html, product = browser_html, browser_product
    if not product["price"]:
        find_your_hidden_price(product, html)
    if not product["title"] and problem != "page not found":
        product = search_by_link_name(url, country) or product

    log(f"Returned title:   {product['title'] or 'nothing'}")
    log(f"Returned price:   {price_text(product)}")
    log(f"Returned stock:   {product['stock']}")
    return product


def product_from_text(text, country="IN"):
    """You typed a name instead of a link, so there is no page to read."""
    title = re.sub(r"\b([a-z]) and ([a-z])\b", r"\1&\2", " ".join(text.split()), flags=re.I)     # h and m -> h&m
    title = re.sub(r"\bhm\b", "h&m", title, flags=re.I)
    return {**read_product("", "", country=country), "title": title,
            "currency": countries.get(country).currency, "is_text": True}


def confirm_currency(product):
    """Many Indian shops do not name their currency. In other countries a .com page can be from anywhere, so we are not sure."""
    if product["currency"]:
        return
    product["currency"] = country_of(product).currency
    if product["price"] and country_of(product).code != "IN":
        product["match"], product["reason"] = "Check details", "currency not confirmed"


def home_currency(site):
    """'amazon.com' -> 'USD', 'shop.co.uk' -> 'GBP', 'shop.com' -> '' (we do not know it)"""
    homes = {country.currency for country in countries.COUNTRIES.values()
             if is_one_of(site, (*country.big_shops, *country.fashion_shops, *country.first_shops))}
    return SITE_CURRENCIES.get(site.split(".")[-1]) or (homes.pop() if len(homes) == 1 else "")


def is_foreign_link(product):
    """Is your link from another country than the one where we search?"""
    country = country_of(product)
    return is_foreign(site_name(product["url"]), country.code) or product["currency"] not in ("", country.currency)


def leave_foreign_link(product):
    """Returns (your linked product, the same product without its price and link). We search with the second one,
    so a price in $ is never compared with prices in ₹."""
    site, country = site_name(product["url"]), country_of(product)
    product["currency"] = product["currency"] or home_currency(site)
    price = countries.money(product["price"], product["currency"])
    log(f"{site} is not a shop for {country.name}. Searching {country.name} for the same product...")
    wanted = {**product, "url": "", "price": None, "mrp": None, "currency": country.currency, "rating": None, "rating_count": 0,
              "reviews": [], "foreign_link": f"{site} ({price})" if price else site}
    return product, wanted


# =====================================================================
# STEP 2: SEARCH THE WEB
# =====================================================================
def make_search_text(product):
    """Name + size + colour: 'Apple iPhone 16 128gb black'"""
    title = product["title"]
    name = short_name(title)
    details = sorted(get_sizes(title)) + [get_shade(title)] + sorted(get_colours(title))
    details = [word for word in details if word and word not in words(name)]
    return " ".join([name] + details[:4])


def load_cache():
    """Load saved search results that are not too old."""
    try:
        cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):       # no file yet, or a broken one
        return {}
    oldest = time.time() - CACHE_HOURS * 3600
    return {key: saved for key, saved in cache.items() if saved["time"] > oldest}


def save_cache(cache):
    CACHE_FILE.write_text(json.dumps(cache), encoding="utf-8")


def run_search(engine, query, result_pages, country="IN", log=log):
    """Run one search. Returns a list of results."""
    results, problem = [], ""
    for page in range(1, result_pages + 1):
        try:
            results += DDGS().text(query, region=countries.get(country).region, backend=engine, page=page)
        except Exception as error:      # nothing found, or the engine is limiting us
            problem = f" Search engine said: {error}" if not results else ""
            break
    log(f"[{engine}] {query}\n    Returned {len(results)} results.{problem}")
    return results


def run_searches(searches, cache, result_pages, country="IN", log=log, on_results=None):
    """Run many searches. searches = [(engine, query), ...]. Returns their results in the same order.
    All engines work at the same time, but each engine gets only one search at a time.
    (Too many at once can get us blocked.) on_results(results) is called after every search."""
    def cache_key(search):
        return " | ".join([*search, f"{result_pages} pages", country])

    def run_one_engine(engine):
        answers = {}
        for search in [search for search in new_searches if search[0] == engine]:
            answers[search] = run_search(*search, result_pages, country, log)
            if on_results:
                on_results(answers[search])
        return answers

    new_searches = [search for search in searches if cache_key(search) not in cache]
    if len(new_searches) < len(searches):
        log(f"Using {len(searches) - len(new_searches)} saved searches.")
    for search in searches if on_results else []:
        if cache_key(search) in cache:
            on_results(cache[cache_key(search)]["results"])
    engines = {engine for engine, query in new_searches}
    with ThreadPoolExecutor(max_workers=len(MORE_ENGINES)) as pool:
        for answers in pool.map(run_one_engine, engines):
            for search, results in answers.items():
                if results:
                    cache[cache_key(search)] = {"time": time.time(), "results": results}
    return [cache.get(cache_key(search), {"results": []})["results"] for search in searches]


def is_foreign(site, country="IN"):
    """True for .ru, .com.au and so on, and for shops of another country like amazon.com when we search in India.
    Other endings like .com and .shop are allowed."""
    ending = site.split(".")[-1]
    if len(ending) == 2 and ending not in (countries.get(country).domain, "co", "io", "ai", "me"):
        return True
    return is_one_of(site, countries.other_country_shops(country))


def is_useful_result(result, product):
    """Keep a search result only if it looks like a shop selling our product."""
    site, title = site_name(result["href"]), result["title"]
    if not site or site == site_name(product["url"]):
        return False
    if any("." + name in "." + site for name in SKIP_SITES) or is_foreign(site, country_of(product).code):
        return False
    if (words(title) & ARTICLE_WORDS) - words(product["title"]):
        return False
    return bool(compare_products(product, {"title": title, "barcode": "", "model": ""})[0])


def add_results(shops, results, product, links_per_site):
    """Add useful links to shops."""
    for result in results:
        if not is_useful_result(result, product):
            continue
        link = result["href"].split("#")[0]
        links = shops.setdefault(site_name(link), [])
        if link not in links and len(links) < links_per_site:
            links.append(link)


def make_web_searches(product, sentences, engines=SEARCH_ENGINES):
    """The first few search sentences, on every engine."""
    name, country = make_search_text(product), country_of(product)
    words_1, words_2 = [text.format(country=country.search_name, domain=country.domain) for text in country.search_words]
    return [(engine, search.format(product=name, country=country.search_name, words_1=words_1, words_2=words_2))
            for engine in engines for search in SEARCHES[:sentences]]


def pick_big_shops(product):
    """Clothes and shoes have their own shops."""
    is_fashion = {singular(word) for word in words(product["title"])} & FASHION_WORDS
    return country_of(product).fashion_shops if is_fashion else country_of(product).big_shops


def make_shop_searches(product, sites, round_number):
    """One search inside each big shop. The engines share the work: Yandex takes shop 1, Yahoo shop 2...
    In the next round they swap, so a shop that was not found gets a second chance."""
    name = make_search_text(product)
    return [(SEARCH_ENGINES[(number + round_number) % len(SEARCH_ENGINES)], f"{name} site:{site}")
            for number, site in enumerate(sites) if site != site_name(product["url"])]


def search_free_engines(product, level, early=None):
    """Search with the free engines. Returns {website: [links]}."""
    shops, cache = {}, load_cache()
    for round_number in range(level["shop_rounds"]):
        searches = make_web_searches(product, level["sentences"], level.get("engines", SEARCH_ENGINES)) if round_number == 0 else []
        for shop_search in make_shop_searches(product, pick_big_shops(product), round_number):
            if shop_search[1].split("site:")[1] not in shops:
                searches.append(shop_search)
        for results in run_searches(searches, cache, level["result_pages"], country_of(product).code,
                                    on_results=early.add if early else None):
            add_results(shops, results, product, level["links_per_site"])
        log(f"Round {round_number + 1} finished. Total websites: {len(shops)}")
    save_cache(cache)
    return shops


def is_google_link(url):
    return "google." in site_name(url)


def find_shops(product, level, early=None):
    """Run the free engines and the APIs of this level at the same time.
    Returns ({website: [links]}, prices from APIs)."""
    name, country = make_search_text(product), country_of(product)
    api_options = level["apis"], log, level["use_all_apis"], country.code
    with ThreadPoolExecutor() as pool:
        api_links = pool.submit(search_apis.find_links, f"{name} buy online {country.search_name}", *api_options)
        api_offers = pool.submit(search_apis.find_offers, name, *api_options)
        shops = search_free_engines(product, level, early)
        links, offers = api_links.result(), api_offers.result()     # wait until they finish

    offers = offers + search_apis.offers_of_links(links)
    links = [link for link in links if not link["href"].startswith("https://google.com/goto")]          # only a person can open these
    links += [{"href": offer["url"], "title": offer["title"]}
              for offer in offers if not is_google_link(offer["url"])]
    add_results(shops, links, product, level["links_per_site"])
    return shops, offers


# =====================================================================
# STEP 3: READ THE PRICE FROM EVERY WEBSITE
# =====================================================================
def check_page(product, page, url, price_readers=()):
    """Check one page. Returns (status, the product on that page).
    price_readers = extra libraries that look for the price if the normal way finds none.
    The product is returned even if the price is missing, because it can have reviews."""
    html, problem = page
    if problem:
        return problem, None
    country = country_of(product)
    other = read_product(html, url, wanted=product, country=country.code)
    other["match"], other["reason"] = compare_products(product, other)

    if not other["match"]:
        return other["reason"], other               # for example 'different colour'
    if other["price"]:
        scrapers.learn_price(html, url, other["price"], price_readers, country.code)
    elif is_article(html):
        return "article, not a shop", other
    else:
        price, library = scrapers.find_visible_price(html, url, price_readers, country.code)
        if not price:
            return "no price", other
        other["price"], other["currency"] = to_number(price), visible_currency(price, other)
        other["match"], other["reason"] = "Check details", f"price found by {library}"
    confirm_currency(other)
    if other["currency"] != country.currency:
        return "different currency", other
    return "ok", other


def better_first(product):
    """Used to pick the best page of one website: in stock, best match, then cheapest."""
    order = ["Exact", "Likely", "Check details"]
    return product["stock"] == "Out of stock", order.index(product["match"]), product["price"]


def check_pages(product, pages, found, rated, price_readers=()):
    """Check many pages. Adds prices to found and ratings to rated.
    Returns links worth trying again."""
    give_up = ("different", "article", "page not found", "product is gone")    # the browser will not help here
    retry = []
    for link, page in pages.items():
        site = site_name(link)
        status, other = check_page(product, page, link, price_readers)
        reviews.add_rating(rated, product, other)
        if status != "ok":
            log(f"  {site}: {status}")
            if not status.startswith(give_up):
                retry.append(link)
            continue
        log(f"  {site}: {price_text(other)}, {other['stock']}, {other['match']} ({other['reason']})")
        if site not in found or better_first(other) < better_first(found[site]):
            found[site] = other
    return retry


def one_link_per_site(links, done):
    """Keep one link for each website that is not done yet."""
    sites = {}
    for link in links:
        if site_name(link) not in done:
            sites.setdefault(site_name(link), link)
    return list(sites.values())


def sites_refusing(pages):
    """Websites that do not want us (error 403, CAPTCHA). We do not search or crawl them."""
    return {site_name(link) for link, (html, problem) in pages.items()
            if problem.startswith(("refused", "anti-bot", polite.ASKED_TO_WAIT))}


def read_all_pages(browser, product, shops, level, want_prices, early=None, want_reviews=True):
    """Returns (products with a price, links we could not read, {shop: product with a rating}).
    Quick ways first. Each next way only gets the websites that have no price yet."""
    found, rated = {}, {}
    libraries, country = level["libraries"], country_of(product)
    if product["url"]:                  # not for a typed name, and not for a link from another country
        reviews.add_rating(rated, product, product)

    def read(pages):
        retry = check_pages(product, pages, found, rated, libraries["prices"])
        log(f"Now we have {len(found)} prices and {len(rated)} ratings.")
        return retry

    # 1. Fast download
    links = [link for shop_links in shops.values() for link in shop_links]
    closed = blocked.shops()
    skipped = [link for link in links if site_name(link) in closed]
    if skipped:
        log(f"Not opened, because these shops refuse programs: {', '.join(sorted(set(map(site_name, skipped))))}")
        links = [link for link in links if link not in skipped]
    log(f"Running fast download of {len(links)} pages...")
    pages = download_many_fast(links, country.code, early)
    retry, refused = read(pages), sites_refusing(pages) | closed
    worked = {site_name(link) for link, (html, problem) in pages.items() if html}

    # Some pages are a list of products. Open the links to our product (Selectolax).
    list_links = [new for link in retry if pages[link][0] and site_name(link) not in found
                  for new in scrapers.find_product_links(pages[link][0], link, product)[:2] if new not in links]
    list_links = list(dict.fromkeys(list_links))
    if list_links:
        log(f"\nRunning Selectolax: found {len(list_links)} product links inside lists...")
        read(download_many_fast(list_links, country.code))
        links += list_links

    # 2. The search box of the shops (MechanicalSoup)
    result_lists = []
    if want_prices and libraries["shop_search"]:
        done = {*found, *refused, site_name(product["url"])}
        sites = [site_name(link) for link in retry] + scrapers.load_shops(country.code)
        sites = [site for site in dict.fromkeys(sites) if site not in done and not is_foreign(site, country.code)][:scrapers.SHOPS_TO_SEARCH]
        log(f"\nRunning MechanicalSoup: searching inside {len(sites)} shops...")
        shop_links, result_lists = scrapers.search_inside_shops(sites, product, make_search_text(product),
                                                                   make_headers(country.code))
        new_links = [link for links_of_shop in shop_links.values() for link in links_of_shop[:2] if link not in links]
        log(f"Returned {len(new_links)} new links.")
        retry += read(download_many_fast(new_links, country.code))

    # 3. Real browser (Playwright). If you only want reviews, a website that gave a rating is already done.
    retry = one_link_per_site(retry, found if want_prices else rated)
    skipped += [link for link in retry if polite.must_leave(link)]                 # the browser may not open them either
    retry = [link for link in retry if link not in skipped]
    retry.sort(key=lambda link: (site_name(link) not in country.browser_first, site_name(link) in refused))
    if level["browser_pages"]:
        log(f"\nRunning real browser for {len(retry[:level['browser_pages']])} websites...")
        pages = download_many_with_browser(browser, retry[:level["browser_pages"]], country.code, not want_reviews)
        retry = read(pages) + retry[level["browser_pages"]:]
        refused |= sites_refusing(pages)
        worked |= {site_name(link) for link, (html, problem) in pages.items() if html}
        blocked.learn({site_name(link) for link, (html, problem) in pages.items() if blocked.is_refusal(problem)}, worked)

    # 4. Crawlers: start at a list of products and follow the links
    for crawler in libraries["crawlers"] if want_prices else []:
        start_links = [link for link in one_link_per_site(result_lists + retry, found)
                       if site_name(link) not in [*refused, *country.big_shops]][:scrapers.CRAWL_SHOPS]
        log(f"\nRunning {crawler} on {len(start_links)} websites...")
        read(scrapers.crawl(crawler, start_links, product))
    if want_prices:
        scrapers.save_shops([site for site, item in found.items() if item["match"] != "Check details"], country.code)
    return list(found.values()), retry + one_link_per_site(skipped, found), rated


OTHER_SOURCES = (*search_apis.PRICE_GROUPS, "another page of this shop")      # not the page of your link


def your_shop(product):
    """'nykaa.com' if you gave a link, else ''"""
    return site_name(product.get("from_link") or product["url"])


def ask_for_your_shop(product, offers, level):
    """Your shop did not show us its price. Google Shopping can know it, so ask once more with the name of that shop."""
    site, apis = your_shop(product), level["apis"].get("Google Shopping")
    if product["price"] or not site or not apis:
        return offers
    if any(offer["price"] and find_offer_shop(offer, [site]) == site and compare_products(product, {**offer, "barcode": "", "model": ""})[0] for offer in offers):
        return offers
    log(f"No price from {site} yet. Asking Google Shopping for this shop...")
    return offers + search_apis.find_offers(f"{make_search_text(product)} {shop_word(site)}", {"Google Shopping": apis}, log, False, country_of(product).code)


def add_your_price(product, found):
    """We could read your page, but it has no price (JioMart): use the price of an API. Your shop stays only one row."""
    site = your_shop(product)
    row = next((item for item in found if site and shop_name(item) == site), None)
    if row and product["title"] and not product["price"] and not product.get("is_text"):
        product.update(price=row["price"], currency=row["currency"], found_by=row.get("group") or "another page of this shop")
        if row["match"] == "Check details":
            product.update(match=row["match"], reason=row["reason"])
        found = [item for item in found if item is not row]
    return found


def find_offer_shop(offer, known_sites):
    """Google Shopping gives a name like 'Reliance Digital'. Turn it into a website name."""
    if offer["url"] and not is_google_link(offer["url"]):
        return site_name(offer["url"])
    seller = re.sub(r"[^a-z0-9]", "", re.sub(r" (india|online|official|store)\b", "", offer["seller"].lower()))
    for site in known_sites:
        if seller and seller in (site.split(".")[0], shop_word(site), re.sub(r"[^a-z0-9]", "", site)):
            return site
    return offer["seller"]


def add_api_offers(product, found, offers, known_sites):
    """Use API prices only for shops whose own page did not give us a price."""
    have_price = {shop_name(item) for item in found}
    if product["price"]:
        have_price.add(site_name(product["url"]))

    best = {}
    for offer in offers:
        if not offer["price"]:
            continue
        other = {**offer, "barcode": "", "model": ""}
        other["match"], other["reason"] = compare_products(product, other)
        other["shop"] = find_offer_shop(offer, known_sites)
        if not other["match"] or any(is_one_of(site, [other["shop"]]) for site in have_price) or not other["shop"]:
            continue
        if other["currency"] != country_of(product).currency:
            continue
        if other["shop"] not in best or better_first(other) < better_first(best[other["shop"]]):
            best[other["shop"]] = other
    if offers:
        log(f"Added {len(best)} prices from APIs.")
    return found + list(best.values())


# =====================================================================
# STEP 4: SHOW THE TABLE
# =====================================================================
def mark_strange_prices(products, your_price=None):
    """An iPhone for 3,925 is not a bargain, it is an accessory, an EMI or a mistake. Show a warning."""
    for item in products:           # your link costs 284, this one 9,990
        if your_price and item["price"] and not your_price / 3 <= item["price"] <= your_price * 3:
            item["match"], item["reason"] = "Check details", "price very different from your link"
    prices = [item["price"] for item in products if item["price"] and item["reason"] != "currency not confirmed"]
    if len(prices) < 3:             # too few prices to know what is normal
        return
    for item in products:
        if item["price"] and item["price"] < median(prices) * 0.4 and item["match"] != "Your link":
            item["match"], item["reason"] = "Check details", "price looks too low"


def sort_key(product):
    """Cheapest first. Sold out rows, and rows we are not sure about, go to the bottom."""
    return (product["stock"] == "Out of stock", product["match"] == "Check details",
            product["price"] or float("inf"))


def show_table(products, country="IN"):
    table = Table(title="Price comparison", show_lines=True)
    for column in ("Website", "Product", "Price", countries.get(country).list_price, "Stock", "Match", "Read from"):
        table.add_column(column, overflow="fold")
    for product in products:
        mrp = f"{product['mrp']:,.0f}" if product["mrp"] else "-"
        match = product["match"]
        if match == "Check details":
            match += f" ({product['reason']})"
        table.add_row(shop_name(product), product["title"][:80],
                      price_text(product), mrp, product["stock"], match,
                      product.get("source", "Website"))
    console.print(table)


def make_notes(product):
    """Short explanations to show below the prices."""
    notes = [f"Prices checked at {time.strftime('%d %b %Y, %I:%M %p')}. "
             "Bank offers, coupons and exchange offers are not included."]
    country = country_of(product)
    if product.get("read_at"):
        notes.append(f"We read some of these pages already at {time.strftime('%I:%M %p', time.localtime(product['read_at']))}, "
                     "so the shops do not get too many visits. Check the price in the shop before you buy.")
    if country.note:
        notes.append(country.note)
    if product.get("foreign_link"):
        notes.append(f"Your link is from another country: {product['foreign_link']}. It is not in the list, "
                     f"because we compare only prices in {country.name} ({country.currency}).")
    if product.get("found_by"):
        notes.append(f"Your shop did not show its price. This one is from {product['found_by']}, so please check it on the page of the shop."
                     if product["found_by"] in OTHER_SOURCES
                     else "The price of your link was hard to find on its page, so please check it there.")
    if product.get("from_link"):
        notes.append(f"{site_name(product['from_link'])} did not let us read your link, so we searched for the name in it: "
                     f"{product['title']}. Colour or size can differ between shops.")
    elif product.get("is_text"):
        notes.append("You typed a name, so colour, storage or size can differ between shops. "
                     "Add them to the name to compare one exact version.")
    if product.get("limited"):
        notes.append(f"Today's limit is reached for: {', '.join(product['limited'])}. So there can be fewer prices until tomorrow.")
    if product.get("is_text"):
        if not get_model_numbers(product["title"]):
            notes.append("Your name has no model number, so these can be DIFFERENT products of this kind. "
                         "For one exact product, paste its link or type its full name.")
    return notes


def show_links(heading, links):
    if links:
        console.print(heading)
    for link in links:
        console.print("  " + link, markup=False, soft_wrap=True)


# =====================================================================
# RUN ALL THE STEPS
# =====================================================================
def ask(number, question, check):
    """Take answer 1, 2, 3 or 4 from the command line, or ask for it. Asks again if it is not valid."""
    answer = sys.argv[number] if len(sys.argv) > number else input(question)
    while check(answer.strip()) is None:
        answer = input("Not valid. " + question)
    return check(answer.strip())


def check_product(answer):
    """Returns a full link, or the product name. None = not valid."""
    if answer.startswith(("http://", "https://")):
        return answer
    if re.match(r"[\w-]+(\.[\w-]+)+/\S+$", answer):        # www.amazon.in/dp/123
        return "https://" + answer
    return answer if len(words(answer)) >= 2 or re.search(r"[a-z]\d", answer.lower()) else None


def check_level(answer):
    answer = answer.lower() or DEFAULT_LEVEL
    return answer if answer in LEVELS else None


def check_choice(answer):
    answer = answer or "3"
    return answer if answer in ("1", "2", "3") else None


def check_country(answer):
    """'us', 'USA' or 'united states' -> 'US'. Enter = 'IN'"""
    answer = answer.lower() or countries.DEFAULT.lower()
    return next((code for code, country in countries.COUNTRIES.items() if answer in (code.lower(), *country.places)), None)


def compare(answer, level_name, choice, country="IN"):
    """STEP 1, 2 and 3. main() below shows the result in the terminal, comparison/services.py on the website.
    answer = a link or a name. choice = "1" prices, "2" reviews and ratings, "3" both.
    country = where to buy: "IN", "US", "GB" or "AE".
    Returns everything we found, or None if the page of your link could not be read."""
    messages.clear()
    polite.reused.clear()
    level, country = LEVELS[level_name], countries.get(country).code
    want_prices, want_reviews = choice in ("1", "3"), choice in ("2", "3")
    log(f"Level {level_name}. {'All APIs run together' if level['use_all_apis'] else 'First API that works is used'}:"
        if level["apis"] else f"Level {level_name}. Free search engines only, no APIs.")
    for group_name, names in level["apis"].items():
        log(f"    {group_name}: {', '.join(names)}")
    log(f"Country: {countries.get(country).name}")
    log(f"Libraries: {', '.join(scrapers.library_names(level['libraries']))}")

    with sync_playwright() as playwright, ThreadPoolExecutor(max_workers=1) as background:
        browser = playwright.chromium.launch()      # sync_playwright() closes it, also after an error or Ctrl+C

        log_step("STEP 1: Reading your product")
        if answer.startswith("http"):
            product = read_your_product(browser, answer, country)
            product["match"] = "Your link"
        else:
            product = product_from_text(answer, country)
            log(f"You typed a name: {product['title']}")
        if not product["title"]:
            return None
        your_link = None
        if is_foreign_link(product):
            your_link, product = leave_foreign_link(product)
        confirm_currency(product)

        log_step("STEP 2: Searching the web")
        early = EarlyDownloads(product, level)
        try:
            shops, offers = find_shops(product, level, early)
            if want_prices and not your_link:
                offers = ask_for_your_shop(product, offers, level)

            log_step(f"STEP 3: Reading {len(shops)} websites")
            if want_reviews:            # finds articles and videos while we read the shops
                extra = background.submit(reviews.find_miscellaneous, product, level)
            found, unread, rated = read_all_pages(browser, product, shops, level, want_prices, early, want_reviews)
        finally:
            early.stop()
        articles, videos = extra.result() if want_reviews else ([], [])

    found = add_api_offers(product, found, offers, [*filter(None, [your_shop(product)]), *shops, *country_of(product).big_shops, *country_of(product).fashion_shops])
    if want_prices and not your_link:
        found = add_your_price(product, found)
    if product.get("from_link"):
        your_site = site_name(product["from_link"])
        unread = [product["from_link"]] + [link for link in unread if site_name(link) != your_site]
    priced_shops = {shop_name(item) for item in found}
    mark_strange_prices(found, product["price"] if product.get("match") == "Your link" else None)
    if want_reviews:
        reviews.add_api_ratings(rated, product, offers)
        articles, videos = reviews.sort_miscellaneous(articles, videos, rated, level["articles"])
    product["read_at"] = min(polite.reused, default=None)
    product["limited"] = search_apis.limited_today(level["apis"])
    return {
        "product": product,
        "your_link": your_link,         # only if your link is from another country, with its own currency
        "products": sorted(found if product.get("is_text") or your_link else [product] + found, key=sort_key),
        "unread": [link for link in unread if site_name(link) not in priced_shops],     # no price there
        "refused": blocked.shops(times=1) | {site_name(link) for link in unread if polite.is_closed(link)} | {site_name(product["from_link"]) if product.get("from_link") else ""},      # why we could not read them
        "rated": rated, "articles": articles, "videos": videos,
    }


def main():
    answer = ask(1, "Product link or name (brand + model): ", check_product)
    level_name = ask(2, f"Level: low, medium, high or ultra (Enter = {DEFAULT_LEVEL}): ", check_level)
    choice = ask(3, "Press 1 for prices, 2 for reviews and ratings, 3 for both (Enter = 3): ", check_choice)

    # With 3 answers on the command line we do not ask for the country
    country = countries.DEFAULT if len(sys.argv) == 4 else ask(4, "Country: IN, US, GB or AE (Enter = IN): ", check_country)

    result = compare(answer, level_name, choice, country)
    if not result:
        sys.exit(NOT_READABLE)

    products = result["products"]
    if choice in ("1", "3"):
        log_step("STEP 4: Showing the prices")
        show_table(products, country)
        for note in make_notes(result["product"]):
            console.print(note)
        show_links("Links:", [item["url"] for item in products])
        show_links("Could not read a price here, open these yourself:", result["unread"])
    if choice in ("2", "3"):
        prices = {shop_name(item): price_text(item) for item in products if item["price"]}
        reviews.show_reviews(result["rated"], prices, result["articles"], result["videos"])


if __name__ == "__main__":
    main()
