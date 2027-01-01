"""
Tests for price_compare.py and the website. They use small fake pages, so no internet is needed.

Run:  python test_price_compare.py
"""

import json
import logging
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import django
from django.test import Client

import developer as dev
import price_compare as pc
from comparison import blocked, history, polite, reviews, scrapers, services
from comparison import search_apis as apis

history.FILE = Path(tempfile.mkdtemp()) / "test.db"          # made-up prices must never go into your real price history
blocked.FILE = Path(tempfile.mkdtemp()) / "blocked.json"
polite.FILE, polite.PAUSE, polite.load_robots = Path(tempfile.mkdtemp()) / "pages.db", 0, lambda url: polite.Protego.parse("")      # no internet, no waiting

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
django.setup()

pc.DEBUG = False        # do not print the steps while testing
logging.disable()       # and no warnings of Django
TEST_FOLDER = Path(tempfile.mkdtemp())
apis.KEYS_FILE = TEST_FOLDER / ".env.local"         # never touch your real keys
apis.HITS_FILE = TEST_FOLDER / "api_hits.json"
apis.KEYS = {}


def item(title, barcode="", model=""):
    return {"title": title, "barcode": barcode, "model": model}


def page(data, url="https://shop.in/item", wanted=None):
    """Make a fake shop page with hidden JSON-LD data, then read it."""
    html = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    return pc.read_product(html, url, wanted)


def match(a, b):
    return pc.compare_products(item(a), item(b))[0]


# ---------- Same product or not ----------
def test_same_product():
    assert match("Apple iPhone 16 (Black, 128 GB)", "iPhone 16 128GB: 5G Mobile Phone; Black") == "Likely"
    assert match("Sony WH-1000XM5 Headphones", "SONY WH1000XM5 Bluetooth Headphone") == "Likely"
    assert match("Prestige Iris 750 Watt Mixer", "Prestige IRIS 750 W Juicer Mixer") == "Likely"
    assert match("Sony WH-1000XM5 grey", "Sony WH-1000XM5 gray") == "Likely"


def test_different_product():
    iphone = "Apple iPhone 16 (Black, 128 GB)"
    for other in ("Apple iPhone 16 Pro 128GB Black", "Apple iPhone 15 128GB Black",
                  "Apple iPhone 16e 128GB Black", "Apple iPhone 16 256GB Black",
                  "Apple iPhone 16 128GB Teal", "Spigen Case for iPhone 16 Black",
                  "Refurbished Apple iPhone 16 128GB Black",
                  "(Pre-Owned, Excellent) Apple iPhone 16 128GB Black"):
        assert match(iphone, other) == "", other
    assert match("Puma | Smashic Sneakers", "Puma - Gold / 44") == ""
    assert match("Puma Women Smashic Sneakers", "Puma Women Palermo Sneakers") == ""
    assert match("Puma Smashic Sneakers For Men", "Puma Smashic Sneakers For Women") == ""


def test_ram_storage_and_network():
    phone = "iQOO Z11x 5G (Prismatic Green, 6GB RAM, 128GB)"
    assert pc.get_memory(phone) == ({"6gb"}, {"128gb"})
    assert pc.get_memory("iQOO Z11x 128GB 6GB") == ({"6gb"}, {"128gb"})
    assert match(phone, "iQOO Z11x 5G (Prismatic Green, 6GB, 128GB)") == "Likely"
    assert match(phone, "iQOO Z11x 5G 8GB 128GB Green") == ""
    assert match(phone, "iQOO Z11x 4G 6GB 128GB Green") == ""


def test_shade_and_hidden_ram():
    phone = "IQOO Z11X 5G (Prismatic Green, 128 GB)"
    assert match(phone, "iQOO Z11x 5G (Matrix Green, 128GB)") == ""
    assert match(phone, "iQOO Z11x 5G (Prismatic Green, 128GB)") == "Likely"
    assert match(phone, "iQOO Z11x 5G 128GB Green") == "Check details"
    # Our link does not say how much RAM, so 8GB cannot be confirmed
    assert match(phone, "iQOO Z11x 5G (Prismatic Green, 8GB RAM, 128GB)") == "Check details"


def test_missing_details():
    assert match("Apple iPhone 16 (Black, 128 GB)", "Apple iPhone 16") == "Check details"


def test_brand():
    bell = '<span id="productTitle">Wireless Doorbell - Long Range</span><a id="bylineInfo">%s</a>'
    for byline in ("Visit the OXSAM Store", "Brand: OXSAM"):
        title = pc.read_product(bell % byline, "https://www.amazon.in/dp/1")["title"]
        assert title == "OXSAM Wireless Doorbell - Long Range"
    assert match(title, "Qubo Video Doorbell") == ""
    title = "OXSAM Wireless Doorbell - Long Range Over 100 Ft, 32 Rings Bell, Battery Powered"      # the real one
    assert match(title, "OXSAM Wireless Door Bell 32 Rings") == "Likely"        # 'door bell' = 'doorbell'
    assert match("OXSAM Door Bell", "OXSAM Wireless Doorbell") == "Likely"
    assert match(title, "Qubo Wireless Door Bell 32 Rings") == ""
    other_model = "OXSAM Wireless Doorbell Battery-Free Self-Powered Door Bell Button + Receiver, Waterproof"
    assert match(title, other_model) == "Check details"         # same brand, another bell
    no_brand = title.replace("OXSAM ", "")
    assert match(no_brand, "Qubo Video Doorbell with 32 Rings") == "Check details"
    assert match("Wireless Doorbell", "Qubo Video Doorbell") == "Check details"         # brand not known
    assert page({"@type": "Product", "name": "Smashic Sneakers", "brand": {"name": "Puma"}})["title"] == "Puma Smashic Sneakers"
    assert page({"@type": "Product", "name": "Puma Smashic", "brand": "PUMA"})["title"] == "Puma Smashic"


def test_short_brand_and_plural():
    jean = pc.product_from_text("h and m jean")
    assert jean["title"] == "h&m jean"
    assert pc.compare_products(jean, item("H&M Women Slim Fit Jeans"))[0] == "Likely"
    assert pc.compare_products(jean, item("H&M Cotton Shirt"))[0] == ""
    assert pc.compare_products(jean, item("Levis Men Slim Jeans"))[0] == ""
    assert pc.compare_products(jean, item("HM Collection Men Black Jeans"))[0] == ""       # another brand
    assert pc.product_from_text("HM jeans")["title"] == "h&m jeans"
    assert [pc.singular(word) for word in ("dresses", "dress", "watches", "jeans", "gps")] == [
        "dress", "dress", "watch", "jean", "gps"]


def test_fashion_has_its_own_shops():
    for title in ("h&m jean", "Puma Women Smashic Sneakers", "Red Dresses"):
        assert pc.pick_big_shops(item(title)) == pc.FASHION_SHOPS, title
    for title in ("iphone 18 pro", "OXSAM Wireless Doorbell"):
        assert pc.pick_big_shops(item(title)) == pc.BIG_SHOPS, title


def test_exact_needs_a_code():
    assert pc.compare_products(item("A", barcode="123"), item("B", barcode="123"))[0] == "Exact"
    sony = item("Sony WH-1000XM5 Black", model="WH-1000XM5")
    assert pc.compare_products(sony, item("Sony WH-1000XM5 (Black)"))[0] == "Exact"
    assert pc.compare_products(sony, item("Sony WH-1000XM5"))[0] == "Check details"


# ---------- Reading prices ----------
def test_numbers():
    assert pc.to_number("Rs. 1,29,900.00") == 129900
    assert pc.to_number("") is None


def test_product_deep_inside():
    data = {"@graph": [{"@type": "WebPage"},
                       {"@type": ["Product", "Thing"], "name": "A", "offers": {"price": 5}}]}
    assert page(data)["price"] == 5


def test_sold_out_offer_is_not_picked_first():
    data = {"@type": "Product", "name": "A", "offers": [
        {"price": 5, "availability": "https://schema.org/OutOfStock"},
        {"price": 9, "availability": "https://schema.org/InStock"}]}
    assert page(data)["price"] == 9
    assert page(data)["stock"] == "In stock"


