"""
Understands what you typed: a product name, or a wish like "phone with good camera under 20k by friday".

No AI and no internet, only word lists and patterns. understand() at the bottom does everything:
    1. It cuts the parts it knows out of your text: place, date, budget, "reviews of" ...
    2. What is left is the product, or the kind of product (category).
A text without a clear cue is a product name, and is returned unchanged.

Try it:   python -m comparison.intent "gift for mom under 2k by friday"
Test it:  python test_intent.py
"""

import re
import sys
from datetime import date

import dateparser
from rapidfuzz import fuzz, process

from comparison import countries, languages

# =====================================================================
# WORD LISTS
# =====================================================================
# name of the category: all words for it. The plural is found too, so do not write it here.
CATEGORIES = {
    "phone": "phone, smartphone, smart phone, mobile, mobile phone, cell phone, cellphone",
    "laptop": "laptop, notebook computer, chromebook, ultrabook", "tablet": "tablet", "computer": "computer, desktop, pc",
    "monitor": "monitor", "printer": "printer", "router": "router", "keyboard": "keyboard", "mouse": "mouse",
    "tv": "tv, television, smart tv", "camera": "camera, dslr", "projector": "projector", "drone": "drone",
    "headphones": "headphone, headset", "earbuds": "earbud, earphone, tws, neckband", "speaker": "speaker, bluetooth speaker",
    "soundbar": "soundbar, sound bar, home theater, home theatre", "smartwatch": "smartwatch, smart watch, fitness band, fitness tracker",
    "watch": "watch, wristwatch", "power bank": "power bank, powerbank", "charger": "charger, adapter", "cable": "cable",
    "case": "case, cover, phone case, phone cover", "hard disk": "hard disk, hard drive, ssd, pendrive, pen drive, memory card",
    "console": "gaming console, game console", "refrigerator": "refrigerator, fridge", "washing machine": "washing machine, washer",
    "ac": "ac, air conditioner", "cooler": "air cooler, cooler", "fan": "fan, ceiling fan", "heater": "heater, geyser, water heater",
    "microwave": "microwave, oven, otg", "air fryer": "air fryer, airfryer", "mixer": "mixer, mixer grinder, blender, juicer, grinder",
    "kettle": "kettle", "cooker": "cooker, pressure cooker", "cooktop": "induction, cooktop, gas stove", "toaster": "toaster",
    "coffee machine": "coffee machine, coffee maker", "water purifier": "water purifier, ro purifier", "air purifier": "air purifier",
    "vacuum cleaner": "vacuum cleaner, vacuum, robot vacuum", "iron": "steam iron", "trimmer": "trimmer, shaver, beard trimmer",
    "hair dryer": "hair dryer, hair straightener", "shoes": "shoe, sneaker, running shoe, footwear, boot, sandal, slipper, heel",
    "shirt": "shirt, t shirt, t-shirt, tshirt, tee, polo", "jeans": "jeans, trouser, pants, jogger, legging, shorts",
    "dress": "dress, gown, skirt, top for women", "kurta": "kurta, kurti", "saree": "saree, sari, lehenga",
    "jacket": "jacket, hoodie, sweater, sweatshirt, coat, blazer", "suit": "suit", "socks": "sock", "belt": "belt", "wallet": "wallet",
    "backpack": "backpack, school bag, laptop bag", "bag": "bag, handbag, purse, tote", "suitcase": "suitcase, trolley bag, luggage",
    "sunglasses": "sunglass, sunglasses", "perfume": "perfume, fragrance, deodorant", "jewellery": "jewellery, jewelry, necklace, earring, bracelet",
    "makeup": "lipstick, makeup kit, foundation", "skin care": "face wash, moisturizer, moisturiser, sunscreen, face serum",
    "shampoo": "shampoo", "chair": "chair, office chair, gaming chair", "table": "table, desk, study table", "sofa": "sofa, couch",
    "mattress": "mattress", "bed": "bed", "pillow": "pillow", "bedsheet": "bedsheet, bed sheet", "curtain": "curtain", "lamp": "lamp",
    "shoe rack": "shoe rack", "bottle": "bottle, water bottle", "lunch box": "lunch box, tiffin", "toy": "toy", "book": "book",
    "bicycle": "bicycle, cycle, bike", "helmet": "helmet", "treadmill": "treadmill", "dumbbells": "dumbbell", "yoga mat": "yoga mat",
    "cricket bat": "cricket bat", "football": "football", "guitar": "guitar", "pram": "pram, stroller",
}
# These names already say the brand. They count as a category only next to another cue: "iphone under 50k"
FAMILIES = {"iphone": ("phone", "Apple"), "macbook": ("laptop", "Apple"), "ipad": ("tablet", "Apple"), "airpods": ("earbuds", "Apple"),
            "galaxy": ("phone", "Samsung"), "thinkpad": ("laptop", "Lenovo"), "redmi": ("phone", "Redmi"), "pixel": ("phone", "Google")}
