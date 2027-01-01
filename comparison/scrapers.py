"""
Scraping libraries for price_compare.py. All of them are free and need no key.
Each library has one job. A higher level uses more of them (see LEVEL_LIBRARIES).

    READ A PAGE           BeautifulSoup + lxml    the normal way, used first (in price_compare.py)
    FIND A HIDDEN PRICE   Scrapling, Parsel, PyQuery      only if the normal way found no price
    FIND PRODUCT LINKS    Selectolax
    SEARCH INSIDE A SHOP  MechanicalSoup          types the name in the shop's own search box
    CRAWL A SHOP          Scrapy (fast), Crawlee (real browser)    follows links to the product
    READ AN ARTICLE       trafilatura, readability-lxml, jusText   for the verdict in reviews.py

The libraries are imported inside the functions. So a level only loads what it needs.
A shop that refuses us (error 403) or shows a CAPTCHA is left alone. We do not try to get around it.
"""

import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse

ROOT = Path(__file__).parent.parent         # the project folder, where price_compare.py is
if __name__ == "__main__":                  # crawl() starts this file again, then Python must know the project folder
    sys.path[0] = str(ROOT)

from comparison import countries, polite    # noqa: E402

# =====================================================================
# WHICH LIBRARIES EACH LEVEL USES
# "crawlers" and "articles" are used from left to right, until everything is found.
# =====================================================================
LEVEL_LIBRARIES = {
    "low": {
        "prices": [], "shop_search": False, "crawlers": [], "articles": []},
    "medium": {
        "prices": ["Scrapling"], "shop_search": True, "crawlers": [],
        "articles": ["trafilatura"]},
    "high": {
        "prices": ["Scrapling", "Parsel", "PyQuery"], "shop_search": True, "crawlers": ["Scrapy"],
        "articles": ["trafilatura", "readability-lxml"]},
    "ultra": {
        "prices": ["Scrapling", "Parsel", "PyQuery"], "shop_search": True, "crawlers": ["Scrapy", "Crawlee"],
        "articles": ["trafilatura", "readability-lxml", "jusText"]},
}

# Shops to search with MechanicalSoup. This is only the start: every shop that gives a price
# is added to known_shops.json, so the list grows by itself. Other countries: see first_shops in countries.py
FIRST_SHOPS = list(countries.get("IN").first_shops)
SHOPS_FILE = ROOT / "known_shops.json"
SHOPS_TO_SEARCH = 24        # in one run
SHOP_SEARCH_WORKERS = 8     # shops to search at the same time
CRAWL_SECONDS = 25          # stop a crawler after this time
CRAWL_PAGES = 30            # and after this many pages
CRAWL_SHOPS = 8             # shops to crawl
MEMORY_FILE = ROOT / "price_places.db"      # Scrapling remembers where prices were

BUY_PATTERN = r"add to (cart|bag|basket)|buy now"
SEARCH_BOXES = ('input[type="search"], input[name="q"], input[name="s"], input[name="search"], '
                'input[name="text"], input[name="query"], input[name="keyword"]')


def library_names(libraries):
    """All library names of a level, to show them at the start."""
    names = ["BeautifulSoup", "lxml", "Selectolax"] + libraries["prices"]
    names += ["MechanicalSoup"] if libraries["shop_search"] else []
    return names + libraries["crawlers"] + libraries["articles"]


# =====================================================================
# FIND A HIDDEN PRICE (returns the text, like '₹1,64,900', or '')
# =====================================================================
def is_price(text, country="IN"):
    """'₹69,900' is a price in India, '$999' in the USA. The whole text must be a price."""
    signs = "|".join(re.escape(sign) for sign in countries.get(country).signs)
    return bool(re.fullmatch(rf"\s*({signs})\s*\d[\d,]*(\.\d+)?\s*(/-)?\s*", text or ""))


def to_number(price):
    """'₹1,64,900' -> 164900.0"""
    digits = re.search(r"\d[\d,]*(\.\d+)?", price or "")
    return float(digits.group().replace(",", "")) if digits else None


def open_with_memory(html, url):
    import logging
    from scrapling.parser import Selector
    logging.getLogger("scrapling").setLevel(logging.ERROR)
    return Selector(html, url=url, adaptive=True, storage_args={"storage_file": str(MEMORY_FILE), "url": url})