def test_mrp_is_not_the_price():
    data = {"@type": "Product", "name": "A", "offers": {"priceSpecification": [
        {"price": 100, "priceType": "https://schema.org/ListPrice"}, {"price": 80}]}}
    assert page(data)["price"] == 80
    assert page(data)["mrp"] == 100


def test_right_variant_is_picked():
    data = {"@type": "ProductGroup", "name": "Apple iPhone 16", "hasVariant": [
        {"@type": "Product", "name": "Apple iPhone 16 256GB Black", "offers": {"price": 90}},
        {"@type": "Product", "name": "Apple iPhone 16 128GB Black", "offers": {"price": 70}}]}
    assert page(data, wanted=item("Apple iPhone 16 128GB Black"))["price"] == 70


def test_in_stock_page_is_better():
    sold_out = {"stock": "Out of stock", "match": "Likely", "price": 100}
    in_stock = {"stock": "In stock", "match": "Likely", "price": 150}
    assert pc.better_first(in_stock) < pc.better_first(sold_out)


def test_search_results():
    phone = {**item("Apple iPhone 16 128GB Black"), "url": "https://www.flipkart.com/p/1"}
    def useful(url, title="Apple iPhone 16 128GB Black"):
        return pc.is_useful_result({"href": url, "title": title}, phone)
    assert useful("https://any-new-shop.com/iphone")
    assert not useful("https://in.pinterest.com/pin/1")
    assert not useful("https://shop.ru/iphone")
    assert not useful("https://any-new-shop.com/x", "Apple iPhone 16 128GB Black review")


# ---------- Blocked pages ----------
def test_broken_links():
    """A typing mistake in your link, or a strange link on a shop page, must not stop the program."""
    for link in ("https://[", "https://a]b/x", "https://www..amazon.in/dp/B1"):
        assert pc.download_fast(link) == ("", "connection failed"), link
        assert pc.read_product("", link)["title"] == "", link
    page = '<a href="http://[[link]]/p">Apple iPhone 16 128GB</a><a href="/p/1">Apple iPhone 16 128GB</a>'
    assert scrapers.find_product_links(page, "https://a.in/list", {**item("Apple iPhone 16 128GB"), "url": ""}) == ["https://a.in/p/1"]


def test_half_emoji():
    product = page({"@type": "Product", "name": "Phone \ud83d", "brand": "Sony\ud83d", "review": [{"reviewBody": "Good \ud83d"}]})
    assert product["title"] == "Sony Phone"
    row = shop_row("https://a.in/p", "Phone from an API \ud83d", 500.0, rating=4.0, rating_count=9, reviews=product["reviews"])
    page_text, searched = send_form(make_result([row], rated={"a.in": row}))
    assert "Phone from an API <" in page_text and "Good" in page_text


def test_article():
    assert pc.is_article('<script>{"@type": "NewsArticle"}</script>')
    assert not pc.is_article('<script>{"@type": "Product"}</script>')


def test_captcha_page():
    assert pc.find_block("<title>Robot Check</title>") == "anti-bot page"
    assert pc.find_block("<title>Apple iPhone 16</title>") == ""


# ---------- Optional APIs (fake answers, copied from the format in each API's docs) ----------
def fake_answer(answer, function):
    """Run an API function, but give it our own answer instead of calling the internet."""
    real_call = apis.call
    apis.call = lambda method, url, **options: answer
    try:
        return function("iphone")
    finally:
        apis.call = real_call


def test_money():
    assert apis.read_money("₹69,900.00") == (69900, "INR")
    assert apis.read_money(None) == (None, "")


def test_price_apis():
    google = {"title": "A", "price": "₹500"}
    inr = {"amount": 500, "currency": "INR"}
    amazon = {"title": "A", "asin": "B1", "price": "₹500", "price_string": "₹500"}
    answers = [
        (apis.serper_shopping, {"shopping": [{**google, "source": "Croma", "link": "u"}]}),
        (apis.serpapi_shopping, {"shopping_results": [{**google, "source": "Croma", "product_link": "u"}]}),
        (apis.searchapi_shopping, {"shopping_results": [{**google, "seller": "Croma", "product_link": "u"}]}),
        (apis.scrapingdog_shopping, {"shopping_results": [{**google, "source": "Croma", "product_link": "u"}]}),
        (apis.openwebninja_shopping, {"data": {"products": [{"product_title": "A", "store_name": "Croma",
                                                           "product_page_url": "u", "price": "₹500"}]}}),
        (apis.search1api_shopping, {"data": {"items": [{"title": "A", "url": "u", "price": inr,
                                                        "seller": {"name": "Croma"}}]}}),
        (apis.search1api_flipkart, {"data": {"items": [{"title": "A", "url": "u", "price": inr}]}}),
        (apis.scrapingdog_amazon, {"results": [amazon]}),
        (apis.serpapi_amazon, {"organic_results": [amazon]}),
        (apis.searchapi_amazon, {"organic_results": [amazon]}),
        (apis.amazon_creators, {"access_token": "x", "searchResult": {"items": [{
            "detailPageURL": "u", "itemInfo": {"title": {"displayValue": "A"}},
            "offersV2": {"listings": [{"price": {"money": inr}, "availability": {"type": "IN_STOCK"}}]}}]}}),
        (apis.flipkart_affiliate, {"productInfoList": [{"productBaseInfoV1": {
            "title": "A", "productUrl": "u", "flipkartSellingPrice": inr, "inStock": True}}]}),
    ]
    for function, answer in answers:
        offer = fake_answer(answer, function)[0]
        assert (offer["title"], offer["price"], offer["currency"]) == ("A", 500, "INR"), function.__name__
        assert offer["url"], function.__name__


def test_link_apis():
    answers = [
        (apis.brave_web, {"web": {"results": [{"title": "A", "url": "u"}]}}),
        (apis.serper_web, {"organic": [{"title": "A", "link": "u"}]}),
        (apis.zenserp_web, {"organic": [{"title": "A", "url": "u"}]}),
        (apis.dataforseo_web, {"tasks": [{"status_code": 20000, "result": [{"items": [
            {"title": "A", "url": "u"}]}]}]}),
    ]
    for function, answer in answers:
        assert fake_answer(answer, function) == [{"title": "A", "href": "u"}], function.__name__


def test_price_of_a_web_result():
    """Google shows a price under some links. A range like 500 - 900 is not one price. The shop comes from the line above the title."""
    price = {"current": 5499, "currency": "INR", "is_price_range": False}
    items = [{"type": "organic", "title": "A", "url": "https://google.com/goto?url=x", "price": price, "breadcrumb": "https://www.croma.com › audio"}, {"type": "organic", "title": "B", "url": "https://b.in/b"},
             {"type": "organic", "title": "C", "url": "https://c.in/c", "price": {**price, "is_price_range": True}}, {"type": "video", "url": "https://y.com/v"}]
    links = fake_answer({"tasks": [{"status_code": 20000, "result": [{"items": items}]}]}, apis.dataforseo_web)
    assert [link["href"] for link in links] == ["https://google.com/goto?url=x", "https://b.in/b", "https://c.in/c"]
    offers = apis.offers_of_links(links)
    assert [(pc.find_offer_shop(offer, []), offer["price"], offer["currency"]) for offer in offers] == [("croma.com", 5499, "INR")]


def test_openwebninja_old_price():
    answer = {"data": {"products": [{"product_title": "A", "price": "₹1,60,900", "original_price": "2% off₹1,64,900"}]}}
    offer = fake_answer(answer, apis.openwebninja_shopping)[0]
    assert (offer["price"], offer["mrp"]) == (160900, 164900)


def test_google_pages_are_not_shops():
    links = [{"title": "A", "href": "https://www.google.com/search?q=a"}, {"title": "B", "href": "https://store.google.com/b"}]
    real_group, apis.WEB_GROUP = apis.WEB_GROUP, [("One", lambda query: links, [])]
    try:
        assert apis.find_links("a", {"Web search": ["One"]}, lambda text: None) == links[1:]
    finally:
        apis.WEB_GROUP = real_group