BRANDS = (
    "Apple, Samsung, OnePlus, One Plus, Xiaomi, Redmi, Realme, Oppo, Vivo, iQOO, Motorola, Nokia, Nothing, Google, Poco, Honor, Huawei, "
    "Sony, LG, Panasonic, Philips, Bose, JBL, boAt, Noise, Sennheiser, Skullcandy, Marshall, Dell, HP, Lenovo, Asus, Acer, MSI, Microsoft, "
    "Logitech, Canon, Nikon, Fujifilm, GoPro, DJI, Epson, TP-Link, SanDisk, Seagate, Anker, Fitbit, Garmin, Fossil, Casio, Titan, Fastrack, "
    "Timex, TCL, Hisense, Toshiba, Whirlpool, Haier, Godrej, Bosch, IFB, Voltas, Daikin, Hitachi, Havells, Bajaj, Prestige, Usha, Kent, Dyson, "
    "Ninja, Braun, Nike, Adidas, Puma, Reebok, Asics, Skechers, Under Armour, New Balance, Crocs, Bata, Woodland, Levis, Zara, H&M, "
    "Allen Solly, Wildcraft, Safari, American Tourister, Samsonite, Ray-Ban, Lego, Milton, Nivea, Lakme, Maybelline, Ikea").split(", ")
CATEGORY_WORDS = {word: name for name, line in CATEGORIES.items() for word in line.split(", ")}
BRAND_NAMES = {brand.lower(): brand for brand in BRANDS} | {"one plus": "OnePlus", "h and m": "H&M", "levi's": "Levis"}
SPELLINGS = {word for name in [*CATEGORY_WORDS, *BRAND_NAMES, *FAMILIES] for word in name.split() if len(word) >= 5}     # to repair typos
REAL_WORDS = {"charge", "tables", "theatre", "lense", "times", "plants", "paints", "mousse", "swatch", "stable", "clover", "kettler"}        # these look like a typo, but are not

LONGEST_WISH = 300          # a longer text is not a wish. It is a full title from a shop
VERSIONS = {"pro", "max", "plus", "ultra", "mini", "lite", "fe", "air", "se", "fold", "flip"}
COLOURS = {"black", "white", "blue", "red", "green", "yellow", "pink", "purple", "grey", "gray", "silver", "gold", "orange", "brown", "beige"}
UNITS = (r"(?:gb|tb|mb|mah|wh|mp|megapixels?|kw|w|watts?|v|volts?|inch(?:es)?|cm|mm|km|ft|feet|hz|khz|ghz|fps|nits|ml|l|lit(?:er|re)s?|kg|kgs|"
         r"g|gms?|grams?|lbs|oz|tons?|tonnes?|cc|gsm|rpm|db|days?|weeks?|months?|years?|yrs?|hours?|hrs?|minutes?|mins?|pages|pieces?|pcs|"
         r"pack(?! of)|people|persons?|seater|stars?|pixels?|percent|degrees?|steps|sheets|lumens)")
OTHER_PLACES = ("france|germany|canada|australia|singapore|japan|china|italy|spain|nepal|pakistan|bangladesh|sri lanka|saudi arabia|saudi|qatar|"
                "kuwait|oman|bahrain|netherlands|ireland|sweden|switzerland|europe|russia|brazil|mexico|malaysia|thailand|indonesia|hong kong|"
                "south africa|new zealand|turkey|korea|south korea|vietnam|philippines|egypt|nigeria|kenya")

