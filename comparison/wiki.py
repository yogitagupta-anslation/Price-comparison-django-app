"""
Wikipedia and Wikidata: is the text on a photo the name of a known product? Free, no key. Level medium and higher.

    find("SONY WH-1000XM5 Wireless")     {"title": "Sony WH-1000XM5", "image": "https://..."} or {}
    find_barcode("4548736132566")        the same

We send only the text, never the photo. Wikimedia is free but not unlimited: if it says "too busy", we go on without it.
"""

import re

import requests

import price_compare as pc

HEADERS = {"User-Agent": "product-photo-search/1.0 (python-requests)"}       # Wikimedia wants to know which program asks
WIKIDATA, WIKIPEDIA = "https://www.wikidata.org/w/api.php", "https://en.wikipedia.org/w/api.php"
NOT_PRODUCTS = r"\b(compan(y|ies)|corporation|manufacturer|brand|song|album|film|game|village|river|people|player|given name|surname|article)\b"


def ask(address, **question):
    """The JSON answer, or {} if Wikimedia is busy or not there."""
    try:
        reply = requests.get(address, params={"format": "json", **question}, headers=HEADERS, timeout=(4, 6))
        data = reply.json() if reply.ok else {}
    except (requests.RequestException, ValueError):
        return {}
    return data if "error" not in data else {}


def is_same_name(title, text):
    """Every word of the title must be on the photo, and there must be a brand and something more: not only 'Sony'.
    With a clear model number like 'WH-1000XM5' the other words do not matter."""
    numbers = pc.get_model_numbers(title)
    if numbers and numbers <= pc.words(text) and any(len(number) >= 5 and re.search("[a-z]", number) for number in numbers):
        return True
    title_words = {word for word in pc.words(title) if word not in pc.GENERIC_WORDS}
    return len(title_words) >= 2 and title_words <= pc.words(text)


def search_wikidata(question):
    """The items that Wikidata finds: [{"title", "about", "image"}]"""
    found = ask(WIKIDATA, action="query", list="search", srsearch=question, srlimit=5).get("query", {}).get("search", [])
    if not found:
        return []
    numbers = [item["title"] for item in found]
    items = ask(WIKIDATA, action="wbgetentities", ids="|".join(numbers), props="labels|descriptions|claims", languages="en").get("entities", {})
    return [read_item(items[number]) for number in numbers if "en" in items.get(number, {}).get("labels", {})]


def read_item(item):
    """P18 = the name of a picture on Wikimedia Commons. The address gives a small version of it."""
    claims = item.get("claims", {}).get("P18", [])
    name = claims[0]["mainsnak"].get("datavalue", {}).get("value", "") if claims else ""
    return {"title": item["labels"]["en"]["value"], "about": item.get("descriptions", {}).get("en", {}).get("value", ""),
            "image": f"https://commons.wikimedia.org/wiki/Special:FilePath/{requests.utils.quote(name)}?width=300" if name else ""}


def ask_wikidata(text):
    """Every word must be there, so ask for the first 3 words of the photo, then for the first 2, then for the model number."""
    words = text.split()
    numbers = [word for word in words if len(word) >= 5 and re.search("[A-Za-z]", word) and re.search("[0-9]", word)]
    for question in dict.fromkeys([" ".join(words[:3]), " ".join(words[:2]), *numbers[:1]]):
        for item in search_wikidata(question):
            if is_same_name(item["title"], text) and not re.search(NOT_PRODUCTS, item["about"], re.I):
                return item
    return {}


def ask_wikipedia(text):
    pages = ask(WIKIPEDIA, action="query", generator="search", gsrsearch=text, gsrlimit=5, prop="pageimages|description",
                piprop="thumbnail", pithumbsize=300).get("query", {}).get("pages", {})
    for page in sorted(pages.values(), key=lambda page: page["index"]):
        if is_same_name(page["title"], text) and not re.search(NOT_PRODUCTS, page.get("description") or "", re.I):
            return {"title": page["title"][:1].upper() + page["title"][1:], "image": page.get("thumbnail", {}).get("source", "")}
    return {}


def find(text):
    return (ask_wikidata(text) or ask_wikipedia(text)) if len(text.split()) >= 2 else {}


def find_barcode(number):
    """Wikidata also knows some barcodes (P3962 = the barcode number)."""
    search = " OR ".join(f"haswbstatement:P3962={code}" for code in dict.fromkeys([number, number.zfill(13), number.zfill(14)]))
    return next(iter(search_wikidata(search)), {})