def remember_place(html, url, price, country="IN"):
    """The normal way found this price. Save where it is on the page, once for each website."""
    page = open_with_memory(html, url)
    if page.retrieve("price"):
        return
    for tag in page.css("span, div, p, strong, b, h2, h3, h4"):
        if is_price(str(tag.text), country) and to_number(str(tag.text)) == price:
            page.save(tag, "price")
            return


def price_with_scrapling(html, url, country="IN"):
    """Look in the place where this website had its price before, even if the design changed a little."""
    page = open_with_memory(html, url)
    place = page.retrieve("price")
    # 90 = the place must look 90% the same. With a lower number we found wrong prices.
    matches = page.relocate(place, percentage=90, selector_type=True) if place else []
    return next((str(tag.text) for tag in matches if is_price(str(tag.text), country)), "")


def price_with_parsel(html, url, country="IN"):
    """XPath can say: the first price that comes AFTER the big title. Crossed-out prices are skipped."""
    from parsel import Selector
    texts = Selector(html).xpath("//h1/following::*[not(self::del or self::s or self::strike or self::script)]/text()")
    return next((text for text in texts.getall() if is_price(text, country)), "")


def price_with_pyquery(html, url, country="IN"):
    """Start at the 'Add to cart' button and go up, until a box has a price in it."""
    from pyquery import PyQuery
    page = PyQuery(html)
    page("del, s, strike, script, style").remove()
    for button in page("button, a, input").items():
        if not re.search(BUY_PATTERN, button.text() or button.attr("value") or "", re.I):
            continue
        for box in list(button.parents().items())[::-1][:6]:        # the nearest box first
            price = next((line for line in box.text().splitlines() if is_price(line, country)), "")
            if price:
                return price
    return ""


learned = set()         # websites we already did in this run


def learn_price(html, url, price, names, country="IN"):
    site = urlparse(url).netloc
    if "Scrapling" in names and site not in learned:
        learned.add(site)
        try:
            remember_place(html, url, price, country)
        except Exception:           # only a bonus, so a problem here is not important
            pass


def find_visible_price(html, url, names, country="IN"):
    """Returns (price text, who found it). A page is full of other prices (offers, similar products),
    so Parsel and PyQuery count only if both find the same price."""
    if not names or not re.search(BUY_PATTERN, html, re.I):         # no buy button = not a product page
        return "", ""
    try:
        price = price_with_scrapling(html, url, country) if "Scrapling" in names else ""
        if price:
            return price, "Scrapling"
        if "Parsel" in names and "PyQuery" in names:
            price = price_with_parsel(html, url, country)
            if price and to_number(price) == to_number(price_with_pyquery(html, url, country)):
                return price, "Parsel + PyQuery"
    except Exception:               # strange HTML
        pass
    return "", ""


# =====================================================================
# FIND PRODUCT LINKS
# =====================================================================
def find_item_lists(data):
    """Some shops, like Myntra, make their list with JavaScript. But they hide the same list in the page
    for Google (JSON-LD 'ItemList'). Find it, however deep. Returns [(link, title)]."""
    if isinstance(data, list):
        return [found for part in data for found in find_item_lists(part)]
    if not isinstance(data, dict):
        return []
    if data.get("@type") != "ItemList":
        return [found for value in data.values() for found in find_item_lists(value)]
    found = []
    for entry in data.get("itemListElement") or []:
        if isinstance(entry, dict):
            item = entry["item"] if isinstance(entry.get("item"), dict) else {}
            found.append((entry.get("url") or item.get("url"), entry.get("name") or item.get("name")))
    return found


def find_links(html, url):
    """All links of a page with their text. Selectolax is very fast, good for long product lists."""
    from selectolax.lexbor import LexborHTMLParser
    page, found, links = LexborHTMLParser(html), [], {}
    for script in page.css('script[type="application/ld+json"]'):
        try:
            found += find_item_lists(json.loads(script.text(), strict=False))
        except ValueError:          # broken JSON
            continue
    found += [(tag.attributes.get("href"), tag.attributes.get("title") or tag.text(separator=" "))
              for tag in page.css("a[href]")]

    for link, title in found:
        try:
            link, title = urljoin(url, str(link or "")).split("#")[0], " ".join(str(title or "").split())
        except ValueError:          # a broken link
            continue
        if link.startswith("http") and len(title) > len(links.get(link, "")):
            links[link] = title
    return [{"href": link, "title": title} for link, title in links.items()]


