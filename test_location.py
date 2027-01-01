"""
Tests for the country: money, shops, search sentences, links from another country and exchange rates.
They use small fake pages, so no internet is needed.

Run:  python test_location.py
"""

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import price_compare as pc
from comparison import blocked, countries, polite, rates, reviews, scrapers
from comparison import search_apis as apis

pc.DEBUG = False        # do not print the steps while testing
TEST_FOLDER = Path(tempfile.mkdtemp())
pc.CACHE_FILE = TEST_FOLDER / "search_cache.json"       # never touch the real files
scrapers.SHOPS_FILE = TEST_FOLDER / "known_shops.json"
blocked.FILE = TEST_FOLDER / "blocked_shops.json"
polite.FILE, polite.PAUSE, polite.load_robots = Path(tempfile.mkdtemp()) / "pages.db", 0, lambda url: polite.Protego.parse("")      # no internet, no waiting
scrapers.MEMORY_FILE = TEST_FOLDER / "price_places.db"
rates.RATES_FILE = TEST_FOLDER / "exchange_rates.json"

PHONE = "Apple iPhone 16 128GB Black"


def phone(country, **more):
    return {**pc.product_from_text(PHONE, country), **more}


def shop_page(price="999", currency="", name=PHONE):
    """A shop page with hidden JSON-LD data."""
    offer = {"price": price, **({"priceCurrency": currency} if currency else {})}
    data = {"@type": "Product", "name": name, "offers": offer}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def visible_page(price):
    """A page that shows its price only as text."""
    return f"<h1>{PHONE}</h1><div><p>{price}</p><button>Add to cart</button></div>"


def check(country, html, url="https://new-shop.com/p", readers=()):
    """Returns (status, currency, match, reason) of one page."""
    status, other = pc.check_page(phone(country), (html, ""), url, readers)
    return status, other["currency"], other["match"], other["reason"]


# ---------- Searches ----------
def test_india_searches_the_same_sentences():
    """These are the sentences from before there were countries. They must never change by accident."""
    name = "Apple iPhone 16 128GB Black"
    sentences = [f"{name} buy online India", f"{name} price in India", f"{name} add to cart India",
                 f"{name} online shopping India EMI free delivery", f"{name} India store in stock", f"{name} site:in"]
    for product in (phone("IN"), {"title": PHONE, "url": ""}):              # India is also the default
        assert pc.make_web_searches(product, 6) == [(engine, text) for engine in ("yandex", "yahoo") for text in sentences]
    assert pc.make_web_searches(phone("IN"), 2)[1] == ("yandex", f"{name} price in India")
    assert pc.make_shop_searches(phone("IN"), pc.pick_big_shops(phone("IN")), 0)[:2] == [
        ("yandex", f"{name} site:amazon.in"), ("yahoo", f"{name} site:flipkart.com")]


def test_searches_of_other_countries():
    for code, name in (("US", "USA"), ("GB", "UK"), ("AE", "UAE")):
        sentences = [text for engine, text in pc.make_web_searches(phone(code), 6)]
        assert len(sentences) == 12 and all(name in text or "site:" in text for text in sentences), sentences
        assert not any(word in text for text in sentences for word in ("India", "EMI", "{", "site:us")), sentences
    assert pc.pick_big_shops(phone("US"))[:2] == ("amazon.com", "walmart.com")
    assert "nordstrom.com" in pc.pick_big_shops({**phone("US"), "title": "Levis Men Slim Jeans"})


def test_country_goes_to_every_search():
    """Free engines, APIs and the saved searches must not mix up two countries."""
    regions, asked = [], []
    fake_engine = MagicMock()
    fake_engine.return_value.text = lambda query, region, **options: regions.append(region) or [{"href": region, "title": "x"}]
    def fake_api(query, names, log, use_all=False, country="IN"):
        asked.append((query, country))
        return []
    with patch.object(pc, "DDGS", fake_engine), patch.object(apis, "find_links", fake_api), patch.object(apis, "find_offers", fake_api):
        cache, search = {}, [("yahoo", "iphone 16")]
        assert pc.run_searches(search, cache, 1, "US")[0][0]["href"] == "us-en"
        assert pc.run_searches(search, cache, 1, "GB")[0][0]["href"] == "uk-en"         # not the saved answer of the USA
        assert pc.run_searches(search, cache, 1)[0][0]["href"] == "in-en"
        regions.clear()
        pc.find_shops(phone("AE"), pc.LEVELS["low"])
    assert set(regions) == {"xa-en"}
    assert sorted(asked) == [("Apple iPhone 16 128GB Black", "AE"), ("Apple iPhone 16 128GB Black buy online UAE", "AE")]