def test_next_api_is_used_when_one_fails():
    def broken(query):
        raise apis.ApiError("no credits left")
    group = [("One", broken, []), ("Two", lambda query: ["result"], []), ("Three", broken, [])]
    assert apis.run_group(group, "iphone", lambda text: None) == [("Two", ["result"])]
    everything = apis.run_group(group, "iphone", lambda text: None, use_all=True)       # level ultra
    assert everything == [("One", []), ("Two", ["result"]), ("Three", [])]


def test_api_price_fills_blocked_shop():
    phone = {**item("Apple iPhone 16 128GB Black"), "url": "https://www.flipkart.com/p/1",
             "price": 100, "currency": "INR"}
    found = [{"url": "https://www.amazon.in/dp/1", "price": 110}]
    def offer(seller, title="Apple iPhone 16 128GB Black"):
        return {**apis.make_offer(title, "https://www.google.com/x", seller, "₹120"), "source": "Serper"}
    offers = [offer("Croma"), offer("Amazon.in"), offer("Vijay Sales", "Apple iPhone 16 Pro 128GB")]
    result = pc.add_api_offers(phone, found, offers, pc.BIG_SHOPS)
    # Croma is added. Amazon already has a price. Vijay Sales is a different phone.
    assert [pc.shop_name(row) for row in result] == ["amazon.in", "croma.com"]


# ---------- Reviews and ratings ----------
def test_scores():
    assert reviews.to_five("4.5 out of 5 stars") == 4.5
    assert reviews.to_five(9.5, 10) == 4.75
    assert reviews.to_five("0") is None
    assert apis.read_count("4.6K") == 4600
    assert apis.read_count("(3,294)") == 3294


def test_rating_without_price():
    """An Amazon page without a price must still give its rating and reviews."""
    html = """<span id="productTitle">Prestige Iris 750 Watt Mixer Grinder</span>
        <span id="acrPopover"><span class="a-icon-alt">3.8 out of 5 stars</span></span>
        <span id="acrCustomerReviewText">(75,839)</span>
        <div data-hook="review"><i data-hook="review-star-rating">4.0 out of 5 stars</i>
        <b data-hook="reviewTitle">Worth it</b> <i data-hook="avp-badge">Verified Purchase</i>
        <span data-hook="review-date">Reviewed in India on 6 October 2025</span>
        <span data-hook="reviewText">Good mixer Read more Read less</span></div>"""
    product = pc.read_product(html, "https://www.amazon.in/dp/1")
    assert product["price"] is None
    assert (product["rating"], product["rating_count"]) == (3.8, 75839)
    assert product["reviews"] == [{"stars": 4, "title": "Worth it", "text": "Good mixer", "date": "Oct 2025", "verified": True}]
    rated = {}
    reviews.add_rating(rated, item("Prestige Iris 750 Watt Mixer Grinder"), product)
    assert list(rated) == ["amazon.in"]


def test_standard_rating():
    data = {"@type": "Product", "name": "A", "aggregateRating": {"ratingValue": 4.6, "ratingCount": 200},
            "review": [{"name": "Super", "reviewBody": "Nice", "reviewRating": {"ratingValue": 5}, "datePublished": "2025-10-06"}]}
    product = page(data)
    assert (product["rating"], product["rating_count"]) == (4.6, 200)
    assert product["reviews"] == [{"stars": 5, "title": "Super", "text": "Nice", "date": "Oct 2025", "verified": False}]
    data["aggregateRating"] = {"ratingValue": "0", "ratingCount": "0"}
    assert page(data)["rating"] is None


def test_shop_rules():
    myntra = '{"ratings":{"averageRating":4.459,"totalCount":24308}}'
    assert pc.read_product(myntra, "https://www.myntra.com/1")["rating"] == 4.46
    vijay = "<b>4.1</b> ( <i>2678 Ratings</i> & 2669 Reviews )"
    assert pc.read_product(vijay, "https://www.vijaysales.com/1")["rating_count"] == 2678


def test_positive_percent():
    """Flipkart tells how many buyers gave 1, 2, 3, 4 and 5 stars."""
    counts = ",".join(f'{{"ratingValue":{stars},"ratingCount":{count}}}' for stars, count in enumerate((5, 5, 10, 20, 60), 1))
    assert reviews.positive_percent(f'"individualRatingsCount":[{counts}],"rating":4.2') == 80
    for strange in ("", '"individualRatingsCount":[]', '"individualRatingsCount":[{"ratingValue":5,"ratingCount":0}]'):
        assert reviews.positive_percent(strange) is None, strange


def test_month():
    for text, answer in (("2025-10-06T10:00", "Oct 2025"), ("Reviewed in India on 17 November 2026", "Nov 2026"),
                         ("2025-13-06", ""), ("yesterday", ""), (None, "")):
        assert reviews.month(text) == answer, text


def test_same_model_ignores_colour():
    phone = item("Apple iPhone 16 (Black, 128 GB)")
    assert reviews.is_same_model(phone, "Apple iPhone 16 256GB Teal")
    assert not reviews.is_same_model(phone, "Apple iPhone 16 Pro Review")
    assert not reviews.is_same_model(phone, "Samsung Galaxy S24 vs iPhone 16 review")


def test_overall_rating():
    def shop(url, rating, count):
        return {"url": url, "rating": rating, "rating_count": count, "reviews": []}
    rated = {"a": shop("https://a.in", 5, 100), "b": shop("https://b.in", 4, 300),
             "copy": shop("https://c.in", 4, 300)}      # copied from b, so not counted
    assert reviews.overall_rating(rated) == (4.25, 400, 2)

    text = {"stars": 5, "text": "These shoes are very comfortable and look good too"}
    rated["a"]["reviews"], rated["b"]["reviews"] = [text], [text]     # a copied the review of b
    assert reviews.overall_rating(rated) == (4, 300, 1)


def test_search_name():
    assert reviews.model_name(item("Sony WH-1000XM5 Best Noise Cancelling")) == "Sony WH-1000XM5"
    assert reviews.model_name(item("Apple iPhone 16 Pro Max (Black)")) == "Apple iPhone 16 Pro Max"


def test_article_and_video():
    html = """<script type="application/ld+json">{"@type": "Review",
        "reviewRating": {"ratingValue": "9", "bestRating": "10"}}</script>"""
    assert reviews.read_article(html, "u", "A review")["rating"] == 4.5
    html = ('"ownerChannelName":"Tech" "viewCount":"500" "likeCount":"20" "lengthSeconds":"3725" '
            r'"shortDescription":"Buy it here, it is cheap and it is good: https://shop.in/1234567890\n\n0:00 - Intro\n[04:43] Battery life\n1:02:00 End"')
    video = reviews.read_video(html, "https://www.youtube.com/watch?v=1", "A")
    assert (video["channel"], video["views"], video["likes"], video["length"]) == ("Tech", 500, 20, "62:05")
    assert [(part["time"], part["title"]) for part in video["chapters"]] == [("0:00", "Intro"), ("04:43", "Battery life"), ("1:02:00", "End")]
    assert video["chapters"][2]["url"] == "https://www.youtube.com/watch?v=1&t=3720" and video["about"] == ""       # an advert
    assert reviews.find_chapters("Live at 10:30 AM\n10:30 AM every day", "u") == []                                 # no list of parts


def test_strange_video_does_not_hide_the_prices():
    links = {}, {"https://www.youtube.com/watch?v=1": "A"}
    strange = lambda links, country: {link: (r'"ownerChannelName":"a\x"', "") for link in links}
    with patch.object(reviews, "search_miscellaneous", lambda *question: links), patch.object(pc, "download_many_fast", strange):
        assert reviews.find_miscellaneous(item("A"), pc.LEVELS["low"]) == ([], [])


# ---------- Running things at the same time ----------
def test_engines_run_together():
    """Both engines must work at the same time, but each with only one search at a time."""
    working, most, together = [], {}, []
    lock = threading.Lock()

    def slow_search(engine, query, result_pages, country, log=None):
        with lock:
            working.append(engine)
            most[engine] = max(most.get(engine, 0), working.count(engine))
            together.append(len(set(working)))
        time.sleep(0.05)
        with lock:
            working.remove(engine)
        return [{"href": query, "title": engine}]

    searches = [(engine, str(number)) for number in range(4) for engine in ("yandex", "yahoo")]
    real_search, pc.run_search = pc.run_search, slow_search
    try:
        cache = {}
        answers = pc.run_searches(searches, cache, 1)
        saved_answers = pc.run_searches(searches, cache, 1)
    finally:
        pc.run_search = real_search
    assert [(row[0]["title"], row[0]["href"]) for row in answers] == searches      # same order
    assert saved_answers == answers
    assert max(together) == 2 and most == {"yandex": 1, "yahoo": 1}


