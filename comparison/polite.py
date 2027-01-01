"""
Good manners for reading web pages, so shops have less reason to block us. Everything in price_compare.py that opens a page uses this.

    1. One page at a time from each shop, with a short pause:    with turn(url): ...
    2. A shop says "too many requests": wait, then ask again:    wait(url, reply)
    3. A page that we read in the last 3 hours is not read again:    saved_page(), save_page()
    4. Pages that robots.txt closes to programs are not opened:    find_problem(url)
"""

import os
import sqlite3
import time
import zlib
from contextlib import closing, contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Lock, RLock
from urllib.parse import urlparse

import requests
from protego import Protego

FILE = Path(os.environ.get("DATA_FOLDER") or Path(__file__).parent.parent) / "page_cache.db"
PAUSE = 1                   # seconds between two pages of the same shop
LONGEST_PAUSE = 5           # some shops ask for more in robots.txt ("Crawl-delay")
LONGEST_WAIT = 10           # a shop that wants us to wait longer gets no more visits until that time is over
PAGE_HOURS = 3              # 0 = never reuse a page. Then every price is from this minute, but the shops get more visits
ROBOTS_HOURS = 24

ASKED_TO_WAIT = "the shop asked us to wait"
CLOSED = "closed to programs (robots.txt)"

locks, shops, file_lock = {}, {}, Lock()
reused = []                 # when the saved pages of this search were read, for the note below the prices


def shop_of(url):
    try:
        return urlparse(url).netloc.lower()
    except ValueError:      # a broken link
        return ""


def info_of(url):
    """What we know about this shop: {"last": our last visit, "rest_until": ..., "robots": its rules, "robots_time": ...}"""
    return shops.setdefault(shop_of(url), {"last": 0, "rest_until": 0, "robots": None, "robots_time": 0})


# =====================================================================
# 1. ONE PAGE AT A TIME
# =====================================================================
@contextmanager
def turn(url):
    """Wait until nobody else reads a page of this shop, and until the pause is over."""
    with locks.setdefault(shop_of(url), RLock()):
        info = info_of(url)
        delay = info["robots"].crawl_delay("*") if info["robots"] else None
        pause = max(PAUSE, min(delay or 0, LONGEST_PAUSE))
        time.sleep(max(0, info["last"] + pause - time.time()))
        try:
            yield
        finally:
            info["last"] = time.time()


# =====================================================================
# 2. WAIT WHEN THE SHOP ASKS FOR IT
# =====================================================================
def seconds_to_wait(reply):
    """'Retry-After: 5' or 'Retry-After: Fri, 01 Jan 2027 10:00:00 GMT'. Without this header: 5 seconds."""
    text = reply.headers.get("Retry-After", "")
    try:
        return int(text) if text.isdecimal() else max(0, parsedate_to_datetime(text).timestamp() - time.time())
    except (ValueError, TypeError):
        return 5


def asks_to_wait(reply):
    return reply.status_code == 429 or reply.status_code == 503 and "Retry-After" in reply.headers


def wait(url, reply, again=True):
    """Returns True after a short wait: now you can ask once more. False = leave this shop alone for now."""
    seconds = seconds_to_wait(reply)
    if again and seconds <= LONGEST_WAIT:
        time.sleep(seconds)
        return True
    info_of(url)["rest_until"] = time.time() + max(seconds, 60)
    return False


# =====================================================================
# 3. REMEMBER PAGES
# =====================================================================
def open_file():
    file = sqlite3.connect(FILE, timeout=10)
    try:
        file.execute("CREATE TABLE IF NOT EXISTS pages (name TEXT PRIMARY KEY, time REAL, html BLOB)")
    except sqlite3.Error:       # a broken file
        file.close()
        raise
    return file


def saved_page(url, kind):
    """The page if we read it a short time ago, or ''. kind = "IN", or "IN browser": a browser can see more."""
    try:
        with file_lock, closing(open_file()) as file:
            row = file.execute("SELECT time, html FROM pages WHERE name = ? AND time > ?", (f"{kind} {url}", time.time() - PAGE_HOURS * 3600)).fetchone()
        html = zlib.decompress(row[1]).decode() if row else ""
    except (sqlite3.Error, zlib.error, UnicodeError):      # a broken file must not stop a search
        return ""
    if html:
        reused.append(row[0])
    return html


def save_page(url, kind, html):
    if not PAGE_HOURS:
        return
    try:
        with file_lock, closing(open_file()) as file, file:
            file.execute("DELETE FROM pages WHERE time < ?", (time.time() - PAGE_HOURS * 3600,))
            file.execute("INSERT OR REPLACE INTO pages VALUES (?, ?, ?)", (f"{kind} {url}", time.time(), zlib.compress(html.encode("utf-8", "replace"))))
    except sqlite3.Error:
        pass


# =====================================================================
# 4. FOLLOW ROBOTS.TXT
# =====================================================================
def load_robots(url):
    """Returns the rules. No such file = everything is allowed. A shop that does not answer = nothing is allowed now (the standard, RFC 9309)."""
    import price_compare as pc
    address = "{0.scheme}://{0.netloc}/robots.txt".format(urlparse(url))
    try:
        reply = requests.get(address, headers=pc.make_headers(), timeout=(5, 8), hooks=pc.ONLY_PUBLIC)
    except (requests.RequestException, ValueError):
        return None
    if reply.status_code >= 500:
        return None
    return Protego.parse(reply.text if reply.ok else "")


def find_problem(url):
    """Why we may not open this page now, or ''."""
    if not shop_of(url):
        return ""                       # a broken link: the download says it
    with locks.setdefault(shop_of(url), RLock()):       # so the other workers do not read the same robots.txt
        info = info_of(url)
        if info["rest_until"] > time.time():
            return ASKED_TO_WAIT
        hours = ROBOTS_HOURS if info["robots"] else 0.1          # no answer: try again soon
        if info["robots_time"] < time.time() - hours * 3600:
            info.update(robots=load_robots(url), robots_time=time.time())
        if not info["robots"]:
            return "connection failed"
        return "" if info["robots"].can_fetch(url, "*") else CLOSED


def is_closed(url):
    """Did robots.txt close this page? Only looks at what we already know."""
    robots = info_of(url)["robots"]
    return bool(robots) and not robots.can_fetch(url, "*")


def must_leave(url):
    """The same as find_problem(), but it never asks the shop."""
    return is_closed(url) or info_of(url)["rest_until"] > time.time()
