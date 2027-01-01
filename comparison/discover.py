"""
Finds products for a wish: "phone with good camera under 20k" -> 6 to 10 phones to choose from.

    1. Level medium, high and ultra: ask ONE Google Shopping API. Level low, or no answer: read one results page of Amazon.
    2. Keep only new, real products inside the budget. No adverts, no accessories.
    3. Put copies of the same model together, and sort them: best rating first, or lowest price first.

The wish comes from understand() in intent.py. For a gift, show gift_ideas(wish) first, then use choose_gift().
Test it:  python test_intent.py
"""

import re
import time
from urllib.parse import quote_plus

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

import price_compare as pc
from comparison import countries, search_apis

HOW_MANY = 10               # products to show
CACHE_SECONDS = 3600
cache = {}                  # {the search: (time, products)}
MORE_ACCESSORIES = {"guard", "tempered", "pouch", "sleeve", "adapter", "holder"}     # added to the list of price_compare.py

PARTS_OF = {"shirt", "dress", "kurta", "saree", "jacket", "suit", "shoes", "bag", "handbag", "backpack", "chair", "sofa"}     # a sleeve, strap or cushion belongs to these

# For whom is the gift? The first line that fits is used.
GIFTS = (
    ("kids?|child|children|son|daughter|baby|niece|nephew|toddler|little (?:boy|girl)|boys|girls|"
     r"(?:[1-9]|1[0-2]|one|two|three|four|five|six|seven|eight|nine|ten)[ -](?:year|yr)s?[ -]old",
     ["building blocks", "board game", "remote control car", "soft toy", "colouring set", "story book"]),
    ("mom|mother|mummy|maa|wife|girlfriend|gf|her|sister|women|woman|didi|girl|female|aunt",
     ["handbag", "perfume for women", "necklace", "saree", "watch for women", "face care kit"]),
    ("dad|father|papa|husband|boyfriend|bf|him|brother|men|man|bhai|boy|male|uncle",
     ["watch for men", "wallet", "perfume for men", "trimmer", "bluetooth speaker", "backpack"]),
    ("boss|colleague|teacher|office|coworker|employee",
     ["pen set", "coffee mug", "diary", "desk organizer", "steel water bottle", "table lamp"]),
    ("", ["watch", "perfume", "bluetooth speaker", "coffee mug", "table lamp", "chocolate box"]),
)


# =====================================================================
# SMALL HELPERS
# =====================================================================
def make_query(wish, currency):
    """'phone good camera under 20000'. Our own text, because pc.short_name would cut 'good camera' off."""
    low, high = get_budget(wish, currency)
    price = f"{low} to {high}" if low and high else f"under {high}" if high else f"above {low}" if low else ""
    return " ".join([wish["product"], *wish["features"], price]).strip()


def get_budget(wish, currency):
    """Returns (lowest, highest). A budget in the money of another country can not be used."""
    if wish["currency"] and wish["currency"] != currency:
        return None, None
    return wish["min_price"], wish["max_price"]


def gift_ideas(wish):
    """'gift for mom' -> ['handbag', 'perfume for women', ...]"""
    text = f"{wish['product']} {wish['original']}".lower()
    return next(ideas for people, ideas in GIFTS if re.search(rf"\b(?:{people})\b", text))


def choose_gift(wish, idea):
    """The same wish (budget, date), but now for 'handbag'."""
    return {**wish, "product": idea, "category": idea}


# =====================================================================
# WHERE THE PRODUCTS COME FROM
# =====================================================================
def make_product(title, price, currency, rating, rating_count, source, url, image=""):
    return {"title": title, "price": price, "currency": currency, "price_text": countries.money(price, currency), "rating": rating,
            "rating_count": rating_count or 0, "source": source, "url": url, "image": image}


def ask_api(query, level_name, country, log):
    """Ask Google Shopping. The next API is only asked if the first one gives nothing."""
    names = pc.LEVEL_APIS[level_name].get("Google Shopping")
    if not names:
        return []
    offers = search_apis.find_offers(query, {"Google Shopping": names}, log, False, country.code)
    return [make_product(offer["title"], offer["price"], offer["currency"] or country.currency, offer["rating"], offer["rating_count"],
                         offer["seller"], offer["url"], offer.get("image") or "") for offer in offers]


def make_amazon_link(query, budget, country):
    """The results page. Amazon wants the price in paise or cents: p_36:1000000-2000000"""
    low, high = (str(round(amount * 100)) if amount else "" for amount in budget)
    price = f"&rh=p_36%3A{low}-{high}" if low or high else ""
    return f"https://www.{country.amazon}/s?k={quote_plus(query)}{price}"


def text_of(card, selector):
    found = card.select_one(selector)
    return found.get_text(" ", strip=True) if found else ""


def is_advert(card):
    return bool("AdHolder" in card.get("class", []) or card.select_one(".puis-sponsored-label-text, a[href*='/sspa/']"))


