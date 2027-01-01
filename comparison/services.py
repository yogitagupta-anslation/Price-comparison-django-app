"""
Connects the website to price_compare.py: runs the search, then prepares the answer for results.html.
"""

import re
from threading import Lock

from django.utils.html import format_html

import price_compare as pc
from comparison import countries, history, reviews
from comparison.countries import money

one_search = Lock()         # one search at a time, because two together would mix up search_cache.json

# The column "Sentiment" is only the star rating in words
SENTIMENTS = [(4.9, "Exceptional"), (4.7, "Very positive"), (4.5, "Positive"), (4.0, "Mostly positive"), (3.0, "Mixed"),
              (0, "Negative")]


CURRENCIES = list(dict.fromkeys(country.currency for country in countries.COUNTRIES.values()))


# =====================================================================
# SMALL HELPERS
# =====================================================================
def is_website(url):
    return url.startswith(("http://", "https://"))


def make_link(url, text):
    """A link that opens in a new tab. Some API prices have no web address, then it is only the text."""
    if not is_website(url):
        return text
    return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', url, text)


def get_sentiment(rating):
    """4.8 -> 'Very positive'"""
    return next(words for lowest, words in SENTIMENTS if rating >= lowest) if rating else ""


def video_photo(url):
    """The small picture that YouTube shows for every video."""
    number = re.search(r"[?&]v=([\w-]{11})", url)
    return f"https://i.ytimg.com/vi/{number.group(1)}/mqdefault.jpg" if number else ""


# =====================================================================
# THE TABLE: ONE ROW FOR EACH SHOP
# =====================================================================
def is_sure(item):
    """Can you buy the same product here, for this price?"""
    return bool(item["price"]) and item["match"] != "Check details" and item["stock"] != "Out of stock"


def pick_shops(result, choice):
    """Prices = all shops with a price. Reviews = all shops with a rating. Both = all of them."""
    products, rated = result["products"], result["rated"]
    if choice == "1":
        return products
    with_price = {pc.shop_name(item): item for item in products if item["price"]}
    if choice == "2":
        return [with_price.get(shop, {**item, "price": None}) for shop, item in rated.items()]
    names = {pc.shop_name(item) for item in products}
    return products + [{**item, "price": None} for shop, item in rated.items() if shop not in names and shop != "Google Shopping"]


def sort_group(item):
    """0 = you can buy it, 1 = check it yourself, 2 = sold out, 3 = no price. page.js sorts inside these groups."""
    if not item["price"]:
        return 3
    if item["stock"] == "Out of stock":
        return 2
    return 0 if is_sure(item) else 1


def read_from(item):
    """Where the price comes from, in simple words."""
    group, source = item.get("group"), item.get("source", "Website")
    return f"{group} (by {source}), not the page of the shop" if group else source


def check_budget(price, budget):
    """budget = (lowest, highest), each can be None. '' = fine, or no budget."""
    low, high = budget
    if price and high and price > high:
        return "Over your budget"
    return "Below your budget" if price and low and price < low else ""


def budget_note(prices, budget, currency):
    """You asked for a price range: say it, and say when no shop is inside it."""
    low, high = budget
    if not low and not high:
        return []
    text = f"{money(low, currency)} to {money(high, currency)}" if low and high else f"up to {money(high, currency)}" if high else f"from {money(low, currency)}"
    fits = any(not check_budget(price, budget) for price in prices)
    return [f"Your budget: {text}." + ("" if fits or not prices else f" No shop that we are sure about is inside it. The lowest sure price is {money(min(prices), currency)}.")]


def show_your_link(product):
    """A link from another country: show it, but do not compare its price."""
    if not product:
        return None
    return {"link": make_link(product["url"], pc.shop_name(product)), "title": product["title"], "price": money(product["price"], product["currency"]),
            "amount": str(product["price"] or 0), "currency": product["currency"]}


def pick_photo(result):
    """One photo for the whole product: of your link, else of the shop with the best match."""
    order = ["Your link", "Exact", "Likely"]
    items = sorted((item for item in result["products"] if item["match"] in order), key=lambda item: order.index(item["match"]))
    items = [result.get("your_link") or {}, *items, *result["rated"].values()]
    return next((item["image"] for item in items if item.get("image")), "")


