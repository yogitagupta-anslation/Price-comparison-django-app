"""
Reviews and ratings for price_compare.py.

Prices + reviews:   python price_compare.py "iphone 18 pro" medium 3
Only reviews:       python price_compare.py "iphone 18 pro" medium 2

Where the reviews come from:
    SHOPS           Amazon, Flipkart, Myntra ... A shop is used even if its price is missing.
    MISCELLANEOUS   articles, blogs and YouTube videos. Not part of the overall rating.
"""

import json
import re
from calendar import month_abbr

from rich.table import Table

import price_compare as pc
from comparison import scrapers, search_apis

# =====================================================================
# SETTINGS (change these)
# =====================================================================
REVIEWS_PER_SHOP = 3        # customer reviews to show for each shop
REVIEW_LENGTH = 1000        # cut very long reviews after this many letters

REVIEW_WORDS = {"review", "reviews", "verdict", "tested", "rating"}
SOCIAL_SITES = ("youtube.", "facebook.", "instagram.", "pinterest.", "reddit.", "quora.",
                "tiktok.", "twitter.", "x.com", "wikipedia.")

# Some shops do not use the standard format, so they need their own rule: (rating, count)
SHOP_RULES = {
    "myntra.com": r'"averageRating":([\d.]+).{0,200}?"totalCount":(\d+)',
    "vijaysales.com": r"(\d(?:\.\d+)?)\s*\(\s*([\d,]+)\s*Ratings?",
}


# =====================================================================
# SMALL HELPERS
# =====================================================================
def to_five(score, best=None):
    """Turn every score into 'out of 5': 9.5 out of 10 -> 4.75. Returns None if it makes no sense."""
    score, best = pc.to_number(score), pc.to_number(best)
    if not score:                   # '0 stars from 0 ratings' means no rating
        return None
    if not best:
        best = 5 if score <= 5 else 10 if score <= 10 else 100
    return round(score / best * 5, 2) if score <= best else None


def shorten(text, length=REVIEW_LENGTH):
    text = " ".join(str(text or "").split())
    return text if len(text) <= length else text[:length].rsplit(" ", 1)[0] + "..."


def month(text):
    """'2025-10-06', 'Reviewed in India on 6 October 2025' or American 'October 6, 2025' -> 'Oct 2025'"""
    text = str(text or "")
    match = re.search(r"(\d{4})-(0[1-9]|1[0-2])-\d\d", text)
    if match:
        return f"{month_abbr[int(match.group(2))]} {match.group(1)}"
    match = re.search(r"\d ([A-Z][a-z]{2})[a-z]* (\d{4})", text) or re.search(r"\b([A-Z][a-z]{2})[a-z]* \d\d?, (\d{4})", text)
    return f"{match.group(1)} {match.group(2)}" if match else ""


def is_same_model(product, title):
    """Is this the same model? Colour, storage and RAM may differ, because
    shops share one rating between all colours and sizes."""
    a, b = product["title"], title
    return not (pc.different_words(a, b, pc.VERSION_WORDS)
                or pc.different_words(a, b, pc.ACCESSORY_WORDS)
                or pc.different_model_number(a, b)
                or pc.different_size(a, b)
                or not pc.same_name(a, b))


def model_name(product):
    """Short name for searching: 'Sony WH-1000XM5 Best Noise Cancelling...' -> 'Sony WH-1000XM5'"""
    title = pc.short_name(product["title"])
    numbers = pc.get_model_numbers(title)
    name = []
    for word in title.split():
        if name and pc.words(name[-1]) & numbers and not pc.words(word) & pc.VERSION_WORDS:
            break
        name.append(word)
    return " ".join(name[:5])


