"""
Everything that is different in every country: money, shops, and the codes that search engines and APIs want.
A new country = one new record here. India is the default.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Country:
    code: str               # "GB": the page, the API and the product dictionary use this
    name: str               # "United Kingdom"
    search_name: str        # added to every search: "sony wh-1000xm5 buy online UK"
    currency: str
    signs: tuple            # how shops of this country write their money, the longest first
    domain: str             # websites ending in this are from this country
    language: str           # for the browser
    region: str             # for the free search engines
    google: str             # "gl" of Google and most APIs
    amazon: str
    dataforseo: int         # DataForSEO's number for this country
    big_shops: tuple        # these get a search of their own
    fashion_shops: tuple    # searched instead of big_shops for clothes and shoes
    browser_first: tuple    # these often need the browser, so open them first
    first_shops: tuple      # shops to search with MechanicalSoup
    zones: tuple            # time zones, to guess the country of a visitor
    places: tuple = ()      # other names people type: "in dubai"
    list_price: str = "MRP"
    note: str = ""          # shown below the prices
    lowest_budget: int = 5  # "under 3" is not a budget
    search_words: tuple = field(default=("online shopping {country} free delivery", "site:{domain}"))


COUNTRIES = {country.code: country for country in (
    Country("IN", "India", "India", "INR", ("₹", "Rs.", "Rs", "INR"), "in", "en-IN", "in-en", "in", "amazon.in", 2356,
            ("amazon.in", "flipkart.com", "croma.com", "reliancedigital.in", "vijaysales.com",
             "tatacliq.com", "jiomart.com", "poorvika.com", "sangeethamobiles.com"),
            ("myntra.com", "ajio.com", "amazon.in", "flipkart.com", "snapdeal.com", "tatacliq.com",
             "shoppersstop.com", "nykaafashion.com"),
            ("amazon.in", "tatacliq.com", "flipkart.com"),
            ("flipkart.com", "imagineonline.store", "iplanet.one", "maplestore.in", "aptronixindia.com",
             "bajajelectronics.com", "ubuy.co.in", "headphonezone.in"),
            ("Asia/Kolkata", "Asia/Calcutta"),
            ("india", "delhi", "mumbai", "bangalore", "bengaluru", "hyderabad", "chennai", "kolkata", "pune", "noida", "gurgaon"),
            lowest_budget=100, search_words=("online shopping {country} EMI free delivery", "site:{domain}")),
    Country("US", "United States", "USA", "USD", ("US$", "USD", "$"), "us", "en-US", "us-en", "us", "amazon.com", 2840,
            ("amazon.com", "walmart.com", "bestbuy.com", "target.com", "newegg.com", "bhphotovideo.com", "costco.com"),
            ("amazon.com", "nordstrom.com", "macys.com", "zappos.com", "kohls.com", "walmart.com", "target.com"),
            ("amazon.com", "walmart.com", "bestbuy.com"),
            ("newegg.com", "bhphotovideo.com", "adorama.com"),
            ("America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "America/Phoenix",
             "America/Detroit", "America/Anchorage", "Pacific/Honolulu"),
            ("usa", "us", "united states", "america", "new york", "california", "texas", "chicago"),
            "List price", "Prices in the USA are usually shown before sales tax.",
            search_words=("online shopping {country} free shipping", "{country} best price today")),       # "site:us" finds almost nothing
    Country("GB", "United Kingdom", "UK", "GBP", ("£", "GBP"), "uk", "en-GB", "uk-en", "gb", "amazon.co.uk", 2826,
            ("amazon.co.uk", "currys.co.uk", "argos.co.uk", "johnlewis.com", "very.co.uk", "ao.com", "richersounds.com"),
            ("amazon.co.uk", "next.co.uk", "asos.com", "johnlewis.com", "very.co.uk", "marksandspencer.com"),
            ("amazon.co.uk", "currys.co.uk", "argos.co.uk"),
            ("richersounds.com", "box.co.uk", "scan.co.uk"),
            ("Europe/London", "Europe/Belfast"),
            ("uk", "united kingdom", "england", "britain", "london", "manchester", "birmingham", "scotland"), "RRP"),
    Country("AE", "United Arab Emirates", "UAE", "AED", ("AED", "Dhs.", "Dhs", "د.إ"), "ae", "en-AE", "xa-en", "ae", "amazon.ae", 2784,
            ("amazon.ae", "noon.com", "sharafdg.com", "jumbo.ae", "carrefouruae.com", "emaxme.com"),
            ("amazon.ae", "noon.com", "namshi.com", "6thstreet.com", "ounass.ae"),
            ("amazon.ae", "noon.com", "sharafdg.com"),
            ("sharafdg.com", "jumbo.ae"),
            ("Asia/Dubai",),
            ("uae", "united arab emirates", "emirates", "dubai", "abu dhabi", "sharjah"), "List price"),
)}
DEFAULT = "IN"
SIGNS = {"INR": "₹", "USD": "$", "GBP": "£", "AED": "AED ", "EUR": "€", "CAD": "CA$", "AUD": "A$", "SGD": "S$"}

# Money signs that mean the same everywhere. A single "$" depends on the country, see read_currency
CLEAR_SIGNS = (("₹", "INR"), ("Rs", "INR"), ("INR", "INR"), ("US$", "USD"), ("USD", "USD"), ("CA$", "CAD"), ("C$", "CAD"), ("CAD", "CAD"),
               ("A$", "AUD"), ("AU$", "AUD"), ("AUD", "AUD"), ("S$", "SGD"), ("SGD", "SGD"), ("£", "GBP"), ("GBP", "GBP"),
               ("AED", "AED"), ("Dhs", "AED"), ("د.إ", "AED"), ("€", "EUR"), ("EUR", "EUR"))


def get(code):
    """The record of a country. Anything unknown gives India."""
    return COUNTRIES.get(str(code or "").upper(), COUNTRIES[DEFAULT])


def read_currency(text, country=DEFAULT):
    """'₹69,900' -> 'INR'. '$999' -> 'USD'. No sign gives ''. country = where we search now."""
    text = str(text or "")
    for sign, currency in CLEAR_SIGNS:
        if sign in text:
            return currency
    other = re.search(r"\b([A-Z]{2})\$", text)
    if other and other[1] != "US":
        return other[1] + "D"               # HK$ -> HKD, NZ$ -> NZD: not our dollar
    if "$" in text:
        own = get(country).currency
        return own if own.endswith("D") and own != "AED" else "USD"
    return ""


SELL_EVERYWHERE = {"asos.com", "newegg.com", "marksandspencer.com"}       # the currency on their page decides


def other_country_shops(code):
    """Shops that sell only in another country, like flipkart.com when you search in the USA. Their .com does not tell it."""
    mine, others = get(code), [country for country in COUNTRIES.values() if country.code != get(code).code]
    own = {*mine.big_shops, *mine.fashion_shops, *mine.first_shops}
    return {shop for country in others for shop in (*country.big_shops, *country.fashion_shops, *country.first_shops)} - own - SELL_EVERYWHERE


def money(amount, currency):
    """(164900, 'INR') -> '₹1,64,900'   (1299, 'USD') -> '$1,299'"""
    if not amount:
        return ""
    whole, cents = f"{amount:.2f}".split(".")
    pattern = r"(?<=\d)(?=(\d\d)*\d{3}$)" if currency == "INR" else r"(?<=\d)(?=(\d{3})+$)"      # Indian commas, or normal ones
    whole = re.sub(pattern, ",", whole)
    text = whole if cents == "00" else f"{whole}.{cents}"
    return f"{SIGNS[currency]}{text}" if currency in SIGNS else f"{currency} {text}".strip()