# ---------- Shops ----------
def test_shops_of_another_country():
    foreign = {"IN": ("amazon.com", "bestbuy.com", "noon.com", "shop.co.uk", "shop.ae"),
               "US": ("flipkart.com", "croma.com", "vijaysales.com", "www2.flipkart.com", "amazon.in", "amazon.co.uk", "argos.co.uk"),
               "GB": ("amazon.com", "flipkart.com", "shop.in"), "AE": ("amazon.com", "myntra.com", "shop.com.au")}
    own = {"IN": ("flipkart.com", "amazon.in", "new-shop.com", "shop.co.in"), "US": ("amazon.com", "bestbuy.com", "new-shop.com", "shop.us"),
           "GB": ("ao.com", "currys.co.uk", "asos.com"), "AE": ("noon.com", "uae.sharafdg.com", "amazon.ae")}
    for code in countries.COUNTRIES:
        assert all(pc.is_foreign(site, code) for site in foreign[code]), code
        assert not any(pc.is_foreign(site, code) for site in own[code]), code
    results = [{"href": f"https://www.{site}/p", "title": PHONE} for site in ("flipkart.com", "amazon.com", "new-shop.com")]
    shops = {}
    pc.add_results(shops, results, phone("US"), 3)
    assert list(shops) == ["amazon.com", "new-shop.com"]


def test_known_shops_of_every_country():
    scrapers.SHOPS_FILE.write_text('["old.in"]', encoding="utf-8")          # the file from before there were countries
    assert scrapers.load_shops() == ["old.in"] + scrapers.FIRST_SHOPS
    assert scrapers.load_shops("US") == list(countries.get("US").first_shops)
    scrapers.save_shops(["new.com"], "US")
    scrapers.save_shops(["new.in"])
    assert scrapers.load_shops("US")[0] == "new.com" and "new.in" not in scrapers.load_shops("US")
    assert scrapers.load_shops("IN")[:2] == ["new.in", "old.in"] and "new.com" not in scrapers.load_shops("IN")


def test_browser_and_headers():
    assert pc.make_headers()["Accept-Language"] == "en-IN,en;q=0.9"
    assert pc.make_headers("GB")["Accept-Language"] == "en-GB,en;q=0.9"
    browser = MagicMock()
    pc.open_tab(browser, "https://a.ae", "AE")
    assert browser.new_page.call_args.kwargs["locale"] == "en-AE"


# ---------- Prices ----------
def test_named_currency():
    for code, currency in (("IN", "INR"), ("US", "USD"), ("GB", "GBP"), ("AE", "AED")):
        assert check(code, shop_page(currency=currency)) == ("ok", currency, "Likely", "title matches")
        for other in {"INR", "USD", "GBP", "AED", "EUR", "CAD"} - {currency}:
            assert check(code, shop_page(currency=other))[0] == "different currency", (code, other)
    assert check("IN", shop_page(currency="Rs"))[:2] == ("ok", "INR")
    assert check("US", shop_page(currency="$"))[:2] == ("ok", "USD")


def test_page_without_currency():
    unsure = ("ok", "Check details", "currency not confirmed")
    for code, own_site in (("US", "https://shop.us/p"), ("GB", "https://shop.co.uk/p"), ("AE", "https://shop.ae/p")):
        status, currency, match, reason = check(code, shop_page())
        assert (status, match, reason) == unsure and currency == countries.get(code).currency
        assert check(code, shop_page(), own_site)[2] == "Likely"        # the website name tells the currency
    assert check("IN", shop_page()) == ("ok", "INR", "Likely", "title matches")         # as before


def test_price_as_text():
    amazon = f'<span id="productTitle">{PHONE}</span><div id="corePrice_feature_div"><span class="a-offscreen">%s</span></div>'
    assert check("US", amazon % "$999.00", "https://www.amazon.com/dp/1")[:3] == ("ok", "USD", "Likely")
    assert check("US", amazon % "INR 89,900.00", "https://www.amazon.com/dp/1")[0] == "different currency"      # opened from India
    assert check("GB", amazon % "£799.00", "https://www.amazon.co.uk/dp/1")[1] == "GBP"
    assert check("AE", amazon % "AED 3,199.00", "https://www.amazon.ae/dp/1")[1] == "AED"
    assert check("IN", amazon % "₹69,900.00", "https://www.amazon.in/dp/1")[1] == "INR"
    assert pc.read_product(amazon % "$999", "https://shop.ca/p")["currency"] == "CAD"