def test_api_groups_run_together():
    """Groups meet at a barrier, so this only passes if all of them run at the same time.
    A broken API must not stop the others."""
    barrier = threading.Barrier(3, timeout=5)

    def working(query):
        barrier.wait()
        return [apis.make_offer("A", "u", "Croma", "₹500")]

    def broken(query):
        barrier.wait()
        raise KeyError("new format")

    real_groups = apis.PRICE_GROUPS
    apis.PRICE_GROUPS = {"One": [("A", working, [])], "Two": [("B", broken, [])], "Three": [("C", working, [])]}
    try:
        offers = apis.find_offers("iphone", {"One": ["A"], "Two": ["B"], "Three": ["C"]}, lambda text: None)
    finally:
        apis.PRICE_GROUPS = real_groups
    assert [offer["group"] for offer in offers] == ["One", "Three"]


def test_engines_swap_in_next_round():
    product = {**item("Apple iPhone 16 128GB Black"), "url": "https://www.amazon.in/dp/1"}
    sites = ["amazon.in", "flipkart.com", "croma.com"]
    first = pc.make_shop_searches(product, sites, 0)
    second = pc.make_shop_searches(product, sites, 1)
    assert [engine for engine, query in first] == ["yahoo", "yandex"]       # amazon.in is your link
    assert [engine for engine, query in second] == ["yandex", "yahoo"]


# ---------- Scraping libraries (scrapers.py) ----------
SHOP_PAGE = """<h1>Apple iPhone 16 128GB</h1><div><div><del>₹79,900</del> <span class="now">₹69,900</span>
    <p>EMI from ₹3,000 per month</p><button>Add to Cart</button></div></div>
    <a href="/p/1">Apple iPhone 16 128GB Black</a> <a href="/p/2">Apple iPhone 16 Pro 128GB</a>
    <a href="https://other.com/p">Apple iPhone 16 128GB</a>"""


def test_price_needs_two_libraries():
    both = ["Parsel", "PyQuery"]
    assert scrapers.find_visible_price(SHOP_PAGE, "https://a.in/1", both) == ("₹69,900", "Parsel + PyQuery")
    assert scrapers.find_visible_price(SHOP_PAGE, "https://a.in/1", ["Parsel"]) == ("", "")
    other_price_first = SHOP_PAGE.replace("</h1>", "</h1><p>₹999</p>")          # they do not agree
    assert scrapers.find_visible_price(other_price_first, "https://a.in/1", both) == ("", "")
    no_button = SHOP_PAGE.replace("Add to Cart", "Share")
    assert scrapers.find_visible_price(no_button, "https://a.in/1", both) == ("", "")
    status, found = pc.check_page({**item("Apple iPhone 16 128GB"), "currency": "INR"}, (SHOP_PAGE, ""), "https://a.in/1", both)
    assert (status, found["price"], found["match"]) == ("ok", 69900, "Check details")


def test_scrapling_remembers_the_place():
    real_file = scrapers.MEMORY_FILE
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        scrapers.MEMORY_FILE = Path(folder, "places.db")
        try:
            assert scrapers.price_with_scrapling(SHOP_PAGE, "https://a.in/1") == ""     # nothing learned yet
            scrapers.remember_place(SHOP_PAGE, "https://a.in/1", 69900)
            next_page = SHOP_PAGE.replace("₹69,900", "₹59,900")
            assert scrapers.price_with_scrapling(next_page, "https://a.in/2") == "₹59,900"
            assert scrapers.price_with_scrapling("<h1>Sold out</h1>", "https://a.in/3") == ""
        finally:
            scrapers.MEMORY_FILE = real_file


def test_product_links():
    links = scrapers.find_product_links(SHOP_PAGE, "https://a.in/search",
                                        {**item("Apple iPhone 16 128GB"), "url": ""})
    assert links == ["https://a.in/p/1"]            # not the Pro, not the other website


def test_hidden_product_list():
    """Myntra: the list is only in the hidden data. The menu (BreadcrumbList) is not a product list."""
    def entry(kind, link, name):
        return {"@type": kind, "itemListElement": [{"@type": "ListItem", "url": link, "name": name}]}
    data = [entry("BreadcrumbList", "https://a.in/all", "Apple iPhone 16 128GB"),
            {"@graph": [entry("ItemList", "/p/9", "Apple iPhone 16 128GB Black")]}]
    html = f'<script type="application/ld+json">{json.dumps(data)}</script><a href="/p/8">Help</a>'
    links = scrapers.find_product_links(html, "https://a.in/list", {**item("Apple iPhone 16 128GB"), "url": ""})
    assert links == ["https://a.in/p/9"]