# =====================================================================
# SHOPS: READ THE RATING FROM A PRODUCT PAGE
# (read_product() in price_compare.py calls read_rating for every page)
# =====================================================================
def rating_from_hidden_data(data):
    """Read the standard format (JSON-LD). Works for Flipkart and many others."""
    rating = (pc.as_list(data.get("aggregateRating")) or [{}])[0]
    count = rating.get("ratingCount") or rating.get("reviewCount")
    return to_five(rating.get("ratingValue"), rating.get("bestRating")), pc.to_number(count)


def rating_from_html(soup):
    """Read the rating from the visible page."""
    score = pc.first_text(soup, ["#acrPopover .a-icon-alt",                 # Amazon
                                 '[itemprop="aggregateRating"] [itemprop="ratingValue"]'])
    count = pc.first_text(soup, ["#acrCustomerReviewText",                  # Amazon
                                 '[itemprop="aggregateRating"] [itemprop="ratingCount"]',
                                 '[itemprop="aggregateRating"] [itemprop="reviewCount"]'])
    return to_five(score), pc.to_number(count)


def rating_from_shop_rule(soup, html, url):
    """Use the special rule of this shop, if there is one."""
    rule = SHOP_RULES.get(pc.site_name(url))
    if not rule:
        return None, None
    match = re.search(rule, html, re.S) or re.search(rule, soup.get_text(" ", strip=True))
    return (to_five(match.group(1)), pc.to_number(match.group(2))) if match else (None, None)


def positive_percent(html):
    """How many of 100 buyers gave 4 or 5 stars. Only Flipkart tells us. None = we do not know."""
    counts = find_first(r'"individualRatingsCount":\[([^]]*)\]', html)
    stars = {star: int(count) for star, count in re.findall(r'"ratingValue":(\d),"ratingCount":(\d+)', counts)}
    total = sum(stars.values())
    return round(100 * (stars.get("4", 0) + stars.get("5", 0)) / total) if total else None


def make_review(stars, title, text, date, verified=False):
    """One customer review. verified = the shop says that this person really bought the product."""
    return {"stars": stars, "title": shorten(title, 60), "text": shorten(text), "date": month(date), "verified": verified}


def reviews_from_hidden_data(data):
    """Customer reviews in the standard format."""
    reviews = []
    for review in pc.as_list(data.get("review")):
        stars = (pc.as_list(review.get("reviewRating")) or [{}])[0]
        title, text = review.get("name"), review.get("reviewBody")
        reviews.append(make_review(to_five(stars.get("ratingValue"), stars.get("bestRating")),
                                   title if text else "", text or title, review.get("datePublished")))
    return reviews


def reviews_from_amazon(soup):
    """Customer reviews at the bottom of an Amazon page."""
    reviews = []
    for box in soup.select('[data-hook="review"]'):
        stars = pc.first_text(box, ['[data-hook="review-star-rating"]',
                                    '[data-hook="cmps-review-star-rating"]', ".a-icon-alt"])
        text = pc.first_text(box, ['[data-hook="reviewText"]', '[data-hook="review-body"]'])
        text = re.sub(r"(Brief|Full) content visible, double tap to read (full|brief) content\.?", "", text)
        text = re.sub(r"\s*Read more(\s*Read less)?\s*$", "", text)
        reviews.append(make_review(to_five(stars), pc.first_text(box, ['[data-hook="reviewTitle"]']), text,
                                   pc.first_text(box, ['[data-hook="review-date"]']),
                                   verified=bool(box.select_one('[data-hook="avp-badge"]'))))
    return reviews


def read_rating(soup, html, url, data):
    """Returns rating (out of 5), rating_count and a few customer reviews."""
    rating, count = rating_from_hidden_data(data)
    if not rating:
        rating, count = rating_from_html(soup)
    if not rating:
        rating, count = rating_from_shop_rule(soup, html, url)
    if not count:                   # a rating without any people behind it is not useful
        rating = None

    reviews = reviews_from_hidden_data(data) or reviews_from_amazon(soup)
    reviews = [review for review in reviews if review["text"]]
    return {"rating": rating, "rating_count": int(count or 0) if rating else 0,
            "positive": positive_percent(html), "reviews": reviews[:REVIEWS_PER_SHOP]}


