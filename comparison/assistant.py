"""
What happens BEFORE a search: understand a sentence, suggest products, recognise a photo, hear a voice.
The page (views.py) and the JSON API (api.py) both use these functions. Problem = a text for the visitor.
"""

from threading import BoundedSemaphore, Lock

import price_compare as pc
from comparison import countries, discover, image_search, intent, voice

one_question = Lock()       # suggestions and photos open pages and use APIs, so one at a time
waiting = BoundedSemaphore(4)    # more people than this do not wait, so the server stays free for the searches


class Problem(Exception):
    """Something the visitor should read, in simple words."""


def ask_one(function, *question):
    if not waiting.acquire(blocking=False):
        raise Problem("Many people are asking right now. Please try again in a minute.")
    try:
        with one_question:
            return function(*question)
    finally:
        waiting.release()


def understand(text, country):
    """'cheapest iphone 16 in dubai' -> product, country, budget ... Uses no API and no internet."""
    text = " ".join(str(text or "").split())[:2000]
    if not text:
        raise Problem("Type what you are looking for.")
    return intent.understand(text, countries.get(country).code)


def suggest(text, country, level, category=""):
    """'best phone under 20000' -> 6 to 10 products to choose from. category = the gift idea that was chosen."""
    wish = understand(text, country)
    country = wish["country"] or countries.get(country).code
    if category:
        wish = discover.choose_gift(wish, category[:60])
    elif wish["category"] == "gift":
        return {"ideas": discover.gift_ideas(wish), "cards": [], "notes": wish["notes"]}
    elif wish["intent"] in ("compare", "unclear", "link"):
        raise Problem(wish["question"] or "Type a kind of product, for example: phone under 20000.")
    cards = ask_one(discover.find_candidates, wish, level if level in pc.LEVELS else "low", country, pc.show)
    if not cards:
        name = countries.get(country).name
        raise Problem(f"We found no products for this in {name}. Check the country, try a brand and model, or a higher level.")
    if not any(card["price"] for card in cards):
        wish["notes"].append(f"{countries.get(country).amazon} hides these prices, because it does not deliver these products to us. "
                             "Choose one, then we look for its price in the shops.")
    return {"ideas": [], "cards": cards, "notes": wish["notes"]}


def recognise(photo, country, level):
    """A photo -> up to 5 product names to choose from. A higher level uses more ways, see IMAGE_LEVELS in image_search.py."""
    if not photo:
        raise Problem("Choose a photo first.")
    try:
        return ask_one(image_search.identify, photo, countries.get(country).code, pc.show,
                       level if level in pc.LEVELS else "low")
    except image_search.PhotoError as error:
        raise Problem(str(error)) from None


def hear(sound, country):
    """A short WAV recording -> the words."""
    if not voice.is_ready():
        raise Problem("Voice search is not installed on this server. Please type.")
    try:
        return voice.hear(sound, countries.get(country).code)
    except voice.VoiceError as error:
        raise Problem(str(error)) from None
