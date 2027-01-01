"""
Price history: every search saves the prices that it found, with the date. So the history starts on the day of the first search.
(No free service sells old prices of all Indian shops, see "Price history" in README.md.)

One product page of one shop has one price for each day. It is saved in the small file price_history.db (SQLite, part of Python).

    history.save(products)              after a search
    history.for_products(products)      the history of these shops, for the API
    history.update()                    read the saved pages again, without any API:  python manage.py update_prices
"""

import os
import re
import sqlite3
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from statistics import pstdev
from threading import Thread
from urllib.parse import parse_qsl, urlencode, urlparse

from django.utils import timezone

import price_compare as pc
from comparison import countries

# On a server, DATA_FOLDER must be a disk that stays after a restart. Else the history is lost.
FILE = Path(os.environ.get("DATA_FOLDER") or Path(__file__).parent.parent) / "price_history.db"
KEEP_DAYS = 400             # older prices are deleted
UPDATE_DAYS = 30            # update() reads only products that somebody searched in this time
UPDATE_PAGES = 500          # and not more pages than this in one day
UPDATE_HOUR = 6             # the daily update starts after 6 in the morning

TABLES = """
CREATE TABLE IF NOT EXISTS pages (page TEXT PRIMARY KEY, url TEXT, shop TEXT, title TEXT, country TEXT, currency TEXT, searched TEXT);
CREATE TABLE IF NOT EXISTS prices (page TEXT, day TEXT, price REAL, PRIMARY KEY (page, day));
"""

# Parts of a link that only say where a visitor came from, or which seller he saw
TRACKING = re.compile(r"^(utm_.*|.*clid|gad_.*|gbraid|wbraid|_gl|srsltid|ref|ref_|tag|affid|aff.*|source|src|cmpid|campaign.*|lid|marketplace|store|spotlight.*|otracker.*"
                      r"|fm|iid|ppt|ppn|ssid|q|qid|sr|keywords|crid|sprefix|dib.*|th|psc|smid|ascsubtag|linkcode|_pos|_sid|_ss|_fid|variant_source)$", re.I)


# These links name one exact version, so the size and colour in the title are not needed
EXACT_LINK = re.compile(r"/dp/\w{10}$|[?&](pid|variant)=")
STOP_SIGNS = ("refused", "anti-bot", "website error", "too slow", "connection failed", "the shop asked")       # then we leave this shop alone today


# =====================================================================
# SMALL HELPERS
# =====================================================================
def connect():
    file = sqlite3.connect(FILE, timeout=10)
    try:
        file.executescript(TABLES)
    except sqlite3.Error:                           # a broken file
        file.close()
        raise
    return file


def today():
    return timezone.localdate().isoformat()


def day_before(days):
    return (timezone.localdate() - timedelta(days=days)).isoformat()


def plain_link(url):
    """The same page must always give the same text:
    'https://www.amazon.in/Sony-WH/dp/B09XS7JWHH/ref=sr_1?th=1' -> 'amazon.in/dp/B09XS7JWHH'"""
    site, path = pc.site_name(url), urlparse(url).path.rstrip("/")
    amazon = re.search(r"/(?:dp|gp/product|gp/aw/d)/(\w{10})(?:/|$)", path)
    if amazon and site.startswith("amazon."):
        return f"{site}/dp/{amazon[1].upper()}"
    if site.endswith("myntra.com") and re.search(r"/\d{5,}(/buy)?$", path):
        return f"{site}/{re.findall(r'[0-9]{5,}', path)[-1]}"
    path = re.sub(r"^/collections/[^/]+(?=/products/)", "", path)           # Shopify: one product in many collections
    path = re.sub(r"^(?:/dl)?/[^/]+(?=/p/itm)", "", path)                           # Flipkart: the name in the link can be anything
    question = sorted((name, value) for name, value in parse_qsl(urlparse(url).query) if not TRACKING.match(name)
                      and (name == "pid" or site != "flipkart.com"))
    return f"{site}{path}" + (f"?{urlencode(question)}" if question else "")


def page_id(item):
    """Which page is this? One page can sell several sizes and colours, so they are part of the name.
    An API price has often only a Google link, which changes every day. Then we use the shop and the title."""
    title = item["title"]
    is_page = item["url"].startswith("http") and not pc.is_google_link(item["url"])
    page = plain_link(item["url"]) if is_page else f"{pc.shop_name(item)} {' '.join(sorted(pc.words(title)))}".lower()
    is_exact = is_page and EXACT_LINK.search(page)
    version = [] if is_exact else sorted({*pc.get_sizes(title), *pc.get_colours(title)})
    return pc.drop_half_emojis(" | ".join([page, item["currency"], *version]))


def can_save(item):
    """Only prices that we are sure about. 'Out of stock' is not a price that you could pay."""
    return bool(item["price"]) and item["match"] != "Check details" and item["stock"] != "Out of stock" and not item.get("found_by")


# =====================================================================
# SAVE
# =====================================================================
def write(items, searched=None):
    """searched = the day of the last search. The daily update does not know it, and never replaces the price of a search."""
    with closing(connect()) as file, file:
        for item in items:
            page = page_id(item)
            if searched:
                file.execute("REPLACE INTO pages VALUES (?, ?, ?, ?, ?, ?, ?)", (page, item["url"], pc.shop_name(item), pc.drop_half_emojis(item["title"]),
                                                                                 item.get("country") or "", item["currency"], searched))
            file.execute(f"INSERT OR {'REPLACE' if searched else 'IGNORE'} INTO prices VALUES (?, ?, ?)", (page, today(), item["price"]))