# =====================================================================
# SHOPS: COLLECT ALL RATINGS
# =====================================================================
def add_rating(rated, product, other):
    """Save the rating of one page. For each shop we keep the one with the most ratings."""
    if not other or not (other["rating"] or other["reviews"]):
        return
    if not is_same_model(product, other["title"]):
        return
    shop = pc.shop_name(other)
    if shop not in rated or other["rating_count"] > rated[shop]["rating_count"]:
        rated[shop] = other
        pc.log(f"  {shop}: rating {rating_text(other)} added")


def add_api_ratings(rated, product, offers):
    """Use ratings from the optional APIs, for shops that did not show us one."""
    for offer in offers:
        if not offer.get("rating") or not offer.get("rating_count"):
            continue
        other = {**offer, "reviews": []}
        # Google mixes the ratings of many shops, so we do not know the real shop
        other["shop"] = ("Google Shopping" if pc.is_google_link(offer["url"])
                         or offer.get("group") == "Google Shopping" else pc.site_name(offer["url"]))
        if other["shop"] == "Google Shopping" or other["shop"] not in rated:
            add_rating(rated, product, other)


def remove_copies(rated):
    """Small shops sometimes copy ratings or reviews from Amazon. Keep only the biggest shop."""
    seen, unique = set(), []
    for item in sorted(rated.values(), key=lambda item: -item["rating_count"]):
        # Long review texts, or the same rating with the same count, are never equal by chance
        marks = {review["text"] for review in item["reviews"] if len(review["text"]) > 40}
        if item["rating_count"] >= 20:
            marks.add((item["rating"], item["rating_count"]))
        if not marks & seen:
            unique.append(item)
        seen |= marks
    return unique


def overall_rating(rated):
    """Average of all shops. A shop with more ratings counts more."""
    items = [item for item in remove_copies(rated)
             if item["rating"] and pc.shop_name(item) != "Google Shopping"]
    total = sum(item["rating_count"] for item in items)
    if not total:
        return None, 0, 0
    score = sum(item["rating"] * item["rating_count"] for item in items) / total
    return round(score, 2), total, len(items)


# =====================================================================
# MISCELLANEOUS: ARTICLES, BLOGS AND YOUTUBE
# =====================================================================
def pick_links(product, results, is_wanted):
    """Keep only results about our product. Returns {link: title}."""
    country = pc.country_of(product)
    return {result["href"].split("#")[0]: result["title"] for result in results
            if is_wanted(result["href"], result["title"], country) and is_same_model(product, result["title"])}


def search_miscellaneous(product, level):
    """Search for articles and videos at the same time, each on its own search engine.
    In the next round they swap engines, but only if there are too few results."""
    article_query = f"{model_name(product)} review verdict"
    video_query = f"{model_name(product)} review site:youtube.com"
    articles, videos, cache = {}, {}, pc.load_cache()
    engines, country = pc.SEARCH_ENGINES, pc.country_of(product).code
    max_articles = level["articles"] * 2        # find extra, because some cannot be opened

    for number in range(len(engines)):
        searches = []
        if len(articles) < max_articles:
            searches.append((engines[number], article_query))
        if len(videos) < level["videos"]:
            searches.append((engines[(number + 1) % len(engines)], video_query))
        answers = pc.run_searches(searches, cache, level["result_pages"], country)
        for (engine, query), results in zip(searches, answers):
            if query == article_query:
                articles |= pick_links(product, results, is_article_link)
            else:
                videos |= pick_links(product, results, is_video_link)

    pc.save_cache(cache)
    if len(articles) < max_articles:            # still too few, so ask the web search APIs
        results = search_apis.find_links(article_query, level["apis"], pc.log, level["use_all_apis"], country)
        articles |= pick_links(product, results, is_article_link)
    return dict(list(articles.items())[:max_articles]), dict(list(videos.items())[:level["videos"]])