def make_row(item, rated, lowest, budget=(None, None)):
    """One shop, ready to show. lowest = the lowest price we are sure about (or None)."""
    name, price, currency = pc.shop_name(item), item["price"], item.get("currency")
    opinion = rated.get(name, {})
    return {
        "shop": name, "url": item["url"] if is_website(item["url"]) else "", "link": make_link(item["url"], name),
        "title": item["title"], "image": item.get("image", ""), "stock": item.get("stock", "Unknown"), "source": read_from(item),
        "from_google": bool(item["price"]) and item.get("group") in ("Google Shopping", "Web search"),
        "match": item.get("match", ""), "reason": item["reason"] if item.get("match") == "Check details" else "",
        "price": money(price, currency), "mrp": money(item.get("mrp"), currency),
        "is_lowest": is_sure(item) and price == lowest,
        "more": money(price - lowest, currency) if lowest and is_sure(item) else "",
        "rating": opinion.get("rating"), "rating_count": opinion.get("rating_count", 0),
        "sentiment": get_sentiment(opinion.get("rating")), "reviews": opinion.get("reviews", []),
        "group": sort_group(item), "amount": str(price or 0), "currency": currency or "", "budget": check_budget(price, budget),
    }


# =====================================================================
# RUN THE SEARCH (views.py calls this)
# =====================================================================
def prepare(result, choice, budget=(None, None)):
    """Everything that results.html shows."""
    rated, country = result["rated"], countries.get(result["product"].get("country"))
    unique = reviews.remove_copies(rated)
    comments = [{**review, "shop": pc.shop_name(item)} for item in unique for review in item["reviews"]]
    articles = [{**article, "site": pc.site_name(article["url"])} for article in result["articles"] if is_website(article["url"])]
    videos = [{**video, "photo": video_photo(video["url"])} for video in result["videos"] if is_website(video["url"])]
    positive = next(((item["positive"], pc.shop_name(item)) for item in unique if item.get("positive") is not None), None)
    sure = [item for item in result["products"] if is_sure(item)]           # already sorted, cheapest first
    can_compare = choice != "2" and len(sure) > 1                           # with one price there is nothing to compare
    lowest = sure[0]["price"] if can_compare else None
    rows = [make_row(item, rated, lowest, budget) for item in pick_shops(result, choice)]
    if choice == "2":
        rows.sort(key=lambda row: -row["rating_count"])                     # most ratings first
    else:
        rows.sort(key=lambda row: (row["group"], float(row["amount"])))     # lowest price first
    refused = [url for url in result["unread"] if pc.site_name(url) in result.get("refused", ())]
    score, total, _ = reviews.overall_rating(rated)
    return {
        "title": result["product"]["title"], "image": pick_photo(result), "show_prices": choice != "2", "show_reviews": choice != "1", "rows": rows,
        "columns": {"1": 4, "2": 3, "3": 5}[choice],                            # how many columns the table has
        "best": make_row(sure[0], rated, lowest, budget) if can_compare else None,
        "country": country.name, "currency": country.currency, "list_price": country.list_price,
        "your_link": show_your_link(result.get("your_link")),
        "saving": money(sure[-1]["price"] - lowest, sure[0]["currency"]) if can_compare else "",
        "score": score, "total": total, "positive": positive, "sources": len(unique) + len(articles) + len(videos),
        "copies": len(rated) - len(unique), "comments": comments, "articles": articles, "videos": videos,
        "cards": len(comments) + len(articles) + len(videos),
        "notes": (budget_note([item["price"] for item in sure], budget, country.currency) if choice != "2" else [])
                 + pc.make_notes(result["product"]),
        "unread": [make_link(url, pc.site_name(url)) for url in result["unread"] if url not in refused],
        "refused": [make_link(url, pc.site_name(url)) for url in refused],
    }


def find(product, level, choice, country):
    """Run the search and save its prices for the price history."""
    result = pc.compare(product, level, choice, country)
    if result:
        history.save(result["products"], country)
    return result


def search(product, level, choice, country=countries.DEFAULT, min_price=None, max_price=None):
    """Returns everything for the page, or None if the page of your link could not be read."""
    with one_search:
        result = find(product, level, choice, country)
    return prepare(result, choice, (min_price, max_price)) if result else None