def find_product_links(html, url, product):
    """Only links to our product, on the same website."""
    import price_compare as pc
    return [link["href"] for link in find_links(html, url)
            if pc.site_name(link["href"]) == pc.site_name(url) and link["href"] != url
            and pc.is_useful_result(link, product)]


# =====================================================================
# SEARCH INSIDE A SHOP
# =====================================================================
def load_shops_file():
    """{"IN": ["croma.com"], "US": ["bestbuy.com"]}. An old file is only a list, those are shops in India."""
    try:
        saved = json.loads(SHOPS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):           # no file yet, or a broken one
        return {}
    return saved if isinstance(saved, dict) else {"IN": saved}


def load_shops(country="IN"):
    saved = load_shops_file().get(country, [])
    return saved + [shop for shop in countries.get(country).first_shops if shop not in saved]


def save_shops(new_shops, country="IN"):
    """The newest shops go first."""
    shops = list(dict.fromkeys([*new_shops, *load_shops(country)]))
    SHOPS_FILE.write_text(json.dumps({**load_shops_file(), country: shops}, indent=2), encoding="utf-8")


def search_one_shop(site, name, headers):
    """Open the shop, type the product name in its search box. Returns (html, url) of the results."""
    import mechanicalsoup
    try:
        with mechanicalsoup.StatefulBrowser(soup_config={"features": "lxml"}) as browser:
            browser.session.headers.update(headers)
            home = f"https://{site}/"
            if polite.find_problem(home):
                return "", ""
            with polite.turn(home):
                if not browser.open(home, timeout=8).ok or not browser.page:
                    return "", ""
            for form in browser.page.select("form"):
                box = form.select_one(SEARCH_BOXES)
                if box and box.get("name"):
                    browser.select_form(form)
                    browser[box["name"]] = name
                    results = f"{urljoin(browser.url, form.get('action') or '')}?{urlencode({box['name']: name})}"
                    if polite.find_problem(results):            # many shops close their search to programs
                        return "", ""
                    with polite.turn(results):
                        reply = browser.submit_selected(timeout=8)
                    return (reply.text, reply.url) if reply.ok else ("", "")
    except Exception:               # slow shop, broken form, no connection ...
        pass
    return "", ""


def search_inside_shops(sites, product, name, headers):
    """Search many shops at the same time. Returns ({shop: [product links]}, [pages with results])."""
    with ThreadPoolExecutor(max_workers=SHOP_SEARCH_WORKERS) as pool:
        pages = list(pool.map(lambda site: search_one_shop(site, name, headers), sites))
    links = {site: find_product_links(html, url, product) for site, (html, url) in zip(sites, pages) if html}
    return {site: found for site, found in links.items() if found}, [url for html, url in pages if html]


# =====================================================================
# CRAWL A SHOP: open the start pages and follow the links to our product
# Each crawler runs in its own Python process, because it needs its own event loop.
# =====================================================================
def crawl(name, start_links, product):
    """Returns {link: (html, '')}, the same format as the downloads in price_compare.py.
    The new process finds the country in the product: product["country"]."""
    if not start_links:
        return {}
    with tempfile.TemporaryDirectory() as folder:
        job, answer = Path(folder, "job.json"), Path(folder, "answer.json")
        job.write_text(json.dumps({"links": start_links, "product": product}), encoding="utf-8")
        try:
            subprocess.run([sys.executable, __file__, name, str(job), str(answer)], cwd=folder,
                           timeout=CRAWL_SECONDS + 20, capture_output=True)
            pages = json.loads(answer.read_text(encoding="utf-8"))
        except (subprocess.TimeoutExpired, OSError, ValueError):
            return {}
    return {link: (html, "") for link, html in pages.items() if link not in start_links}


def crawl_with_scrapy(start_links, product):
    import scrapy
    from scrapy.crawler import CrawlerProcess
    import price_compare as pc
    pages = {}

    class ProductSpider(scrapy.Spider):
        name = "products"

        async def start(self):
            for link in start_links:
                yield scrapy.Request(link, self.read_list)

        def read_list(self, response):
            for link in find_product_links(response.text, response.url, product)[:2]:
                yield scrapy.Request(link, self.read_product)

        def read_product(self, response):
            if not pc.find_block(response.text):
                pages[response.url] = response.text

    process = CrawlerProcess({
        "USER_AGENT": pc.HEADERS["User-Agent"], "ROBOTSTXT_OBEY": True,     # follow the shop's rules
        "CONCURRENT_REQUESTS": 8, "CONCURRENT_REQUESTS_PER_DOMAIN": 1, "DOWNLOAD_DELAY": 1.5,  # be polite
        "DOWNLOAD_TIMEOUT": 10,
        "RETRY_ENABLED": False, "CLOSESPIDER_TIMEOUT": CRAWL_SECONDS, "CLOSESPIDER_PAGECOUNT": CRAWL_PAGES,
        "DEFAULT_REQUEST_HEADERS": {"Accept-Language": pc.make_headers(product.get("country"))["Accept-Language"]},
        "LOG_ENABLED": False, "TELNETCONSOLE_ENABLED": False})
    process.crawl(ProductSpider)
    process.start()
    return pages