class FakeShop(BaseHTTPRequestHandler):
    """A shop on this computer. Every page is SHOP_PAGE."""
    def do_GET(self):
        self.send_response(404 if self.path == "/robots.txt" else 200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(SHOP_PAGE.encode())

    def log_message(self, *args):       # do not print every visit
        pass


def test_crawlers_can_start():
    """They run in their own process. If that breaks, the tool shows no error, it only finds less."""
    shop = ThreadingHTTPServer(("127.0.0.1", 0), FakeShop)
    threading.Thread(target=shop.serve_forever, daemon=True).start()
    start = f"http://127.0.0.1:{shop.server_port}"
    product = {**item("Apple iPhone 16 128GB"), "url": ""}
    with pc.ThreadPoolExecutor() as pool:
        answers = list(pool.map(lambda name: scrapers.crawl(name, [start + "/list"], product), scrapers.CRAWLERS))
    shop.shutdown()
    assert [list(pages) for pages in answers] == [[start + "/p/1"]] * 2, answers


def test_verdict():
    story = "<p>The phone has a bright screen and a fast chip, and we used it every day for two weeks. " \
            "The battery was still half full in the evening, and the camera took very good photos when it was dark. " \
            "It is also small and light, so it is easy to hold in one hand on the bus or in the kitchen.</p>" * 5
    page = f"<html><body><div class='sidebar menu'><a href='/d'>Overall best deals of the week, click here to see all of them now</a></div>" \
           f"<article>{story}" \
           "<p>Overall, this is the best small phone that you can buy this year, and we loved it.</p></article></body></html>"
    for name in scrapers.ARTICLE_READERS:
        assert scrapers.read_verdict(page, [name]).startswith("Overall, this is"), name


def test_shops_that_refuse_are_left_alone():
    pages = {"https://a.in/1": ("", "refused (403)"), "https://b.in/1": ("", "anti-bot page"),
             "https://c.in/1": ("", "too slow"), "https://d.in/1": ("<html>", "")}
    assert pc.sites_refusing(pages) == {"a.in", "b.in"}


def test_shop_list_grows():
    real_file = scrapers.SHOPS_FILE
    with tempfile.TemporaryDirectory() as folder:
        scrapers.SHOPS_FILE = Path(folder, "shops.json")
        try:
            assert scrapers.load_shops() == scrapers.FIRST_SHOPS
            scrapers.save_shops(["new.in", scrapers.FIRST_SHOPS[0]])
            assert scrapers.load_shops() == ["new.in"] + scrapers.FIRST_SHOPS       # newest first, no copies
        finally:
            scrapers.SHOPS_FILE = real_file


def test_library_levels():
    names = [scrapers.library_names(pc.LEVELS[level]["libraries"]) for level in ("low", "medium", "high", "ultra")]
    assert names[0] == ["BeautifulSoup", "lxml", "Selectolax"]
    for smaller, bigger in zip(names, names[1:]):
        assert set(smaller) < set(bigger)           # every level has everything of the one before, and more
    assert len(names[3]) == 12


# ---------- Input: link or text, level, choice ----------
def test_answers():
    assert pc.check_product("iphone 18 pro") == "iphone 18 pro"
    assert pc.check_product("www.amazon.in/dp/B1") == "https://www.amazon.in/dp/B1"
    assert pc.check_product("https://amazon.in/dp/B1") == "https://amazon.in/dp/B1"
    assert pc.check_product("ps5") == "ps5"
    assert pc.check_product("iphone") is None and pc.check_product("") is None      # too general
    assert pc.check_level("ULTRA") == "ultra" and pc.check_level("") == "medium"
    assert pc.check_level("fast") is None
    assert pc.check_choice("2") == "2" and pc.check_choice("") == "3" and pc.check_choice("4") is None


def test_typed_name():
    phone = pc.product_from_text("iphone 18 pro")
    def result(title):
        return pc.compare_products(phone, item(title))[0]
    assert result("Apple iPhone 18 Pro (256 GB, Black)") == "Likely"        # storage is a bonus
    for other in ("Apple iPhone 18 Pro Max 256GB", "Apple iPhone 18 256GB", "Apple iPhone 17 Pro 256GB",
                  "Spigen Case for iPhone 18 Pro"):
        assert result(other) == "", other
    phone = pc.product_from_text("iphone 18 pro 256gb")
    assert result("Apple iPhone 18 Pro 512GB") == ""
    assert result("Apple iPhone 18 Pro") == "Check details"


def test_page_without_currency():
    """Your page shows no currency. Prices in rupees must still be accepted."""
    product = {**item("Apple iPhone 16 128GB Black"), "currency": ""}
    html = """<script type="application/ld+json">{"@type": "Product", "name": "Apple iPhone 16 128GB Black",
        "offers": {"price": 100, "priceCurrency": "%s"}}</script>"""
    assert pc.check_page(product, (html % "INR", ""), "https://a.com/1")[0] == "ok"
    assert pc.check_page(product, (html % "USD", ""), "https://a.com/1")[0] == "different currency"
    status, shop = pc.check_page(product, (html % "", ""), "https://a.com/1")      # the shop shows no currency either
    assert status == "ok" and pc.price_text(shop) == "INR 100.00"


def test_levels():
    used = []
    real_run, apis.run_api = apis.run_api, lambda api, query, log: used.append(api[0]) or (api[0], [])
    real_is_on, apis.is_on = apis.is_on, lambda needed: True             # as if we had all keys
    try:
        def apis_used(level_name):
            """Every API that can run in this level. All of them return nothing here, so the backups run too."""
            used.clear()
            level = pc.LEVELS[level_name]
            options = level["apis"], (lambda text: None), level["use_all_apis"]
            apis.find_offers("x", *options)
            apis.find_links("x", *options)
            return sorted(used)
        assert apis_used("low") == []               # low must never use an API
        assert apis_used("medium") == ["SerpApi", "Serper", "Serper"]
        assert apis_used("high") == ["DataForSEO", "OpenWeb Ninja", "Scrapingdog", "SerpApi", "SerpApi",
                                     "Serper", "Serper"]
        assert apis_used("ultra") == ["DataForSEO", "OpenWeb Ninja", "Scrapingdog", "SearchApi", "SearchApi",
                                      "SerpApi", "SerpApi", "Serper", "Serper", "Zenserp"]
    finally:
        apis.run_api, apis.is_on = real_run, real_is_on


def test_api_order():
    """The level decides which API is tried first."""
    group = [("One", None, []), ("Two", None, []), ("Three", None, [])]
    assert [api[0] for api in apis.pick_apis(group, ["Three", "One"])] == ["Three", "One"]


def test_strange_price():
    def shop(price):
        return {"price": price, "match": "Likely", "reason": ""}
    shops = [shop(3925), shop(154900), shop(160900), shop(164900), shop(100000)]
    pc.mark_strange_prices(shops)
    assert [item["match"] for item in shops] == ["Check details"] + ["Likely"] * 4
    shops = [shop(9990), shop(300)]
    pc.mark_strange_prices(shops, your_price=284)
    assert [item["match"] for item in shops] == ["Check details", "Likely"]


def test_link_with_spaces():
    assert apis.make_offer("A", "https://g.com/?q=a b", "", 1)["url"] == "https://g.com/?q=a%20b"


# ---------- Website ----------
def shop_row(url, title, price, match="Likely", **more):
    return {"url": url, "title": title, "price": price, "mrp": None, "currency": "INR", "stock": "In stock", "match": match,
            "reason": "title matches", "barcode": "", "model": "", "rating": None, "rating_count": 0, "reviews": [], **more}


def test_all_steps():
    """compare() and main(), with our own shops instead of the internet."""
    name = "iPhone 18 Pro"
    offer = {**apis.make_offer(name, "https://www.croma.com/p", "Croma", "₹1,59,900", rating=4.4, rating_count=900),
             "source": "Serper", "group": "Amazon"}
    found = [shop_row("https://a.in/p", name, 160900.0), shop_row("https://cheap.in/p", name, 3925.0),
             shop_row("https://soldout.in/p", name, 150000.0, stock="Out of stock")]
    steps = {"sync_playwright": MagicMock(), "find_shops": lambda *question: ({}, [offer]),
             "read_your_product": lambda browser, url, country: shop_row(url, "" if "broken" in url else name, 164900.0),
             "read_all_pages": lambda *question: (list(found), ["https://a.in/2", "https://ajio.com/1"], {})}
    link = "https://www.flipkart.com/p"
    with patch.multiple(pc, **steps), patch.object(reviews, "find_miscellaneous", lambda *question: ([], [])):
        result = pc.compare(link, "low", "3")
        assert pc.compare("https://broken.in/p", "low", "3") is None
        with patch.object(sys, "argv", ["price_compare.py", link, "low", "3"]), pc.console.capture() as printed:
            pc.main()
    shops = [pc.shop_name(row) for row in result["products"]]
    assert shops == ["croma.com", "a.in", "flipkart.com", "cheap.in", "soldout.in"]     # cheapest first, unsure and sold out last
    assert result["products"][3]["match"] == "Check details"
    assert result["unread"] == ["https://ajio.com/1"]           # a.in already has a price
    assert list(result["rated"]) == ["croma.com"]               # the rating from the API
    for text in ("croma.com", "159,900", "https://ajio.com/1", "OVERALL RATING: 4.4/5"):
        assert text in printed.get(), text


def test_files_are_in_the_project_folder():
    folder = Path(__file__).parent
    assert apis.ROOT == scrapers.SHOPS_FILE.parent == scrapers.MEMORY_FILE.parent == pc.CACHE_FILE.parent == folder


def send_form(result=None, **answers):
    """Fill in the form, but give our own result instead of searching. Returns (page, what was searched)."""
    searched = []
    real_compare, pc.compare = pc.compare, lambda *question: searched.append(question) or result
    try:
        website = Client(SERVER_NAME="localhost")
        page = website.post("/", {"product": "iphone 18 pro", "country": "IN", "level": "low", "choice": "3", **answers})
    finally:
        pc.compare = real_compare
    assert page.status_code == 200
    return page.content.decode(), searched


def make_result(products, **more):
    return {"product": pc.product_from_text("iphone 18 pro"), "products": products, "unread": [], "rated": {},
            "articles": [], "videos": [], **more}


def chosen(page):
    """The answers that are selected in the three dropdowns: ['IN', 'low', '3']"""
    return [tag["value"] for tag in pc.BeautifulSoup(page, "lxml").select("option[selected]")]


def shop_rows(page):
    """The text of every shop in the table."""
    soup = pc.BeautifulSoup(page, "lxml")
    assert soup.select_one(".details td")["colspan"] == str(len(soup.select("thead th")))       # else the columns jump
    return [" ".join(row.text.split()) for row in soup.select("tr.shop")]


def test_website_form():
    page = Client(SERVER_NAME="localhost").get("/").content.decode()
    assert chosen(page) == ["IN", "low", "3"]                    # the free level, so nobody uses credits by accident
    assert "<table" not in page
    page, searched = send_form(make_result([]), product=" www.amazon.in/dp/B1 ", level="high", choice="1")
    assert searched == [("https://www.amazon.in/dp/B1", "high", "1", "IN")]
    assert chosen(page) == ["IN", "high", "1"] and "No prices found" in page


def test_website_wrong_answers():
    for wrong in ({"product": "iphone"}, {"product": ""}, {"level": "fast"}, {"choice": "4"}):
        page, searched = send_form(**wrong)
        assert "errorlist" in page and searched == [], wrong
    page, searched = send_form(None, product="https://a.in/broken")
    assert pc.NOT_READABLE in page and len(searched) == 1


def test_website_shows_prices():
    products = [shop_row("https://www.vijaysales.com/p", "iPhone 18 Pro", 154900.0, mrp=164900.0),
                shop_row("", "iPhone 18 Pro", 159900.0, shop="Croma", source="Serper"),
                shop_row("https://b.in/p", "<script>alert(1)</script>", 99.5, "Check details", reason="price looks too low"),
                shop_row("https://c.in/p", "iPhone 18 Pro", 90000.0, stock="Out of stock")]
    page, searched = send_form(make_result(products, unread=["https://www.ajio.com/p/1"]), choice="1")
    soup = pc.BeautifulSoup(page, "lxml")
    best = soup.select_one(".best")
    assert best.select_one(".price").text == "₹1,54,900" and "Save ₹5,000 vs highest" in " ".join(best.text.split())
    assert best.select_one(".button")["href"] == "https://www.vijaysales.com/p"
    first, second, unsure, sold_out = shop_rows(page)           # the last two are cheaper, but nobody can be sure or buy it
    assert first == "vijaysales.com iPhone 18 Pro ₹1,54,900 Lowest price In stock Visit Store"
    assert second == "Croma iPhone 18 Pro ₹1,59,900 ₹5,000 more In stock No link"           # an API price without a web address
    assert "Check first: price looks too low ₹99.50 Not compared" in unsure
    assert "₹90,000 Sold out Out of stock" in sold_out
    assert [row["data-group"] for row in soup.select("tbody[data-group]")] == ["0", "0", "1", "2"]         # page.js sorts with it
    details = [" ".join(row.text.split()) for row in soup.select("tr.details")]
    assert "₹1,64,900" in details[0] and "₹1,59,900 (₹5,000 more than vijaysales.com)" in details[1] and "Serper" in details[1]
    assert "<script>alert" not in page                          # text from a shop must never run as code
    assert ">ajio.com</a>" in page
    assert "Product rating" not in page                         # only prices were asked

    for part in (products[2:], products[:1], products[:1] + products[2:]):
        page, searched = send_form(make_result(part))
        assert "Lowest price" not in page                       # fewer than 2 prices that we are sure about


def test_website_shows_reviews():
    croma = shop_row("https://www.croma.com/p", "iPhone 18 Pro", 160900.0, rating=4.5, rating_count=4445, positive=93, reviews=[
        {"stars": 4, "title": "Worth it", "text": "Good phone<script>", "date": "Oct 2025", "verified": True}])
    other = shop_row("https://www.apple.com/p", "iPhone 18 Pro", None, "", rating=4.9, rating_count=1)
    result = make_result([croma], rated={"apple.com": other, "croma.com": croma},
                         articles=[{"url": "https://blog.in/1", "title": "A review", "summary": "Nice", "rating": 4.5}],
                         videos=[{"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "A video", "channel": "Tech",
                                  "views": 12345, "likes": 20, "length": "9:09", "about": "",
                                  "chapters": [{"time": "0:26", "title": "Battery", "url": "https://www.youtube.com/watch?v=1&t=1026"}]}])
    page, searched = send_form(result, choice="2")
    for text in ("4.5 out of 5</b>", "from 4,446 ratings</a>", "₹1,60,900", "i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg", "&amp;t=1026"):
        assert text in page, text
    soup = pc.BeautifulSoup(page, "lxml")
    numbers, tabs, customer, article, video = [[" ".join(box.get_text(" ").split()) for box in soup.select(where)] for where in (
        ".numbers li", ".tabs button", ".comments .review", ".articles .review", ".videos .review")]
    assert numbers == ["Overall 4.5 4,446 ratings", "Positive 93% on croma.com", "Sources 4 shops, articles, videos"]
    assert tabs == ["All 3", "Customers 1", "Articles 1", "YouTube 1"]
    assert customer == ["4 out of 5 croma.com verified purchase “Good phone<script>” Read more Worth it Oct 2025"]
    assert article == ["blog.in 4.5 /5 A review Nice Read full review"]
    assert "9:09 Tech A video 12,345 views 20 likes What it covers →" in video[0] and "0:26 Battery" in video[0]
    first, second = shop_rows(page)                             # most ratings first
    assert "croma.com" in first and "Positive, 4,445 ratings" in first and "Exceptional, 1 rating" in second
    assert ">Price</th>" not in page and "No price found" not in page             # only reviews were asked

    page, searched = send_form(result, choice="3")              # both: apple.com has a rating, but no price
    assert "₹1,60,900" in shop_rows(page)[0] and "No price found" in shop_rows(page)[1]
    assert page.count("Same product?") == 1                      # we do not know it for apple.com


def test_sentiment():
    for rating, words in ((5, "Exceptional"), (4.8, "Very positive"), (4.3, "Mostly positive"), (3.0, "Mixed"), (1, "Negative"), (None, "")):
        assert services.get_sentiment(rating) == words, rating


def test_website_shows_the_progress():
    pc.log_step("STEP 2: Searching the web")
    answer = Client(SERVER_NAME="localhost").get("/progress/").json()
    assert answer["messages"][-1] == "STEP 2: Searching the web"            # page.js looks for lines that start with STEP


def test_website_is_safe():
    other_website = Client(SERVER_NAME="localhost", enforce_csrf_checks=True)       # does not have our secret token
    assert other_website.post("/", {"product": "iphone 18 pro", "level": "ultra", "choice": "3"}).status_code == 403
    assert services.make_link("javascript:alert(1)", "shop") == "shop"
    assert services.make_link('https://a.in/"><b>', "<b>") == \
        '<a href="https://a.in/&quot;&gt;&lt;b&gt;" target="_blank" rel="noopener">&lt;b&gt;</a>'


def test_indian_prices():
    prices = {284: "₹284", 1499: "₹1,499", 98765: "₹98,765", 164900: "₹1,64,900", 12345678: "₹1,23,45,678", 471.9: "₹471.90"}
    for price, text in prices.items():
        assert services.money(price, "INR") == text
    assert services.money(1299, "USD") == "$1,299" and services.money(None, "INR") == ""


# ---------- Short links ----------
def test_long_title_of_an_air_purifier():
    """The size of the room is not a part of the model number."""
    title = "PHILIPS AC0920/60 Covers Small Rooms up to 30m sq.(690 sqft) 250 m3/h CADR HEPA Portable Room Air Purifier"
    assert pc.short_name(title) == "PHILIPS AC0920/60"
    for other in ("Philips AC0920 Air Purifier for Bedroom | Tested at 2000 AQI", "Buy Philips AC0920/60 700Sqft Smart Air Purifier with Real Time AQI"):
        assert match(title, other), other
    for other in ("Philips AC0950/60 Smart Air Purifier", "Philips AC0920/10 Air Purifier", "Philips AC0950 Air Purifier"):
        assert not match(title, other), other


def test_old_link_to_a_list():
    """Vijay Sales sends old products to a list. The first price there is from another product."""
    assert pc.is_gone("https://www.vijaysales.com/p/230473/realme-buds", "https://www.vijaysales.com/c/truly-wireless-earbuds")
    assert not pc.is_gone("https://www.myntra.com/29441360", "https://www.myntra.com/shoes/puma/29441360/buy")
    assert pc.is_gone("https://www.nike.com/in/t/air-force-1", "https://www.nike.in/")
    assert not pc.is_gone("https://shop.in/products/shirt", "https://shop.in/shirt")


def test_search_engine_knows_the_name():
    page = {"href": "https://hm.com/en_in/productpage.0685816332.html", "title": "Buy Regular Fit T-shirt Online | H&M IN", "body": ""}
    real, pc.run_search = pc.run_search, lambda *arguments: [page]
    try:
        assert pc.ask_search_engines("https://www2.hm.com/en_in/productpage.0685816332.html?x=1") == "Regular Fit T-shirt"
        assert pc.ask_search_engines("https://www2.hm.com/en_in/productpage.1.html") == ""         # another product
    finally:
        pc.run_search = real


def test_google_shopping_for_your_shop():
    """The shop refused us: ask Google Shopping one time more with the name of the shop, but never on level low."""
    asked, real = [], pc.search_apis.find_offers
    offer = {**pc.search_apis.make_offer("Lakme Rouge Bloom Lipstick", "https://www.google.com/x", "Nykaa", "₹499"), "source": "Serper", "group": "Google Shopping"}
    pc.search_apis.find_offers = lambda query, *rest: asked.append(query) or [offer]
    product = {**pc.product_from_text("Lakme Rouge Bloom Lipstick"), "from_link": "https://www.nykaa.com/lakme/p/17067520"}
    try:
        assert pc.ask_for_your_shop(product, [], pc.LEVELS["low"]) == [] and not asked
        offers = pc.ask_for_your_shop(product, [], pc.LEVELS["medium"])
        assert len(asked) == 1 and asked[0].endswith(" nykaa")
        assert pc.ask_for_your_shop(product, offers, pc.LEVELS["medium"]) == offers and len(asked) == 1
    finally:
        pc.search_apis.find_offers = real
    found = pc.add_your_price(product, pc.add_api_offers(product, [], offers, ["nykaa.com"]))
    assert [(item["shop"], item["price"]) for item in found] == [("nykaa.com", 499)]
    # JioMart: we can read the page, but it has no price. Then your link gets the price, and there is no second row
    page = {**product, "url": "https://www.nykaa.com/lakme/p/17067520", "is_text": False, "from_link": "", "match": "Your link"}
    assert pc.add_your_price(page, found) == [] and page["price"] == 499 and page["found_by"] == "Google Shopping"


def test_shop_words():
    for site, word in {"adidas.co.in": "adidas", "in.puma.com": "puma", "hm.com": "hm", "nykaafashion.com": "nykaafashion", "amazon.co.uk": "amazon"}.items():
        assert pc.shop_word(site) == word, site
    for seller, site in {"Nykaa Fashion": "nykaafashion.com", "adidas India": "adidas.co.in", "H&M": "hm.com", "Croma": "croma.com", "AJIO.com": "ajio.com"}.items():
        assert pc.find_offer_shop({"url": "", "seller": seller}, [site]) == site, seller


def test_numbers_in_real_titles():
    """Real titles of shops. All of these were judged wrongly before 2027-01-01."""
    same = [("Casio F91W watch", "Casio F-91W-1 Digital Watch"), ("Bajaj Majesty RX11", "Bajaj Majesty RX 11 2000 Watt White Room Heater"),
            ("Dell Inspiron 15 3520", "Dell Inspiron 15 3520 Core i3 12th Gen Laptop"), ("JBL Tune 770NC", "JBL Tune 770 NC Wireless Headphones"),
            ("Lakme 9to5 primer matte lipstick", "Lakmé 9 To 5 Primer + Matte Lipstick"), ("Prestige Iris 750 W", "Prestige Iris 750 Watt 3 Jar Mixer Grinder"),
            ("Redmi Note 13 Pro 5G 256GB", "Xiaomi Redmi Note 13 Pro 5G Smartphone 8+256GB"), ("Philips AC0920", "Philips PureProtect Mini 900 Series Air Purifier AC0920/10"),
            ("Coca Cola 1000ml", "Coca Cola 1 litre")]
    different = [("Samsung Galaxy S24 256GB", "Samsung Galaxy S24+ 256GB"), ("Logitech MX Master 3", "Logitech MX Master 3S"), ("iPhone 16", "iPhone 16e 128GB"),
                 ("JBL Flip 6", "JBL Flip 5 with 6 months warranty"), ("Lenovo LOQ i5 laptop", "Lenovo LOQ i7 laptop"), ("Intel Core i5-13400F", "Intel Core i5-12400F"),
                 ("Maggi noodles 280g", "Maggi noodles 280g (Pack of 6)"), ("Milton Thermosteel 1 litre", "Milton Thermosteel 500ml"), ("Nikon Z6 II", "Nikon Z6 III"),
                 ("American Tourister Ivy 68 cm", "American Tourister Heat Wave 68 cm"), ("JBL Tune 770NC", "Restored JBL Tune 770NC"), ("Puma Smash v2", "Puma Smash v2 Kid's Sneakers")]
    for pairs, answer in ((same, True), (different, False)):
        for a, b in pairs:
            product = pc.product_from_text(a)
            match, reason = pc.compare_products(product, {**product, "title": b, "is_text": False})
            assert bool(match) == answer, f"{a} | {b} | {reason}"


def test_details_inside_and_used_items():
    link = {**pc.product_from_text("x y"), "is_text": False, "title": "boAt Rockerz 450 | Headphones with 15 Hours Playback, 40mm Dynamic Driver, 300 mah Battery"}
    match = lambda title: pc.compare_products(link, {**link, "title": title})[0]
    assert match("Boat Rockerz 450 On Ear Bluetooth Headphones") == "Likely"            # the battery is not a size that you choose
    assert match("boAt Rockerz 450 Headphone Open Box 3 Month Warranty") == ""
    bank = {**link, "title": "Mi Power Bank 20000mAh"}
    assert pc.compare_products(bank, {**bank, "title": "Mi Power Bank 10000mAh"})[0] == ""


def test_microdata():
    """A shop without JSON-LD"""
    html = """<html><body><div itemscope itemtype="https://schema.org/Product"><h1 itemprop="name">Prestige Iris 750 W Mixer</h1><span itemprop="gtin13">8901365123456</span>
    <div itemprop="offers" itemscope itemtype="https://schema.org/Offer"><meta itemprop="price" content="3299"><meta itemprop="priceCurrency" content="INR">
    <link itemprop="availability" href="https://schema.org/InStock"></div></div></body></html>"""
    product = pc.read_product(html, "https://shop.in/p/1")
    assert (product["title"], product["price"], product["currency"], product["stock"], product["barcode"]) == ("Prestige Iris 750 W Mixer", 3299, "INR", "In stock", "8901365123456")


def test_engines():
    product = pc.product_from_text("iphone 16")
    assert {engine for engine, search in pc.make_web_searches(product, 2)} == {"yandex", "yahoo"}
    assert "brave" in pc.LEVELS["high"]["engines"] and "engines" not in pc.LEVELS["medium"]


def test_mood():
    assert pc.reviews.find_mood("The sound is excellent and the battery life is great. We love it.") == "Positive"
    assert pc.reviews.find_mood("Terrible battery, bad sound and an awful fit. Do not buy this.") == "Negative"
    assert pc.reviews.find_mood("") == ""


def test_one_shop_has_one_name():
    links = {"https://dl.flipkart.com/dl/a/p/itm1": "flipkart.com", "https://www.flipkart.com/a": "flipkart.com", "https://m.shop.co.uk/a": "shop.co.uk",
             "https://luxury.tatacliq.com/a": "luxury.tatacliq.com", "https://dl.com/a": "dl.com", "https://mobile.de/a": "mobile.de", "https://[": ""}
    for link, name in links.items():
        assert pc.site_name(link) == name, link


def test_short_links():
    class Reply:
        def __init__(self, url): self.url = url
        def __enter__(self): return self
        def __exit__(self, *error): pass
    real, asked = "https://www.amazon.in/dp/B0HG96MZ9P?ref=x", []
    leads_to = {"https://amzn.in/d/00igwnvg": real, "https://www.shop.in/a": "https://shop.in/a?new=1", "https://nike.com/t/a": "https://www.nike.in/"}

    def fake_get(url, **options):
        asked.append(url)
        if url not in leads_to:
            raise pc.requests.ConnectionError
        return Reply(leads_to[url])
    real_get, pc.requests.get = pc.requests.get, fake_get
    try:
        assert pc.follow_short_link("https://amzn.in/d/00igwnvg") == real
        assert pc.follow_short_link("https://www.shop.in/a") == "https://www.shop.in/a"       # the same website
        assert pc.follow_short_link("https://nike.com/t/a") == "https://nike.com/t/a"
        assert pc.follow_short_link("https://broken.in/x") == "https://broken.in/x"
        long_link = "https://www.shop.in/" + "a" * 60
        assert pc.follow_short_link(long_link) == long_link and long_link not in asked
    finally:
        pc.requests.get = real_get


def test_name_from_link():
    names = {
        "https://www.nike.com/in/t/air-force-1-07-shoes-WrLlWX/CW2288-111": "nike air force 1 07 shoes",
        "https://www.croma.com/apple-iphone-15-128gb-black-/p/300652": "apple iphone 15 128gb black",
        "https://www.ajio.com/h-m-women-straight-fit-jeans/p/700342445_blue": "h&m women straight fit jeans",
        "https://www.jiomart.com/product/apple-iphone-16-pro-256-gb-mhxt4r-17505417": "apple iphone 16 pro 256 gb",
        "https://www.adidas.co.in/samba-og-shoes/B75806.html": "adidas samba og shoes",
        "https://www2.hm.com/en_in/productpage.1227154001.html": "",
        "https://www.croma.com/phones/mobile-phones/c/10": "",
        "https://www.amazon.in/dp/B0HG96MZ9P": "", "https://www.nike.com": "",
    }
    for link, name in names.items():
        assert pc.name_from_link(link) == name, (link, pc.name_from_link(link))


def test_refused_link():
    """The shop refuses us: search for the name in the link. A page that is gone stays an error."""
    link = "https://www.croma.com/apple-iphone-15-128gb-black-/p/300652"
    real = pc.download_fast, pc.download_many_with_browser
    pc.download_many_with_browser = lambda browser, links, country: {links[0]: ("", "refused (403)")}
    try:
        pc.download_fast = lambda url, country: ("", "refused (403)")
        product = pc.read_your_product(None, link)
        assert product["title"] == "apple iphone 15 128gb black" and product["is_text"] and product["from_link"] == link
        assert "croma.com did not let us read" in " ".join(pc.make_notes(product))
        assert pc.read_your_product(None, "https://www.amazon.in/dp/B0HG96MZ9P?ref=" + "x" * 60)["title"] == ""
        pc.download_fast = lambda url, country: ("", "page not found")
        assert pc.read_your_product(None, link)["title"] == ""
    finally:
        pc.download_fast, pc.download_many_with_browser = real


def test_version_with_price():
    """One page with many colours: take the colour of the link, never the price of another colour."""
    def version(number, colour, price=None):
        return {"@type": "Product", "name": "Puma Runner", "sku": number, "color": colour,
                **({"offers": {"price": price, "priceCurrency": "INR"}} if price else {})}
    items = [version("MP000000000000001", "Black"), version("MP000000000000002", "Blue", 900),
             version("MP000000000000003", "Red", 1650)]
    assert pc.pick_product(items, "https://a.in/puma/p-mp000000000000003", None)["offers"]["price"] == 1650
    assert "offers" not in pc.pick_product(items, "https://a.in/puma", None)           # black has no price
    items.append(version("MP000000000000004", "Black", 1200))
    assert pc.pick_product(items, "https://a.in/puma", None)["offers"]["price"] == 1200


def test_hidden_price_of_your_link():
    html = "<h1>Puma Runner Shoes</h1><div><p>₹1,650</p><button>Add to cart</button></div>"
    link, real = "https://a.in/" + "x" * 60, (pc.download_fast, pc.download_many_with_browser, scrapers.price_with_scrapling)
    pc.download_fast = lambda url, country: (html, "")
    pc.download_many_with_browser = lambda browser, links, country: {links[0]: ("", "refused (403)")}
    scrapers.price_with_scrapling = lambda html, url, country: ""
    try:
        product = pc.read_your_product(None, link)
        assert product["price"] == 1650 and product["found_by"] == "Parsel + PyQuery"
        assert "please check it" in " ".join(pc.make_notes(product))
    finally:
        pc.download_fast, pc.download_many_with_browser, scrapers.price_with_scrapling = real


# ---------- Developer mode: usage and new keys ----------
def test_hits_are_counted():
    """Many workers count at the same time. No hit may get lost."""
    api = ("Test API", lambda query: ["result"], [])
    with pc.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda number: apis.run_api(api, "x", lambda text: None), range(40)))
    assert apis.count_hits("Test API") == 40