# =====================================================================
# PATTERNS
# =====================================================================
SMALL_NUMBERS = {word: number for number, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
SMALL_NUMBERS |= {word: 10 * number for number, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SMALL_NUMBERS |= {"ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "das": 10, "pandrah": 15, "bees": 20, "pachas": 50}
TIMES = {"hundred": 100, "k": 1000, "thousand": 1000, "hazar": 1000, "hazaar": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000,
         "lacs": 100000, "crore": 10000000, "crores": 10000000, "cr": 10000000}

# The "+" after a repeat (like ++ or ?+) means: never give a digit back. So '5000 mah' can not become the price 500
NUMBER_WORD = "(?:" + "|".join([*SMALL_NUMBERS, *(word for word in TIMES if len(word) > 2)]) + ")"
NUMBER = rf"(?:\d++(?:,\d++)*+(?:\.\d++)?+(?:\s?(?:{'|'.join(sorted(TIMES, key=len, reverse=True))})\b)?+|{NUMBER_WORD}\b(?:[\s-]{NUMBER_WORD}\b)*+)"
SIGN = r"(?:₹|rs\b\.?|inr\b|us\$|usd\b|\$|£|gbp\b|aed\b|dhs?\b\.?)"
SIGN_AFTER = r"(?:\s?(?:rupees?|rs|inr|dollars?|usd|bucks|pounds?|quid|gbp|aed|dirhams?|dhs)\b|\s?/-|\s?[₹$£])"
AMOUNT = rf"(?:{SIGN}\s?)?+{NUMBER}{SIGN_AFTER}?+(?!\s?-?{UNITS}\b)(?![\w%\"”]|[.,]\d)"
FIRST_AMOUNT = rf"(?:{SIGN}\s?)?+{NUMBER}{SIGN_AFTER}?+"       # the first one of '40-60k'

MAX_CUES = (r"under|below|up\s?to|within|(?:less|lesser|lower|cheaper|not more|no more) than|at most|max(?:imum)?(?: price| budget)?(?: of)?|"
            r"(?:my |in |on )?(?:a )?budget(?: of| is|:)?|<")
MIN_CUES = r"above|over|(?:more|greater|higher) than|at least|min(?:imum)?(?: price)?(?: of)?|starting (?:from|at)|>"
AFTER_MAX = r"or (?:less|below|under)|max(?:imum)?|budget|ke andar|ke under|ke niche|ke neeche|se kam|se niche|tak"
AFTER_MIN = r"or (?:more|above)|and above|se zyada|se jyada|se upar|ke upar"
RANGE = re.compile(rf"(?<![\w.-])(?P<cue>between|from|(?:price )?range(?: of)?|budget(?: of)?)?\s*(?P<low>{FIRST_AMOUNT})\s*(?:-|–|to|and|se)"
                   rf"\s*(?P<high>{AMOUNT})(?:\s+(?:ke beech|tak)\b)?", re.I)
AROUND = re.compile(rf"(?<!\w)(?:around|about|approx(?:imately)?|roughly|near(?:ly)?|~)\s*(?P<amount>{AMOUNT})", re.I)
MAXIMUM = re.compile(rf"(?<!\w)(?:for )?(?P<cue>{MAX_CUES})\s*(?P<amount>{AMOUNT})|(?<![\w.-])(?P<amount2>{AMOUNT})\s*(?:{AFTER_MAX})\b", re.I)
MINIMUM = re.compile(rf"(?<!\w)(?:for )?(?P<cue>{MIN_CUES})\s*(?P<amount>{AMOUNT})|(?<![\w.-])(?P<amount2>{AMOUNT})\s*(?:{AFTER_MIN})\b", re.I)

MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*"
DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
DATE = (rf"(?:day after tomorrow|tomorrow|today|tonight|(?:(?:this|next|coming) )?(?:{DAY}|weekend)|christmas|new year(?:'?s)?(?: eve)?|"
        r"valentine'?s?(?: day)?|"
        rf"\d{{1,2}}(?:st|nd|rd|th)?(?: of)? {MONTH}(?:,? \d{{4}})?|"
        rf"{MONTH} \d{{1,2}}(?:st|nd|rd|th)?(?:,? \d{{4}})?|\d{{1,2}}[/-]\d{{1,2}}(?:[/-]\d{{2,4}})?)")
BY_DATE = re.compile(rf"\b(?:(?:i )?(?:need|want|get|arriv\w+|deliver\w*)(?: it| them)? )?"
                     r"(?:(?:by|before|until|till|delivery|deliver(?:ed)?)(?: on)? "
                     rf"(?P<date>{DATE})"
                     r"|(?:with)?in (?P<days>\d{1,2} (?:days?|weeks?)))(?!\w)", re.I)
SPECIAL_DAYS = {"christmas": "25 december", "new year eve": "31 december", "new year": "1 january", "valentine": "14 february", "weekend": "saturday"}

KNOWN_PLACES = {place: country.code for country in countries.COUNTRIES.values()
                for place in (country.name.lower(), country.search_name.lower(), *country.places)}
PLACE_NAMES = "|".join(sorted(KNOWN_PLACES, key=len, reverse=True))
IN_PLACE = re.compile(rf"(?<!made )(?<!\w)in (?:the )?(?:(?P<known>{PLACE_NAMES})|(?P<other>{OTHER_PLACES}))(?!\w)(?! (?:size|\d))", re.I)

PRICE_OR_REVIEW = (r"(?:(?:customer|user) )?(?:prices?|reviews?|ratings?)(?:\s*(?:,|and|&|or)\s*(?:prices?|reviews?|ratings?))*")
ASK_START = re.compile(rf"^(?:(?:show|get|check|see|read|give|find|what is|what's|whats|what are)(?: me)? )?(?:the )?(?P<what>{PRICE_OR_REVIEW})\s+(?P<of>(?:of|for|on)\s+(?:the )?)?", re.I)
ASK_END = re.compile(rf"(?<!fisher)(?<!star)(?<!\w)[\s-]+(?P<what>{PRICE_OR_REVIEW})$|(?<=\w)(?<!fisher)(?<!star)"
                     rf"\s+(?P<what2>{PRICE_OR_REVIEW})$", re.I)
SORT_PRICE = re.compile(r"\b(?:(?:at|for|with) )?(?:the )?(?:sabse )?(?:(?:cheapest|sasta|sasti|saste)(?: prices?)?|"
                        r"(?:lowest|best|least)[ -]?(?:prices?|priced|rate))\b(?: (?:of|for)\b)?", re.I)
SORT_RATING = re.compile(r"\b(?:with |having )?(?:good|best|high|highest|highly|top|great|better)"
                         r"[ -](?:reviews?|ratings?|rated)\b", re.I)
VERSUS = re.compile(r"\s+(?:vs\.?|versus|v/s)\s+", re.I)
VERSUS_NAMES = re.compile(r"plants vs\.? zombies|alien vs\.? predator|godzilla vs\.? kong|batman vs\.? superman", re.I)
COMPARE = re.compile(r"^(?:please )?(?:compare|(?:what is |what's )?(?:the )?difference between|which is better[,:]?)\s+(?:between )?", re.I)

POLITE = re.compile(r"^(?:(?:hi|hello|hey|please|pls|can you|could you|i am|i'm|im|mujhe|ek|"
                    r"(?:i|we)(?= (?:want|need|would)))[\s,]+)*"
                    r"(?:(?:want|need|wants|would like|looking for|look for|searching for|search for|search|"
                    r"show|find|get|buy|give|to buy)\s+)*(?:me\s+)?(?:(?:a|an|the|some|ek)\s+)?", re.I)
WANT = re.compile(r"^(?:(?:hi|hello|hey|please)\W+)*(?:(?:i|we) (?:want|need|would like)|(?:i am |i'm |im )?looking for|show me|mujhe)\b", re.I)
START = re.compile(r"^(?P<word>best|good|top(?: \d{1,2})?|suggest|recommend|which|what'?s?|cheap|affordable|budget(?: friendly)?|acch?a|acch?i)\s+(?:is the best |are the best |is best )?"
                   r"(?:me\s+)?(?:(?:a|an|the|some)\s+)?(?:(?:best|good|top|nice|cheap)\s+)?", re.I)
BOOK_NAMES = re.compile(r"^(?:around the world in|learn .+ in \d+ days|born in the usa|once upon a time in|the price of salt|harvard business review|"
                        r"the paris review|(?:over|under) \d+ (?:recipes|calories)|union budget)\b", re.I)
START_NAMES = re.compile(r"^(?:best (?:buy|time|of|western|friends?|man|sellers?|mom|dad|choice)|good (?:american|omens|vibes|hair day|knight|day|earth|girl|night|life|guy|luck)|"
                         r"top (?:gun|ramen|load|loading|gear|coat|handle|shelf|shop|paw)|cheap monday|what'?s happening|budget (?:planner|book|binder)|what if)\b", re.I)
GIFT = re.compile(r"\b(?:gifts?|presents?)\b(?! (?:card|voucher|wrap|wrapping|box|boxes|bag|paper|set|hamper|basket|tag))(?: (?:ideas?|items?))?", re.I)

GOOD = "good|best|great|better|nice|excellent|amazing|long|accha|acchi"
PARTS = (r"camera|battery(?: life| backup)?|display|screen|sound(?: quality)?(?! ?(?:bar|box|card))|bass|performance|processor|mic|picture(?: quality)?|"
         r"build quality|quality|cooling|speakers|graphics|zoom|keyboard|comfort|grip|cushioning")
GOOD_PART = rf"(?:(?:a|very|really)\s+)*(?:{GOOD})\s+(?:{PARTS})\b(?:(?:\s*,\s*|\s+and\s+)(?:{PARTS})\b)*"
FEATURES = re.compile(rf"\b(?:{GOOD_PART}|(?:big|large|fast|strong|high|powerful|bright|clear|deep)\s+(?:{PARTS})\b|"
                      r"(?:active )?noise cancell?(?:ing|ation)\b|waterproof\b|water resistant\b|light ?weight\b|fast charging\b|wireless charging\b|"
                      r"for (?:gaming|students?|college|school|office(?: work| use)?|work|travel(?:ling|ing)?|gym|"
                      r"running|programming|coding|editing|video editing|home use|daily use)\b)", re.I)
CLEAR_FEATURE = re.compile(rf"\b{GOOD_PART}", re.I)             # only these make a plain text a wish
NOT_MODELS = re.compile(rf"\d+(?:\.\d+)?(?:\s*(?:-|to)\s*\d+(?:\.\d+)?)?\s*-?{UNITS}\b|\b[45]g\b|\b[2458]k\b|\b\d in \d\b|\b(?:size|waist|pack of|set of) \d+|\bi[3579]\b|"
                        r"\bryzen \d\b|\brtx \d+|\bgtx \d+|\bcore ultra \d|\bgen \d|\d+(?:st|nd|rd|th) gen|\b3d\b|\bm\.?2\b", re.I)
FILLERS = re.compile(r"\b(?:chahiye|dikhao|batao|mujhe|sabse|wala|wali|wale|ka|ki|ke)\b", re.I)
LOOSE_ENDS = r"with|having|and|but|or|for|of|in|at|by|is|a|an|the|price|priced|cost|costing|please|pls|that is|within|my|it|best|buy"


# =====================================================================
# SMALL HELPERS
# =====================================================================
def tidy(text):
    """'  phone  with ' -> 'phone': one space between words, and no loose words at the end."""
    text = " ".join(text.split()).strip(" ,.;:?!-")
    shorter = re.sub(rf"(?:^|\s+)(?:{LOOSE_ENDS})$|^(?:with|having|and|or|for|of|is)\s+", "", text, flags=re.I)
    return tidy(shorter) if shorter != text else text


def cut(match, text):
    """Take the found part out of the text."""
    return " ".join(f"{text[:match.start()]} {text[match.end():]}".split())


def get_link(text):
    """'look https://amzn.in/x' -> 'https://amzn.in/x'   A text that is only a link stays as it is."""
    if re.match(r"(https?://\S+|[\w-]+(\.[\w-]+)+/\S*)$", text.strip(), re.I):
        return text
    link = re.search(r"https?://\S+", text, re.I)
    return link.group() if link else ""


def find_category(text):
    """'gaming laptop for work' -> 'laptop'. The last one before 'with' or 'for' counts: 'camera phone' is a phone."""
    main_part = re.split(r"\s(?:with|for|having)\s", text.lower())[0]
    best = (False, 0, 0, "")
    for word, name in [*CATEGORY_WORDS.items(), *((word, family[0]) for word, family in FAMILIES.items())]:
        for match in re.finditer(rf"(?<![\w-]){re.escape(word)}(?:s|es)?(?![\w-])", main_part):
            best = max(best, (name != "hard disk", match.end(), len(word), name))         # 'laptop 512gb ssd' is a laptop
    return best[3]


def is_only_category(text):
    """True for 'laptop' and 'washing machines'."""
    text = text.lower()
    return any(name in CATEGORY_WORDS for name in (text, text.removesuffix("s"), text.removesuffix("es")))


def find_brand(text):
    """'samsung phone' -> 'Samsung', 'iphone' -> 'Apple'. Two brands, like 'nike or adidas shoes', give ''."""
    text = FEATURES.sub(" ", text.lower())                                      # 'noise cancelling' is not the brand Noise
    names = {**BRAND_NAMES, **{word: brand for word, (_, brand) in FAMILIES.items()}}
    found = {brand for word, brand in names.items() if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text)}
    return found.pop() if len(found) == 1 else ""


def has_model(text):
    """True for 'iphone 16' and 'wh-1000xm5', but not for '5g phone' or '8gb ram laptop'."""
    return bool(re.search(r"\d", NOT_MODELS.sub(" ", text)))


def repair_typos(text):
    """'samsng phone' -> 'samsung phone'. Only for wishes, never for a product name."""
    def repair(match):
        word = match.group().lower()
        if len(word) < 5 or word in REAL_WORDS or word.removesuffix("s") in SPELLINGS or word in SPELLINGS:
            return match.group()
        found = process.extractOne(word, SPELLINGS, scorer=fuzz.ratio, score_cutoff=88)
        return found[0] if found else match.group()
    return re.sub(r"(?<![\w-])[a-z]+(?![\w-])", repair, text, flags=re.I)


# =====================================================================
# MONEY
# =====================================================================
def words_to_number(words):
    """'twenty five thousand' -> 25000"""
    total, part = 0, 0
    for word in re.split(r"[\s-]+", words):
        if word in SMALL_NUMBERS:
            part += SMALL_NUMBERS[word]
        elif word == "hundred":
            part = (part or 1) * 100
        else:
            total, part = total + (part or 1) * TIMES[word], 0
    return total + part


def read_amount(text):
    """'₹20k' -> (20000, 'INR', 1000)   '1.5 lakh' -> (150000, '', 100000)   The last one is the multiplier."""
    text = text.lower()
    currency = next((name for signs, name in ((r"₹|(?<![a-z])rs|inr|rupee", "INR"), (r"\$|usd|dollar", "USD"), ("£|gbp|pound|quid", "GBP"),
                                              ("aed|dh|dirham", "AED")) if re.search(signs, text)), "")
    digits = re.search(r"(\d[\d,]*(?:\.\d+)?)\s?([a-z]*)", text)
    if digits:
        times = TIMES.get(digits.group(2), 1)
        amount = float(digits.group(1).replace(",", "")) * times
    else:
        amount, times = words_to_number(re.search(rf"{NUMBER_WORD}(?:[\s-]{NUMBER_WORD})*", text).group()), 1000
    amount = round(amount, 2)
    return int(amount) if amount == int(amount) else amount, currency, times


def cut_range(text, wish, lowest):
    """'phone 40-60k' -> 'phone', with min_price 40000 and max_price 60000"""
    for match in RANGE.finditer(text):
        low, currency, times = read_amount(match["low"])
        high, high_currency, high_times = read_amount(match["high"])
        if times == 1 and high_times > 1 and low < high / high_times:       # '40-60k'
            low, times = low * high_times, high_times
        currency = currency or high_currency
        is_and = re.search(r"\sand\s", match.group(), re.I)
        if low < lowest or high <= low or is_and and not (match["cue"] or "ke beech" in match.group().lower()):
            continue
        if not (match["cue"] or currency or times > 1):                     # only two numbers: is it really a price?
            years = 1990 <= low and high <= 2040
            if years or high < 100 or "lens" in text.lower() or high < 1000 and not find_category(text):
                continue
        wish.update(min_price=low, max_price=high, currency=currency)
        return cut(match, text)
    return text


def cut_limit(text, wish, lowest, pattern, name):
    """'phone under 20k' -> 'phone', with max_price 20000. name = min_price or max_price."""
    for match in pattern.finditer(text):
        amount, currency, times = read_amount(match["amount"] or match["amount2"])
        cue, before = (match["cue"] or "").lower(), text[:match.start()].lower().split()[-1:]
        is_plain = not currency and times == 1
        if amount < lowest or cue in ("over", "min") and is_plain and amount < 100:
            continue
        if re.match(r"max$", cue) and is_plain and (amount < 1000 or before in (["pro"], ["air"])):     # iphone 16 pro max 256
            continue
        if match["amount2"] and (amount in (360, 4000, 8000) or is_plain and amount < 100) and re.search(r"max$", match.group(), re.I):         # fire tv stick 4k max
            continue
        wish.update({name: amount, "currency": wish["currency"] or currency})
        return cut(match, text)
    return text


def cut_around(text, wish, lowest):
    """'phone around 20k' -> 'phone', from 16000 to 24000"""
    match = AROUND.search(text)
    amount, currency, _ = read_amount(match["amount"]) if match else (0, "", 1)
    if amount < lowest:
        return text
    wish.update(min_price=round(amount * 0.8), max_price=round(amount * 1.2), currency=currency)
    return cut(match, text)


def cut_budget(text, wish, lowest):
    rest = cut_range(text, wish, lowest)
    if rest == text:
        rest = cut_around(text, wish, lowest)
    if rest == text:
        rest = cut_limit(text, wish, lowest, MAXIMUM, "max_price")
        rest = cut_limit(rest, wish, lowest, MINIMUM, "min_price")
    return rest


def is_only_amount(text, wish, lowest):
    """'1.5 lakh': a budget, but for what?"""
    if not re.fullmatch(AMOUNT, text, re.I) or not re.search(r"\d|hundred|thousand|lakh|lac|crore", text, re.I):
        return False
    amount, currency, _ = read_amount(text)
    if amount < lowest:
        return False
    wish.update(max_price=amount, currency=currency)
    return True


# =====================================================================
# THE OTHER PARTS: each one cuts its words out and writes what it found into the wish
# =====================================================================
def cut_place(text, wish):
    """'iphone 16 in dubai' -> 'iphone 16', with country AE"""
    match = IN_PLACE.search(text)
    if not match:
        return text
    if match["known"]:
        wish["country"] = KNOWN_PLACES[match["known"].lower()]
    else:
        names = ", ".join(country.name for country in countries.COUNTRIES.values())
        wish["notes"].append(f"We cannot search in {match['other'].title()} yet. You can choose: {names}.")
    return cut(match, text)


def read_date(words, country):
    """'friday' -> '2027-01-01', always in the future. None = not a date."""
    words = re.sub(r"^(?:this|next|coming) |\bof ", "", words.lower())
    words = next((day for name, day in SPECIAL_DAYS.items() if words.replace("'s", "").startswith(name)), words)
    words = {"day after tomorrow": "in 2 days", "tonight": "today"}.get(words, words)
    order = "MDY" if country.code == "US" else "DMY"
    found = dateparser.parse(words, languages=["en"], settings={"PREFER_DATES_FROM": "future", "DATE_ORDER": order})
    return found.date().isoformat() if found and found.date() >= date.today() else None


def cut_date(text, wish, country):
    """'gift by friday' -> 'gift'"""
    match = BY_DATE.search(text)
    day = read_date(match["date"] or f"in {match['days']}", country) if match else None
    if not day:
        return text
    wish["date"] = day
    code = "PIN code" if country.code == "IN" else "address"
    wish["notes"].append(f"Delivery date depends on your {code}. Check it on the shop page.")
    return cut(match, text)


def cut_sort(text, wish):
    """'cheapest iphone 16' -> 'iphone 16'"""
    for name, pattern in (("rating", SORT_RATING), ("price", SORT_PRICE)):
        match = pattern.search(text)
        if match:
            wish["sort"] = name
            text = cut(match, text)
    return text


def cut_choice(text, wish):
    """'reviews of iphone 16' -> 'iphone 16', with choice 2. 'price of ...' gives 1, 'price and reviews of ...' gives 3."""
    match = ASK_START.search(text)
    if match and not match["of"] and ("price" in match["what"].lower() or not has_model(text)):     # 'price tag gun' is a product
        match = None
    match = match or ASK_END.search(text)
    if not match:
        return text
    what = (match["what"] or match["what2"]).lower()
    has_price, has_review = "price" in what, bool(re.search("review|rating", what))
    wish["choice"] = "3" if has_price and has_review else "1" if has_price else "2"
    return cut(match, text)


def is_clear_feature(text):
    """'phone with good camera' is a wish, also without a budget. 'good camera' is not: there the camera is the product."""
    match = CLEAR_FEATURE.search(text)
    return bool(match and find_category(tidy(cut(match, text))) and not has_model(text))


def cut_features(text, wish):
    """'phone with good camera' -> 'phone', with features ['good camera']"""
    category = find_category(text)
    for feature in [match.group() for match in FEATURES.finditer(text)]:
        shorter = tidy(re.sub(rf"(?:\b(?:with|having|and|a)\s+)*{re.escape(feature)}", " ", text, count=1))
        if shorter and (find_category(shorter) or not category):            # 'good camera under 30k': the camera is the product
            wish["features"].append(re.sub(r"^(?:(?:a|very|really)\s+)+", "", feature.lower()))
            text = shorter
    return text


def add_feature_note(wish):
    tested = [part for part in ("camera", "battery", "display", "screen", "sound", "performance") if part in " ".join(wish["features"])]
    if wish["features"]:
        what = "the " + " and the ".join(tested) if tested else "this"
        wish["notes"].append(f"Matched by search and ratings, we cannot test {what}.")


# =====================================================================
# COMPARE
# =====================================================================
def kind_of(word):
    """'512gb' -> 'size', 'black' -> 'colour', 'pro' -> 'version', all other words ''"""
    if re.fullmatch(rf"[\d.]+{UNITS}", word):
        return "size"
    return "colour" if word in COLOURS else "version" if word in VERSIONS else ""


def borrow_name(first, other):
    """('iphone 16 pro 1tb', '512gb') -> 'iphone 16 pro 512gb'   ('iphone 16', '15') -> 'iphone 15'"""
    join = re.compile(rf"(\d)\s+(?={UNITS}\b)", re.I)
    first_words, words = join.sub(r"\1", first).split(), join.sub(r"\1", other).split()
    kinds = {kind_of(word.lower()) for word in words}
    if "" not in kinds:
        return " ".join([word for word in first_words if kind_of(word.lower()) not in kinds] + words)
    start = re.match(r"[a-z]?(?=\d)", words[0], re.I)                       # the m of m4
    same = [i for i, word in enumerate(first_words) if start and re.match(rf"{start.group()}\d", word, re.I)]
    return " ".join(first_words[:same[0]] + words) if same else other


def split_compare(text, asked):
    """'s24 vs iphone 15' -> ['s24', 'iphone 15']. Less than 2 names = nothing to compare.
    asked = the text began with 'compare'. Only then 'and' and 'with' also split the names."""
    if VERSUS_NAMES.search(text):
        return []
    text = re.sub(r"\s+which (?:one )?(?:is (?:better|best)|should i(?: buy)?)$", "", text, flags=re.I)
    parts = VERSUS.split(text)
    if len(parts) == 1 and asked:
        parts = re.split(r"\s*,\s*|\s+(?:with|to|or)\s+|\s+(?<!\bh )and\s+(?!m\b)", text, flags=re.I)
    names = [name for name in map(tidy, parts) if name]
    return [names[0]] + [borrow_name(names[0], name) for name in names[1:]] if len(names) > 1 else []


# =====================================================================
# PUT IT TOGETHER
# =====================================================================
def add_chips(wish, country):
    """Small labels for the page: [{'name': 'Budget', 'text': 'Under ₹20,000'}]"""
    low, high = (countries.money(wish[name], wish["currency"]) for name in ("min_price", "max_price"))
    budget = f"{low} - {high}" if low and high else f"Under {high}" if high else f"Above {low}" if low else ""
    day = date.fromisoformat(wish["date"]).strftime("%a, %d %b %Y") if wish["date"] else ""
    chips = [("Category", wish["category"].capitalize() if len(wish["category"]) > 2 else wish["category"].upper()), ("Brand", wish["brand"]),
             ("Budget", budget), ("Country", country.name if wish["country"] else ""), ("Needed by", day),
             *(("Feature", feature) for feature in wish["features"]), *(("Compare", name) for name in wish["compare"]),
             ("Show", {"1": "Prices", "2": "Reviews and ratings", "3": "Prices and reviews"}.get(wish["choice"], "")),
             ("Sort", {"price": "Lowest price first", "rating": "Best rating first"}.get(wish["sort"], ""))]
    wish["chips"] = [{"name": name, "text": text} for name, text in chips if text]


def finish(wish, country, intent, product):
    """The last things that every wish needs."""
    wish.update(intent=intent, product=product)
    has_budget = wish["min_price"] or wish["max_price"]
    if has_budget and wish["currency"] and wish["currency"] != country.currency:
        wish["notes"].append(f"Your budget is in {wish['currency']}, but shops in {country.name} use {country.currency}. "
                             "So the budget is not used. Change the country, or write the budget again.")
    wish["currency"] = wish["currency"] or country.currency
    if intent == "unclear":
        budget = f" for {countries.money(wish['max_price'], wish['currency'])}" if wish["max_price"] else ""
        wish["question"] = f"What do you want to buy{budget}? For example: phone, laptop or shoes."
    if intent in ("discover", "product", "reviews"):
        wish["category"] = wish["category"] or find_category(product)
        wish["brand"] = find_brand(product)
    add_feature_note(wish)
    add_chips(wish, country)
    return wish


def cut_start(rest, wish):
    """'best laptop' -> 'laptop'. Only with a known category or a budget, because 'good knight refill' is a product."""
    match = START.search(rest)
    if not match or START_NAMES.search(rest) or not (find_category(rest) or wish["max_price"] or wish["min_price"]):
        return rest
    if match["word"].lower() == "cheap":
        wish["sort"] = "price"
    return re.sub(r"\s+(?:is|are)(?: the)?(?: best| good)?$", "", rest[match.end():], flags=re.I)


def find_gift(rest, wish, has_cue):
    """'birthday gift for mom' -> 'birthday gift for mom', with category gift. '' = no gift wanted, like 'gift card'."""
    match = GIFT.search(rest)
    if not match or not (has_cue or re.match(r"\s*(for\b|$)", rest[match.end():], re.I)):
        return ""
    without = tidy(re.sub(r"\b(?:as|birthday|anniversary|wedding)\s*(?:a|an)?\s*$", "", rest[:match.start()], flags=re.I))
    if find_category(without) and not has_model(without):                   # 'watch as a gift for dad'
        return tidy(f"{without} {rest[match.end():]}")
    if without and not re.fullmatch(r"(?:\W|a|an|the|some|good|best|nice|unique|small|cheap|return|housewarming|farewell|graduation|retirement|eid|baby shower|new baby|(?:valentine|mother|father)'?s?'?(?: day)?|christmas|diwali|rakhi|secret santa)*", without, re.I):
        return ""
    wish["category"] = "gift"
    return tidy(rest)


def is_version(text):
    """'iphone air' and 'galaxy ultra' are exact products, 'iphone' is not."""
    words = set(text.lower().split())
    return bool(words & set(FAMILIES) and words & VERSIONS)


def pick_product(polite, wish, country):
    """There was a clear cue. Is what is left one exact product, or a kind of product?"""
    repaired = tidy(FILLERS.sub(" ", repair_typos(polite)))
    without_features = cut_features(repaired, wish)
    wished = tidy(cut_start(without_features, wish))
    if not wished:
        return finish(wish, country, "unclear", "")
    asked_for_ideas = cut_start(repaired, wish) != repaired                 # 'suggest', 'best', 'which' ...
    if not has_model(wished) and (asked_for_ideas or len(wished.split()) == 1 or find_category(wished) and not is_version(wished)):
        if wish["choice"] == "2":
            wish["sort"] = wish["sort"] or "rating"
        if repair_typos(polite) != polite:
            wish["notes"].append(f'We read your text as "{repaired}".')
        return finish(wish, country, "discover", wished)
    # One exact product: use your own words, without repaired typos
    wish["features"] = []
    return finish(wish, country, "reviews" if wish["choice"] == "2" else "product", tidy(FILLERS.sub(" ", cut_start(polite, wish))))


def is_wish(polite):
    """Texts without a budget, date or place that are still a wish: 'laptop', 'best laptop', 'phone with good camera'."""
    repaired = repair_typos(polite)
    word = repaired if len(polite.split()) == 1 else polite
    return is_only_category(word) or is_clear_feature(polite) or cut_start(repaired, {"min_price": None, "max_price": None}) != repaired


def understand(text, country="IN"):
    """'phone under 20k' -> {'intent': 'discover', 'category': 'phone', 'max_price': 20000, ...}
    intent = link, product, discover, compare, reviews or unclear."""
    text = str(text or "")
    wish = {"intent": "", "original": text, "product": "", "brand": "", "category": "", "min_price": None, "max_price": None, "currency": "",
            "country": None, "date": None, "features": [], "choice": None, "compare": [], "sort": None, "question": "", "notes": [], "chips": []}
    link = get_link(text)
    if link:
        return finish(wish, countries.get(country), "link", link)
    if len(text) <= LONGEST_WISH:
        text = languages.to_english(text)
    if len(text) > LONGEST_WISH or BOOK_NAMES.search(text):
        return finish(wish, countries.get(country), "product", text)

    # Cut out everything we know
    start = " ".join(text.split()).strip(" ?!")
    rest = cut_place(start, wish)
    country = countries.get(wish["country"] or country)
    if is_only_amount(tidy(rest), wish, country.lowest_budget):
        return finish(wish, country, "unclear", "")
    rest = cut_budget(cut_date(rest, wish, country), wish, country.lowest_budget)
    without_compare = COMPARE.sub("", rest)
    asked, rest = without_compare != rest, cut_choice(cut_sort(without_compare, wish), wish)
    names = split_compare(rest, asked)
    if names:
        wish["compare"] = names[:3]
        if len(names) > 3:
            wish["notes"].append("We compare 3 products at most, so only the first 3 are used.")
        return finish(wish, country, "compare", "")

    # Look at what is left
    polite = POLITE.sub("", rest)
    has_cue = rest != start
    gift = find_gift(polite, wish, has_cue)
    if gift:
        return finish(wish, country, "discover", gift)
    asks = WANT.search(rest) and find_category(polite) and not has_model(polite) and not is_version(polite)       # "i want a camera phone"
    if has_cue or asks or not polite or is_wish(polite):
        return pick_product(polite, wish, country)
    return finish(wish, country, "product", text)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for name, value in understand(" ".join(sys.argv[1:])).items():
        print(f"{name:10} {value}")