def is_video_link(link, title, country):
    return pc.site_name(link) == "youtube.com" and "/watch?v=" in link


def is_article_link(link, title, country):
    """country = the record of countries.py. Its shops are not articles."""
    site = pc.site_name(link)
    if not site or "google.com/goto" in link or site in country.big_shops + country.fashion_shops or pc.is_foreign(site, country.code):
        return False
    if any("." + name in "." + site for name in SOCIAL_SITES):
        return False
    return bool(pc.words(title) & REVIEW_WORDS)


def find_first(pattern, text):
    match = re.search(pattern, text)
    return match.group(1) if match else ""


def find_text(name, html):
    """Read "name":"some text" from the hidden data of YouTube."""
    text = find_first(rf'"{name}":("(?:[^"\\]|\\.)*")', html)
    return json.loads(text, strict=False) if text else ""


def find_chapters(about, link):
    """Many videos list their parts in the text below: '4:43 Battery life'. Each link starts at its part."""
    chapters = []
    for time, title in re.findall(r"^\W*((?:\d+:)?\d?\d:\d\d)\W+(.+)$", about, re.M):
        seconds = sum(int(number) * 60 ** place for place, number in enumerate(reversed(time.split(":"))))
        chapters.append({"time": time, "title": shorten(title, 60), "url": f"{link}&t={seconds}"})
    return chapters if len(chapters) > 2 else []            # one or two times can be anything, like "10:30 AM"


def read_video(html, link, title):
    """Views and likes show how popular a video is. They are not a rating of the product."""
    soup = pc.BeautifulSoup(html, "lxml")
    about = find_text("shortDescription", html)
    lines = [line for line in about.splitlines() if len(line) > 60 and "http" not in line]      # without adverts
    seconds = int(find_first(r'"lengthSeconds":"(\d+)"', html) or 0)
    return {"url": link,
            "title": pc.first_text(soup, ['meta[property="og:title"]']) or title,
            "channel": shorten(find_text("ownerChannelName", html), 60),
            "views": int(find_first(r'"viewCount":"(\d+)"', html) or 0),
            "likes": int(find_first(r'"likeCount":"?(\d+)', html) or 0),
            "length": f"{seconds // 60}:{seconds % 60:02}" if seconds else "",
            "chapters": find_chapters(about, link), "about": shorten(lines[0], 300) if lines else ""}


def find_review_score(data):
    """Look inside JSON-LD for the score that the writer gave."""
    if isinstance(data, list):
        children = data
    elif isinstance(data, dict):
        for rating in pc.as_list(data.get("reviewRating")):
            score = to_five(rating.get("ratingValue"), rating.get("bestRating"))
            if score:
                return score
        children = data.values()
    else:
        return None
    return next((score for child in children if (score := find_review_score(child))), None)


def find_mood(text):
    """Is this verdict happy? VADER counts good and bad words: 'Positive', 'Mixed', 'Negative', or '' without a verdict."""
    if len(text.split()) < 6:
        return ""
    try:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    except ImportError:
        return ""
    points = SentimentIntensityAnalyzer().polarity_scores(text)["compound"]         # -1 = very bad, 1 = very good
    return "Positive" if points >= 0.4 else "Negative" if points <= -0.4 else "Mixed"


def read_article(html, link, title, libraries=()):
    """libraries = the ones that look for the verdict in the text. If they find none, we show the description."""
    soup = pc.BeautifulSoup(html, "lxml")
    score = None
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            score = score or find_review_score(json.loads(script.string or "", strict=False))
        except ValueError:          # broken JSON
            continue
    verdict = scrapers.read_verdict(html, libraries)
    return {"url": link, "rating": score, "mood": "" if score else find_mood(verdict),
            "title": shorten(pc.first_text(soup, ['meta[property="og:title"]', "title"]) or title, 100),
            "summary": shorten(verdict
                               or pc.first_text(soup, ['meta[property="og:description"]',
                                                       'meta[name="description"]']), 150)}