def save(products, country=countries.DEFAULT):
    """Save today's prices of a search. A problem here must never stop the search."""
    try:
        write([{**item, "country": country} for item in products if can_save(item)], today())
    except Exception as error:
        pc.show(f"The price history could not be saved: {error}")


# =====================================================================
# READ
# =====================================================================
def read_points(pages):
    """{page: [("2026-12-30", 22999.0), ...]}, the oldest first"""
    found = defaultdict(list)
    with closing(connect()) as file:
        for page in pages:
            found[page] = file.execute("SELECT day, price FROM prices WHERE page = ? ORDER BY day", (page,)).fetchall()
    return found


def make_point(day, price, shop, currency):
    return {"date": day, "price": price, "text": countries.money(price, currency), "shop": shop}


def describe_points(points):
    """Is today's price a good one? It needs some days of history to be useful."""
    prices, latest = [point["price"] for point in points], points[-1]["price"]
    month = [point["price"] for point in points if point["date"] >= day_before(30)] or prices
    average = sum(prices) / len(prices)
    return {"average": round(average, 2), "average_30_days": round(sum(month) / len(month), 2), "latest": points[-1],
            "percent_below_highest": round(100 * (1 - latest / max(prices)), 1),
            "volatility": round(100 * pstdev(prices) / average, 1),             # 0 = the price never changes
            "is_good_time": latest <= min(prices) * 1.03 and latest < average if len(points) >= 7 else None}


def for_products(products):
    """The history of the shops in this result, or None. points = the lowest price of every day, and which shop had it."""
    items = {page_id(item): item for item in products if can_save(item)}
    if not items:
        return None
    try:
        saved = read_points(items)
    except Exception as error:
        pc.show(f"The price history could not be read: {error}")
        return None
    currency = next(iter(items.values()))["currency"]
    shops = [{"shop": pc.shop_name(item), "url": item["url"], "title": item["title"],
              "points": [make_point(day, price, pc.shop_name(item), currency) for day, price in saved[page]]}
             for page, item in items.items() if saved[page]]
    all_points = [point for shop in shops for point in shop["points"]]
    if not all_points:
        return None
    lowest_of_day = {}
    for point in sorted(all_points, key=lambda point: (point["date"], point["price"])):
        lowest_of_day.setdefault(point["date"], point)
    points = list(lowest_of_day.values())
    return {"currency": currency, "since": points[0]["date"], "days": len(points), "points": points, "shops": shops,
            "lowest": min(points, key=lambda point: point["price"]), "highest": max(points, key=lambda point: point["price"]),
            **describe_points(points)}


# =====================================================================
# THE DAILY UPDATE: read the saved pages again. It uses no API and no browser
# =====================================================================
def pages_to_update():
    """{shop: [saved page, ...]} of everything that has no price today"""
    with closing(connect()) as file:
        file.row_factory = sqlite3.Row
        rows = file.execute("SELECT *, (SELECT price FROM prices WHERE prices.page = pages.page ORDER BY day DESC LIMIT 1) AS last FROM pages WHERE searched >= ? AND url LIKE 'http%' AND page NOT IN (SELECT page FROM prices WHERE day = ?) "
                            "ORDER BY searched DESC LIMIT ?", (day_before(UPDATE_DAYS), today(), UPDATE_PAGES)).fetchall()
    shops = defaultdict(list)
    for row in rows:
        if not pc.is_google_link(row["url"]):
            shops[pc.site_name(row["url"])].append(dict(row))
    return shops


def read_again(row):
    """Returns (the product with today's price or None, the problem)."""
    page = pc.download_fast(row["url"], row["country"])
    status, item = pc.check_page(pc.product_from_text(row["title"], row["country"]), page, row["url"])
    is_same = status == "ok" and page_id(item) == row["page"] and item["currency"] == row["currency"] and can_save(item)
    # Suddenly 999 instead of 30,000 is an EMI or a mistake. A search checks that too, see mark_strange_prices()
    is_normal = is_same and row["last"] * 0.4 <= item["price"] <= row["last"] * 3
    return (item if is_normal else None), page[1]


def update_shop(rows):
    """One page after the other, so a shop never gets many requests together. Returns how many prices were saved."""
    saved = 0
    for row in rows:
        try:
            item, problem = read_again(row)
            if item:
                write([item])
                saved += 1
        except Exception as error:                  # one strange page must not stop the others
            pc.show(f"{row['url']}: {error}")
            continue
        if problem.startswith(STOP_SIGNS):
            break
        time.sleep(1)
    return saved


def update():
    """Returns (how many prices were saved, how many pages we tried)."""
    shops = pages_to_update()
    with ThreadPoolExecutor(max_workers=8) as pool:
        saved = sum(pool.map(update_shop, shops.values()))
    with closing(connect()) as file, file:
        file.execute("DELETE FROM prices WHERE day < ?", (day_before(KEEP_DAYS),))
        file.execute("DELETE FROM pages WHERE page NOT IN (SELECT page FROM prices)")
    return saved, sum(map(len, shops.values()))


def update_every_day():
    done = ""
    while True:
        if done != today() and timezone.localtime().hour >= UPDATE_HOUR:
            done = today()
            try:
                pc.show("Price history: {} of {} pages updated.".format(*update()))
            except Exception as error:              # try again tomorrow
                pc.show(f"The daily price update stopped: {error}")
        time.sleep(600)


def start_daily_update():
    """config/wsgi.py calls this. It is off, until you set UPDATE_PRICES=1."""
    if os.environ.get("UPDATE_PRICES") == "1":
        Thread(target=update_every_day, daemon=True).start()