def test_hidden_price():
    both = ["Parsel", "PyQuery"]
    for code, price in (("US", "$1,299.00"), ("GB", "£1,299"), ("AE", "AED 1,299"), ("IN", "Rs. 1,299")):
        assert check(code, visible_page(price), readers=both)[:3] == ("ok", countries.get(code).currency, "Check details")
        others = [other for other in countries.COUNTRIES if other != code]
        assert all(check(other, visible_page(price), readers=both)[0] == "no price" for other in others), price
    canadian = '<meta property="og:price:currency" content="CAD">' + visible_page("$1,299")
    assert check("US", canadian, readers=both)[0] == "different currency"


def test_api_prices():
    def offer(seller, price, currency):
        return {"title": PHONE, "url": "", "seller": seller, "price": price, "currency": currency, "mrp": None, "stock": "Unknown"}
    offers = [offer("Best Buy", 799.0, "USD"), offer("Croma", 69900.0, "INR"), offer("Unknown", 700.0, "")]
    known = [*countries.get("US").big_shops]
    assert [pc.shop_name(row) for row in pc.add_api_offers(phone("US"), [], offers, known)] == ["bestbuy.com"]


def test_unsure_currency_does_not_change_the_normal_price():
    def row(price, reason="title matches"):
        return {"price": price, "match": "Likely", "reason": reason}
    rows = [row(999), row(989), row(979)] + [row(89000, "currency not confirmed") for _ in range(4)]
    pc.mark_strange_prices(rows)
    assert [item["match"] for item in rows[:3]] == ["Likely"] * 3


# ---------- A link from another country ----------
def run_compare(html, link, country, found=()):
    """compare() with your page and our own shops. Returns (result, the product that was searched)."""
    searched = []
    steps = {"sync_playwright": MagicMock(), "download_fast": lambda url, country: (html, ""),
             "download_many_with_browser": lambda browser, links, country: {links[0]: ("", "refused (403)")},
             "find_shops": lambda product, *more: searched.append(product) or ({}, []),
             "read_all_pages": lambda *question: ([dict(row) for row in found], [], {})}
    with patch.multiple(pc, **steps), patch.object(pc, "follow_short_link", lambda url, country: url):
        result = pc.compare(link, "low", "1", country)
    return result, searched[0]


def shop_row(site, price, currency):
    return {"url": f"https://{site}/p", "title": PHONE, "price": price, "mrp": None, "currency": currency, "stock": "In stock",
            "match": "Likely", "reason": "title matches", "rating": None, "rating_count": 0, "reviews": []}


def test_foreign_link():
    rupees = [shop_row("croma.com", 69900.0, "INR"), shop_row("a.in", 71900.0, "INR")]
    links = [(shop_page(currency="USD"), "https://www.amazon.com/dp/1", "USD", "amazon.com ($999)"),
             (shop_page(), "https://www.amazon.com/dp/1", "USD", "amazon.com ($999)"),          # the page names no currency
             (shop_page(currency="EUR"), "https://new-shop.com/p", "EUR", "new-shop.com (€999)"),     # only the currency tells it
             (shop_page(), "https://shop.co.uk/p", "GBP", "shop.co.uk (£999)")]
    for html, link, currency, text in links:
        result, searched = run_compare(html, link, "IN", rupees)
        yours = result["your_link"]
        assert (yours["url"], yours["price"], yours["currency"]) == (link, 999, currency)
        assert [row["url"] for row in result["products"]] == ["https://croma.com/p", "https://a.in/p"]
        assert {row["match"] for row in result["products"]} == {"Likely"}           # 999 did not make them strange
        assert searched["title"] == PHONE and searched["currency"] == "INR" and searched["price"] is None and searched["country"] == "IN"
        assert f"Your link is from another country: {text}" in " ".join(pc.make_notes(result["product"]))
        assert pc.check_page(searched, (shop_page(currency="INR"), ""), "https://croma.com/p")[0] == "ok"
        assert pc.check_page(searched, (shop_page(currency=currency), ""), "https://croma.com/p")[0] == "different currency"
    json.dumps(searched)                                                        # the crawlers get it in a file


def test_link_from_your_country():
    result, searched = run_compare(shop_page(currency="USD"), "https://www.bestbuy.com/p", "US", [shop_row("a.com", 9000.0, "USD")])
    assert result["your_link"] is None and [row["match"] for row in result["products"]] == ["Your link", "Check details"]
    result, searched = run_compare(shop_page(), "https://www.croma.com/p", "IN")
    assert result["your_link"] is None and result["products"][0]["currency"] == "INR" and result["products"][0]["match"] == "Your link"
    result, searched = run_compare(shop_page(), "https://new-shop.com/p", "US", [shop_row("a.com", 9000.0, "USD")])
    assert [row["match"] for row in result["products"]] == ["Likely", "Check details"]      # your own currency is not confirmed
    with patch.multiple(pc, sync_playwright=MagicMock(), find_shops=lambda *question: ({}, []), read_all_pages=lambda *question: ([], [], {})):
        assert pc.compare(PHONE, "low", "1", "GB")["your_link"] is None