def read_card(card, country):
    """One product of the results page."""
    titles = [found.get_text(" ", strip=True) for found in card.select("h2")]           # clothes have two: the brand, then the name
    price, _ = search_apis.read_money(text_of(card, ".a-price:not(.a-text-price) .a-offscreen"))
    rating, _ = search_apis.read_money(text_of(card, ".a-icon-alt"))
    counter = card.select_one("a[href*='customerReviews']")
    count = (counter.get("aria-label") or counter.get_text(" ", strip=True)) if counter else ""
    photo = card.select_one("img.s-image")
    return make_product(" ".join(titles), price, country.currency, rating, search_apis.read_count(count), country.amazon,
                        f"https://www.{country.amazon}/dp/{card['data-asin']}", photo.get("src", "") if photo else "")


def read_amazon_page(html, country):
    cards = BeautifulSoup(html, "html.parser").select("div[data-component-type='s-search-result'][data-asin]")
    return [read_card(card, country) for card in cards if card["data-asin"] and not is_advert(card)]


def ask_amazon(query, budget, country, log):
    """Read one results page. If Amazon refuses, we accept that and return an empty list."""
    link = make_amazon_link(query, budget, country)
    log(f"Reading the results page of {country.amazon}...")
    html, problem = pc.download_fast(link, country.code)
    products = read_amazon_page(html, country)
    if not products:
        log(f"Returned: {problem or 'no products'}. Running real browser...")
        with sync_playwright() as playwright:
            html, problem = pc.download_many_with_browser(playwright.chromium.launch(), [link], country.code)[link]
        products = read_amazon_page(html, country)
    log(f"Returned {len(products)} products." if products else f"Returned nothing: {problem or 'no products'}.")
    return products


# =====================================================================
# KEEP THE GOOD ONES
# =====================================================================
def is_unwanted(title, wish):
    """Accessories and used items, but not if you asked for them: 'phone case'"""
    asked = {pc.singular(word) for word in pc.words(f"{wish['product']} {wish['category']}")}
    if wish["category"] in PARTS_OF:
        asked |= {"sleeve", "strap", "cushion"}
    found = {pc.singular(word) for word in pc.words(pc.short_name(title))} & (pc.ACCESSORY_WORDS | MORE_ACCESSORIES)
    return bool(found - asked) or bool(pc.words(title) & pc.USED_WORDS - asked)


def is_right_brand(title, wish):
    """You asked for Samsung, so no Redmi. An iPhone does not always say Apple."""
    brand = wish["brand"].lower()
    same = {"apple": ("apple", "iphone", "ipad", "macbook", "airpods"), "samsung": ("samsung", "galaxy"),
            "levis": ("levi",), "lakme": ("lakm",)}.get(brand, (brand,))
    return any(name.replace(" ", "") in title.lower().replace(" ", "") for name in same)


def keep_good(products, wish, country, need_price=True):
    """need_price=False: a hidden price is fine too, because Amazon already looked only inside the budget."""
    low, high = get_budget(wish, country.currency)
    return [item for item in products
            if item["title"] and item["currency"] == country.currency
            and ((low or 0) <= item["price"] <= (high or float("inf")) if item["price"] else not need_price)
            and is_right_brand(item["title"], wish) and not is_unwanted(item["title"], wish)]


def model_words(title):
    """'Samsung Galaxy M35 5G (Blue, 128 GB)' -> {'samsung', 'galaxy', 'm35'}"""
    ignore = pc.get_sizes(title) | pc.get_colours(title) | pc.GENERIC_WORDS | {"4g", "5g"}
    return pc.words(pc.short_name(title)) - ignore


def is_same_model(a, b):
    """Same model in another colour, storage or shop. Without a model number only the same title counts."""
    words_a, words_b = model_words(a), model_words(b)
    if not pc.get_model_numbers(pc.short_name(a)) or words_a & pc.VERSION_WORDS != words_b & pc.VERSION_WORDS:
        return pc.words(a) == pc.words(b)
    return words_a <= words_b or words_b <= words_a


def score(item):
    """Rating weighted by the number of ratings: 5.0 from 2 people is worth less than 4.4 from 9,000."""
    count = item["rating_count"] if item["rating"] else 0
    return ((item["rating"] or 0) * count + 3.5 * 50) / (count + 50)


def merge_copies(products):
    """Keep one of each model: the first in the list."""
    kept = []
    for item in products:
        if not any(is_same_model(item["title"], other["title"]) for other in kept):
            kept.append(item)
    return kept


def find_candidates(wish, level_name, country="IN", log=print):
    """Returns up to 10 products that fit the wish. An empty list = nothing found, or the shop refused."""
    country = countries.get(wish["country"] or country)
    query, budget = make_query(wish, country.currency), get_budget(wish, country.currency)
    name = (query.lower(), wish["sort"], country.code, level_name)
    saved_at, products = cache.get(name, (0, []))
    if time.time() - saved_at < CACHE_SECONDS:
        log("Using the products we found less than 1 hour ago.")
        return products

    log(f"Searching for: {query}")
    products = keep_good(ask_api(query, level_name, country, log), wish, country)
    if not products:
        found = ask_amazon(query, budget, country, log)
        # Amazon hides the price of products that it does not deliver to the country where this server is
        products = keep_good(found, wish, country) or keep_good(found, wish, country, need_price=False)
    products.sort(key=lambda item: ((item["price"] or 0) if wish["sort"] == "price" else 0, -score(item), item["price"] or 0))
    products = merge_copies(products)[:HOW_MANY]
    log(f"Kept {len(products)} different products.")
    if products:
        cache[name] = (time.time(), products)
    return products