def crawl_with_crawlee(start_links, product):
    """Opens pages in a real browser, so it also sees lists that are made with JavaScript."""
    import asyncio
    from datetime import timedelta
    from crawlee import ConcurrencySettings, Request
    from crawlee.crawlers import PlaywrightCrawler
    from crawlee.storage_clients import MemoryStorageClient
    import price_compare as pc
    pages = {}

    async def run():
        crawler = PlaywrightCrawler(
            headless=True, browser_type="chromium", fingerprint_generator=None,     # no disguise
            browser_new_context_options={"locale": pc.country_of(product).language},
            respect_robots_txt_file=True, storage_client=MemoryStorageClient(), configure_logging=False,
            max_requests_per_crawl=CRAWL_PAGES, max_request_retries=0,
            goto_options={"wait_until": "domcontentloaded"}, navigation_timeout=timedelta(seconds=10), request_handler_timeout=timedelta(seconds=15),
            concurrency_settings=ConcurrencySettings(desired_concurrency=4, max_concurrency=4))

        @crawler.router.default_handler
        async def read_page(context):
            await context.page.wait_for_timeout(3000)           # wait until JavaScript is ready
            html, url = await context.page.content(), context.page.url
            if pc.find_block(html):
                return
            links = context.request.user_data.get("next")
            if links is None:                                   # the start page: a list of products
                links = find_product_links(html, url, product)[:2]
            else:
                pages[url] = html
            if links:                                           # one after the other, so a shop never gets two visits at once
                await context.add_requests([Request.from_url(links[0], user_data={"next": list(links[1:])})])

        try:
            await asyncio.wait_for(crawler.run(start_links), CRAWL_SECONDS)
        except asyncio.TimeoutError:
            pass                                                # keep the pages we already have

    asyncio.run(run())
    return pages


CRAWLERS = {"Scrapy": crawl_with_scrapy, "Crawlee": crawl_with_crawlee}


# =====================================================================
# READ AN ARTICLE (returns only the story, without menus and adverts)
# =====================================================================
def text_with_trafilatura(html):
    import trafilatura
    return trafilatura.extract(html, include_comments=False, include_tables=False) or ""


def text_with_readability(html):
    from bs4 import BeautifulSoup
    from readability import Document
    return BeautifulSoup(Document(html).summary(), "lxml").get_text("\n", strip=True)


def text_with_justext(html):
    import justext
    paragraphs = justext.justext(html.encode("utf-8"), justext.get_stoplist("English"), encoding="utf-8")
    return "\n".join(paragraph.text for paragraph in paragraphs if not paragraph.is_boilerplate)


ARTICLE_READERS = {"trafilatura": text_with_trafilatura, "readability-lxml": text_with_readability,
                   "jusText": text_with_justext}


def find_verdict(text):
    """The first sentence that sounds like a conclusion."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if len(sentence) > 50 and re.search(r"\b(verdict|overall|in conclusion|worth (it|buying)|"
                                            r"recommend|should you buy)\b", sentence, re.I):
            return sentence.strip()
    return ""


def read_verdict(html, names):
    """Try the libraries one by one, until one finds a verdict."""
    for name in names:
        try:
            verdict = find_verdict(ARTICLE_READERS[name](html))
        except Exception:           # strange HTML must not stop the others
            continue
        if verdict:
            return verdict
    return ""


# =====================================================================
# crawl() starts this file again in a new process: python comparison/scrapers.py Scrapy job.json answer.json
# =====================================================================
if __name__ == "__main__":
    crawler_name, job_file, answer_file = sys.argv[1:]
    task = json.loads(Path(job_file).read_text(encoding="utf-8"))
    result = CRAWLERS[crawler_name](task["links"], task["product"])
    Path(answer_file).write_text(json.dumps(result), encoding="utf-8")