# ---------- Notes, reviews and the terminal ----------
def test_notes():
    assert "before sales tax" in " ".join(pc.make_notes(phone("US")))
    assert len(pc.make_notes(phone("IN"))) == 2 and "tax" not in " ".join(pc.make_notes(phone("IN")))
    for code, heading in (("IN", "MRP"), ("GB", "RRP"), ("US", "List price")):
        with pc.console.capture() as printed:
            pc.show_table([], code)
        assert heading in printed.get()


def test_reviews_of_a_country():
    assert reviews.month("Reviewed in the United States on October 6, 2025") == "Oct 2025"
    assert reviews.month("Reviewed in the United Kingdom on 6 October 2025") == "Oct 2025"
    results = [{"href": f"https://{site}/a", "title": "Apple iPhone 16 review"} for site in ("bestbuy.com", "croma.com", "blog.com", "blog.in")]
    def articles(code):
        return [pc.site_name(link) for link in reviews.pick_links(phone(code), results, reviews.is_article_link)]
    assert articles("US") == ["blog.com"] and articles("IN") == ["blog.com", "blog.in"]


def test_country_question():
    for answer, code in (("", "IN"), ("us", "US"), ("USA", "US"), ("UK", "GB"), ("gb", "GB"), ("Dubai", "AE"), ("France", None)):
        assert pc.check_country(answer) == code, answer
    asked = []
    for given, code in ((["a b", "low", "1"], "IN"), (["a b", "low", "1", "uk"], "GB")):
        with patch.object(pc, "compare", lambda *question: asked.append(question)), patch.object(sys, "argv", ["price_compare.py", *given]):
            try:
                pc.main()
            except SystemExit:              # our compare() finds nothing
                pass
        assert asked[-1] == ("a b", "low", "1", code)


# ---------- Exchange rates ----------
class Reply:
    def __init__(self, answer): self.answer = answer
    def raise_for_status(self): pass
    def json(self): return self.answer


VALUES = {"INR": 93.46, "GBP": 0.78, "AED": 3.6725, "EUR": 0.94, "CAD": 1.44, "AUD": 1.54, "SGD": 1.3}
FRANKFURTER = [{"date": "2026-12-30", "base": "USD", "quote": name, "rate": rate} for name, rate in VALUES.items()]
BACKUP = {"time_last_update_unix": 1798588952, "rates": {"USD": 1, **VALUES}}


def ask_rates(frankfurter, backup):
    """get_rates() with our own answers. None = no connection. Returns (rates, how many requests)."""
    asked = []
    def fake_get(url, **options):
        asked.append(url)
        answer = frankfurter if "frankfurter" in url else backup
        if answer is None:
            raise rates.requests.ConnectionError
        return Reply(answer)
    with patch.object(rates.requests, "get", fake_get):
        return rates.get_rates(), len(asked)


def test_rates():
    rates.RATES_FILE.unlink(missing_ok=True)
    found, requests_made = ask_rates(FRANKFURTER, None)
    assert (found["date"], found["source"], found["rates"]["USD"], found["rates"]["INR"], requests_made) == ("2026-12-30", "Frankfurter", 1, 93.46, 1)
    assert ask_rates(None, None) == (found, 0)                      # only one request each day

    def make_older(days):
        saved = json.loads(rates.RATES_FILE.read_text(encoding="utf-8"))
        saved = {**saved, "asked": 0, "saved": time.time() - days * 24 * 3600}
        rates.RATES_FILE.write_text(json.dumps(saved), encoding="utf-8")
    make_older(3)
    assert ask_rates(None, None) == (found, 2)                      # both are offline, the saved file is still good
    make_older(8)
    assert ask_rates(None, None) == (None, 2)
    make_older(8)
    found, requests_made = ask_rates({"new": "format"}, BACKUP)
    assert (found["source_url"], found["date"], requests_made) == ("https://www.exchangerate-api.com", "2026-12-30", 2)
    rates.RATES_FILE.write_text("broken", encoding="utf-8")
    assert ask_rates([], {"rates": {"USD": 1}}) == (None, 2)


def test_convert():
    table = {"USD": 1, "INR": 90, "GBP": 0.75}
    assert rates.convert(100, "USD", "INR", table) == 9000 and rates.convert(9000, "INR", "GBP", table) == 75
    assert rates.convert(100, "USD", "EUR", table) is None and rates.convert(None, "USD", "INR", table) is None
    assert rates.convert(100, "USD", "INR", None) is None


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