def find_miscellaneous(product, level):
    """Returns (articles, videos). price_compare.py runs this in the background."""
    try:
        article_links, video_links = search_miscellaneous(product, level)
        pages = pc.download_many_fast([*article_links, *video_links], pc.country_of(product).code)
        articles = [read_article(pages[link][0], link, title, level["libraries"]["articles"])
                    for link, title in article_links.items() if pages[link][0]]
        videos = [read_video(pages[link][0], link, title)
                  for link, title in video_links.items() if pages[link][0]]
    except Exception as error:          # a problem here must not hide the prices
        pc.log(f"Could not find articles and videos: {type(error).__name__}")
        return [], []
    return [article for article in articles if is_same_model(product, article["title"])], videos


def sort_miscellaneous(articles, videos, shops, max_articles):
    """Best first. shops = websites that already gave a shop rating. Their pages are not articles."""
    articles = [article for article in articles if pc.site_name(article["url"]) not in shops]
    articles.sort(key=lambda article: article["rating"] is None)        # with a score first
    videos.sort(key=lambda video: -video["views"])
    return articles[:max_articles], videos


# =====================================================================
# SHOW EVERYTHING
# =====================================================================
def rating_text(item):
    return f"{item['rating']:g}/5 from {item['rating_count']:,} ratings" if item["rating"] else "-"


def print_text(text):
    pc.console.print(text, markup=False, highlight=False, soft_wrap=True)


def make_table(title, columns, rows):
    table = Table(title=title, show_lines=True)
    for column in columns:
        table.add_column(column, overflow="fold")
    for row in rows:
        table.add_row(*row)
    pc.console.print(table)


def show_shop_ratings(rated, prices):
    """prices = {shop: price text}. A shop without a price is still shown."""
    items = sorted(rated.values(), key=lambda item: -item["rating_count"])
    make_table("Shop ratings", ["Website", "Rating", "Number of ratings", "Price"], [
        [pc.shop_name(item), f"{item['rating']:g}/5" if item["rating"] else "-",
         f"{item['rating_count']:,}", prices.get(pc.shop_name(item), "Not available")]
        for item in items])

    copies = len(rated) - len(remove_copies(rated))
    if copies:
        print_text(f"{copies} website(s) copied reviews from a bigger shop, so they are not counted below.")
    score, total, shops = overall_rating(rated)
    if score:
        print_text(f"OVERALL RATING: {score:g}/5 from {total:,} ratings on {shops} website(s)\n")

    for item in remove_copies(rated):
        if item["reviews"]:
            print_text(f"What customers say on {pc.shop_name(item)}:")
        for review in item["reviews"]:
            text = shorten(review["text"], 200)
            print_text(f"  - [{review['stars']:g}/5] {text}" if review["stars"] else f"  - {text}")


def show_miscellaneous(articles, videos):
    if articles:
        make_table("Miscellaneous: articles and blogs", ["Website", "Article", "Score"], [
            [pc.site_name(article["url"]), f"{article['title']}\n{article['summary']}".strip(),
             f"{article['rating']:g}/5" if article["rating"] else "No score"] for article in articles])
    if videos:
        make_table("Miscellaneous: YouTube", ["Channel", "Video", "Views", "Likes"], [
            [video["channel"], video["title"], f"{video['views']:,}", f"{video['likes']:,}"]
            for video in videos])
    pc.show_links("Review links:", [item["url"] for item in articles + videos])


def show_reviews(rated, prices, articles, videos):
    """price_compare.py calls this after the price table."""
    pc.log_step("STEP 5: Showing reviews and ratings")
    if rated:
        show_shop_ratings(rated, prices)
    else:
        print_text("No shop ratings found.")
    show_miscellaneous(articles, videos)