def fake_provider(answer, function):
    """Run a developer function with our own answer instead of calling the provider."""
    def fake_call(method, url, **options):
        if isinstance(answer, Exception):
            raise answer
        return answer
    real_call, dev.call = dev.call, fake_call
    try:
        return function()
    finally:
        dev.call = real_call


def test_usage_formats():
    answers = {
        "OpenWeb Ninja": ({"data": {"quotas": [{"limit": 100, "remaining": 40}]}}, (40, 100)),
        "SerpApi": ({"total_searches_left": 40, "searches_per_month": 250, "plan_renewal_date": "2027-01-05"}, (40, 250, "2027-01-05")),
        "SearchApi": ({"account": {"remaining_searches": 40, "monthly_allowance": 100}}, (40, 100, None)),
        "Search1API": ({"usage": 40}, (40, None)),
        "Scrapingdog": ({"requestLimit": 100, "requestUsed": 60}, (40, 100)),
        "Zenserp": ({"remaining_requests": 40}, (40, None)),
        "DataForSEO": ({"tasks": [{"result": [{"money": {"total": 1.0, "balance": 0.4}}]}]}, (0.4, 1.0)),
    }
    assert set(answers) == set(dev.USAGE_CHECKS)
    assert set(dev.KEY_PAGES) == set(dev.all_apis())
    for name, (answer, expected) in answers.items():
        keys = {key_name: "x" for key_name in dev.all_apis()[name]}
        assert fake_provider(answer, lambda: dev.USAGE_CHECKS[name](keys)) == expected, name


def test_update_key():
    apis.KEYS_FILE.write_text("# my keys\nSERPAPI_API_KEY=old-key-1234567\nBRAVE_API_KEY=keep\n", encoding="utf-8")
    apis.KEYS.update({"SERPAPI_API_KEY": "old-key-1234567"})
    new = {"SERPAPI_API_KEY": " new-key-7654321 "}

    saved, message = fake_provider(apis.ApiError("key not accepted"), lambda: dev.update_keys("SerpApi", new))
    assert not saved and apis.key("SERPAPI_API_KEY") == "old-key-1234567"       # a bad key changes nothing

    good = {"total_searches_left": 5, "searches_per_month": 250}
    saved, message = fake_provider(good, lambda: dev.update_keys("SerpApi", new))
    assert saved and "new-key" not in message
    assert apis.key("SERPAPI_API_KEY") == "new-key-7654321"                     # works without a restart
    text = apis.KEYS_FILE.read_text(encoding="utf-8")
    assert text == "# my keys\nSERPAPI_API_KEY=new-key-7654321\nBRAVE_API_KEY=keep\n"

    row = fake_provider(good, lambda: dev.check_api("SerpApi"))
    assert row["status"] == "Low" and row["key_ending"] == "...4321" and "new-key" not in str(row)
    for bad in ({}, {"SERPAPI_API_KEY": ""}, {"SERPAPI_API_KEY": "a\nOTHER=b"}, {"OTHER": "a"}):
        assert not dev.update_keys("SerpApi", bad)[0], bad
    apis.KEYS.clear()


def test_auto_rotate():
    """Only for a provider that can make keys, and only when it is low."""
    apis.KEYS["SERPAPI_API_KEY"] = "old-key-1234567"
    dev.KEY_MAKERS["SerpApi"] = lambda old_keys: {"SERPAPI_API_KEY": "made-key-1234567"}
    try:
        plenty = {"total_searches_left": 200, "searches_per_month": 250}
        assert fake_provider(plenty, dev.auto_rotate) == []
        assert apis.key("SERPAPI_API_KEY") == "old-key-1234567"
        fake_provider({"total_searches_left": 3, "searches_per_month": 250}, dev.auto_rotate)
        assert apis.key("SERPAPI_API_KEY") == "made-key-1234567"
    finally:
        dev.KEY_MAKERS.clear()
        apis.KEYS.clear()


if __name__ == "__main__":
    tests = [(name, test) for name, test in list(globals().items()) if name.startswith("test_")]
    failed = 0
    for name, test in tests:
        try:
            test()
            print("PASS", name)
        except AssertionError as error:
            failed += 1
            print("FAIL", name, error)
    print(f"{len(tests) - failed} of {len(tests)} tests passed")
    raise SystemExit(failed > 0)
