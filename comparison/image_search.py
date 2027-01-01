"""
Image search: a photo of a product -> up to 5 product names. The person taps one, then the normal search starts.
Every level uses more (see IMAGE_LEVELS):
    low      barcode + text on the box. Free, runs on this computer
    medium   + Wikipedia and Wikidata, see wiki.py. Free
    high     + CLIP and ImageHash: pictures on the internet that look like yours, see looks.py. Free
             + Gemini: a vision model looks at the photo, see vision.py. Free calls every day
    ultra    + Google Lens (SerpApi, uses 1 search). The free ways of "high" help only if Lens finds nothing

How it works (see identify() at the bottom):
    1. Check the photo and make it small. Its hidden data (place, date) is removed. Nothing is saved on disk.
    2. Look for a barcode. If the free search engines know its number, we are done.
    3. Read the text on the box (RapidOCR, runs on this computer).
    4. Ask Google Lens, or Wikipedia and the picture search. Gemini looks at the photo at the same time.

Test it:  python test_image.py
"""

import io
import re
import threading
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageOps
from rapidfuzz import fuzz

import price_compare as pc
from comparison import countries, looks, search_apis, vision, wiki

# =====================================================================
# SETTINGS
# =====================================================================
MAX_FILE = 8 * 1024 * 1024          # 8 MB
MAX_PIXELS = 40_000_000             # a small file can hide a giant picture
FORMATS = ["JPEG", "PNG", "WEBP"]
BIG_SIDE = 3000                     # for the barcode and the text
UPLOAD_SIDES = (1100, 900, 700, 500)
MAX_UPLOAD = 480 * 1000             # SerpApi takes at most 500 KB
MAX_NAMES = 5
IMAGE_LEVELS = {"low": (), "medium": ("Wikipedia",), "high": ("Wikipedia", "CLIP", "Gemini"),
                "ultra": ("Wikipedia", "CLIP", "Gemini", "Google Lens")}
SERPAPI_KEYS = ["SERPAPI_API_KEY"]

NOT_SHOPS = ("youtube.", "facebook.", "instagram.", "pinterest.", "reddit.", "quora.", "twitter.", "x.com", "tiktok.")
MORE_ACCESSORIES = {"tempered", "guard", "compatible", "pouch"}
SHOPS = {shop for country in countries.COUNTRIES.values()
         for shop in (*country.big_shops, *country.fashion_shops, *country.first_shops)}
SHOP_WORDS = SHOPS | {shop.split(".")[0] for shop in SHOPS} | {"ebay", "aliexpress", "alibaba"}
NOT_NAME_WORDS = {"in", "com", "official", "store", "online", "shop", "india", "uk", "usa", "uae", "us", "the", "home"}
MARKETING = [
    r"^(buy|shop|order)\b",
    r"\b(online )?(at|for) (the )?(best|lowest|low) (online )?prices?\b.*",
    r"\b(best|lowest) prices?\b.*",
    r"\bprices? in\b.*",
    r"\b(free|fast) (shipping|delivery)\b.*",
    r"\b(up to )?\d+ ?% off\b.*",
    r"(₹|\brs\.?|\binr|\baed|\$|£) ?\d[\d,.]*",
    r"\b(ean|upc|gtin|barcode|\d{8,14})\b",
    r"\b(brand new|best ?seller|limited offer|on sale|for sale|online)\b",
]
SIZE_IN_TITLE = r"\b\d+(\.\d+)? ?-?(" + "|".join(pc.UNITS) + r"|watts?)\b|\b\d+(\.\d+)?\""


class PhotoError(Exception):
    """The message is a simple sentence for the user."""


# =====================================================================
# THE PHOTO
# =====================================================================
def open_photo(file):
    """Check an uploaded file. Returns a normal upright picture, at most 3000 pixels wide or high."""
    data = b"" if (getattr(file, "size", 0) or 0) > MAX_FILE else file.read(MAX_FILE + 1)
    if not data and not getattr(file, "size", 0):
        raise PhotoError("This file is empty. Please choose another photo.")
    if not data or len(data) > MAX_FILE:
        raise PhotoError("This photo is too large. Please use one below 8 MB.")
    try:
        image = Image.open(io.BytesIO(data), formats=FORMATS)       # reads only the first bytes, not the pixels
        if image.width * image.height > MAX_PIXELS:
            raise Image.DecompressionBombError
        return make_plain(image)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise PhotoError("This photo has too many pixels. Please use a smaller one.") from None
    except Exception:           # a broken photo can raise many kinds of errors
        raise PhotoError("We could not read this photo. Please use a JPEG, PNG or WebP photo.") from None


def make_plain(image):
    """Turn it upright, make a transparent background white, and make it smaller."""
    image = ImageOps.exif_transpose(image)
    if image.has_transparency_data:
        image = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(white, image)
    image = image.convert("RGB")
    image.thumbnail((BIG_SIDE, BIG_SIDE))
    return image


def make_upload(image):
    """The small JPEG that we send away. It has only pixels: no place, no date, no camera."""
    for side in UPLOAD_SIDES:
        small = image.copy()
        small.thumbnail((side, side))
        small.info.clear()
        output = io.BytesIO()
        small.save(output, "JPEG", quality=85)
        if output.tell() < MAX_UPLOAD:
            break
    return output.getvalue()


def clean_photo(file):
    """An uploaded file -> safe JPEG bytes for the upload. Raises PhotoError."""
    return make_upload(open_photo(file))


# =====================================================================
# BARCODE
# =====================================================================
def is_barcode(number):
    """Is the last digit right? '4548736132566' -> True"""
    if not re.fullmatch(r"\d{8}|\d{12,13}", number):
        return False
    digits = [int(digit) for digit in reversed(number)]
    return any(digits) and (sum(digits[::2]) + 3 * sum(digits[1::2])) % 10 == 0


def read_barcode(image):
    """The number of the barcode on the photo, or ''. Two different barcodes also give '': we do not know which one to take."""
    try:
        import zxingcpp
        kinds = zxingcpp.BarcodeFormat
        found = zxingcpp.read_barcodes(image, formats=kinds.EAN13 | kinds.EAN8 | kinds.UPCA | kinds.UPCE)
        numbers = {code.text for code in found if is_barcode(code.text)}
    except Exception:           # not installed, or it cannot read this picture
        return ""
    return numbers.pop() if len(numbers) == 1 else ""


def name_of_barcode(number, country="IN", log=print):
    """'4548736132566' -> 'Sony WH-1000XM5'. Free search engines only. '' if fewer than 2 websites agree."""
    searches = [(engine, f'"{number}"') for engine in pc.SEARCH_ENGINES]
    results = [result for answers in pc.run_searches(searches, {}, 1, country, log) for result in answers]
    short = number.lstrip("0")
    items = [{"title": result.get("title"), "link": result.get("href")} for result in results
             if short in f"{result.get('title')} {result.get('href')} {result.get('body')}"]
    groups = group_titles(useful_matches(items))
    best = max(groups, key=lambda group: len(sites_of(group)), default=[])
    if len(sites_of(best)) < 2:
        log(f"[Barcode] {number}: no clear name found.")
        return ""
    name = best_name(best, details_most_agree_on(best))
    log(f"[Barcode] {number}: {name}")
    return name


# =====================================================================
# TEXT ON THE PHOTO
# =====================================================================
ocr_lock = threading.Lock()         # one photo at a time
ocr_engine = None


def read_text(image):
    """The lines of text on the photo, the biggest letters first. [] if nothing was found."""
    global ocr_engine
    try:
        with ocr_lock:
            if ocr_engine is None:
                from rapidocr import RapidOCR       # slow to load, so only when needed
                ocr_engine = RapidOCR(params={"Global.log_level": "critical"})
            answer = ocr_engine(image)
        lines = [(height_of(box), text.strip()) for box, text, score in zip(answer.boxes, answer.txts, answer.scores)
                 if score >= 0.7 and text.strip()]
    except Exception:           # not installed, or no text on the photo
        return []
    return [text for height, text in sorted(lines, key=lambda line: -line[0])]


def height_of(box):
    """How high the letters are. box = the 4 corners, starting at the top left."""
    (x1, y1), (x2, y2) = box[0], box[3]
    return ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5


# =====================================================================
# GOOGLE LENS
# =====================================================================
def ask_lens(photo, country="IN", log=print):
    """Ask Google Lens where this photo is seen. Returns its list, or [] if SerpApi is off or finished."""
    def upload_and_search(query, country):          # one function: a photo belongs to the key that uploaded it
        api_key = search_apis.key("SERPAPI_API_KEY")
        upload = search_apis.call("POST", "https://serpapi.com/image", data={"api_key": api_key},
                                  files={"image": ("photo.jpg", photo, "image/jpeg")})
        if not upload.get("image_id"):
            raise search_apis.ApiError("the photo was not accepted")
        data = search_apis.call("GET", "https://serpapi.com/search",
                                params={"engine": "google_lens", "image_id": upload["image_id"],
                                        "country": country.google, "hl": "en", "api_key": api_key})
        return data.get("visual_matches") or []

    answers = search_apis.run_group([("SerpApi", upload_and_search, SERPAPI_KEYS)], "your photo", log, False, country)
    return [match for name, matches in answers for match in matches]


# =====================================================================
# CLEAN THE TITLES
# =====================================================================
def simple_letters(text):
    """'LAKMÉ® Gel' -> 'LAKME Gel'"""
    text = unicodedata.normalize("NFKD", re.sub("[™®©]", " ", pc.drop_half_emojis(text)))
    return "".join(letter for letter in text if not unicodedata.combining(letter))


def without_marketing(text):
    """'Buy Puma Smashic Online at Best Price in India' -> 'Puma Smashic'"""
    for pattern in MARKETING:
        text = re.sub(pattern, " ", text, flags=re.I)
    return " ".join(text.split()).strip(" -,.!:|")


def clean_title(title, shop=""):
    """'Amazon.in: Buy Sony WH-1000XM5 (Black) | Sony Store' -> 'Sony WH-1000XM5 (Black)'"""
    parts = re.split(r"\s+[-–—•·]\s+|\s*[|]\s*|:\s+", simple_letters(str(title or "")))
    shop_words = SHOP_WORDS | NOT_NAME_WORDS
    kept = []
    for number, part in enumerate(parts):
        not_useful = shop_words | (pc.words(shop) if number else set())     # 'Sony - WH-1000XM5' from Sony keeps its brand
        part = without_marketing(part)
        if pc.words(part) - not_useful:
            kept.append(part)
    return " | ".join(kept)


def drop_details(name, proved):
    """Remove sizes and colours that nobody proved: 'iPhone 16 Black 128 GB' -> 'iPhone 16'
    The first word stays, because it is the brand: 'Black+Decker', 'Blue Star'."""
    def keep_size(match):
        size = match.group()
        return size if not pc.get_sizes(size) or pc.get_sizes(size) <= proved else " "      # '5G' is not a size

    first, _, rest = re.sub(SIZE_IN_TITLE, keep_size, name, flags=re.I).strip().partition(" ")
    rest = [word for word in rest.split() if not pc.words(word) or not is_colour(word) or pc.get_colours(word) <= proved]
    name = " ".join([first, *rest])
    return re.sub(r"(\s+(in|with|for|and|of|&|-|,|\+|/))+$", "", name.strip(" -,"), flags=re.I).strip(" -,")


def is_colour(word):
    return pc.words(word) <= pc.COLOURS | set(pc.SAME_COLOURS)


def make_name(title, proved=frozenset()):
    """The short name of a cleaned title, at most 10 words."""
    return drop_details(" ".join(pc.short_name(title).split()[:10]), proved)


def details_of(title):
    """'iPhone 16 (Black, 128 GB)' -> {'128gb', 'black'}"""
    return pc.get_sizes(title) | pc.get_colours(title)


def add_details(name, details):
    """('Apple iPhone 16', {'128gb'}) -> 'Apple iPhone 16 128GB'"""
    missing = sorted(details - details_of(name))
    return " ".join([name, *(re.sub(r"(gb|tb)$", lambda unit: unit.group().upper(), word) if word[0].isdigit()
                             else word.title() for word in missing)])


# =====================================================================
# PICK THE USEFUL ONES
# =====================================================================
def title_words(title):
    """All words, also without the last s: 'covers' -> {'covers', 'cover'}"""
    return pc.words(title) | {pc.singular(word) for word in pc.words(title)}


def useful_matches(matches):
    """Clean the titles. Drop articles, videos, used items and accessories.
    If most titles say 'charger', then the photo shows a charger and it stays."""
    counts = Counter(word for match in matches for word in title_words(str(match.get("title") or "")))
    on_photo = {word for word, count in counts.items() if count > len(matches) / 2}
    unwanted = pc.USED_WORDS | {"used"} | ((pc.ACCESSORY_WORDS | pc.ARTICLE_WORDS | MORE_ACCESSORIES) - on_photo)
    items = []
    for number, match in enumerate(matches, 1):
        site = pc.site_name(str(match.get("link") or ""))
        title = clean_title(match.get("title"), f"{match.get('source') or ''} {site}")
        name = make_name(title)
        if not site or any("." + bad in "." + site for bad in NOT_SHOPS) or title_words(str(match.get("title"))) & unwanted:
            continue
        if len(pc.words(name)) >= 2 and pc.get_main_words(name):        # 'Headphones' alone does not help
            items.append({"title": title, "name": name, "site": site, "position": number,
                          "image": match.get("thumbnail") or ""})
    return items


def same_product(a, b):
    """Are these two names one product? 'Sony WH-1000XM5' and 'SONY WH1000XM5 Headphones' -> True"""
    numbers_a, numbers_b = pc.get_model_numbers(a), pc.get_model_numbers(b)
    if bool(numbers_a) != bool(numbers_b) or not (numbers_a <= numbers_b or numbers_b <= numbers_a):
        return False                                                    # iPhone 16 / 15
    if pc.words(a) & pc.VERSION_WORDS != pc.words(b) & pc.VERSION_WORDS:
        return False                                                    # iPhone 16 / 16 Pro
    if any(len(number) >= 5 and re.search("[a-z]", number) for number in numbers_a & numbers_b):
        return True                                                     # both say wh1000xm5
    return fuzz.token_set_ratio(pc.clean(a), pc.clean(b)) >= 85


def group_titles(items):
    """Put the titles of one product together. Returns a list of lists."""
    groups = []
    for item in items:
        group = next((group for group in groups if same_product(group[0]["name"], item["name"])), None)
        if group:
            group.append(item)
        else:
            groups.append([item])
    return groups


def sites_of(group):
    """The different websites. ebay.com and ebay.co.uk are one."""
    return {re.sub(r"(\.com?)?\.[a-z]+$", "", item["site"]).split(".")[-1] for item in group}


def details_most_agree_on(group):
    """Sizes and colours that more than half of the titles say."""
    counts = Counter(detail for item in group for detail in details_of(item["title"]))
    return {detail for detail, count in counts.items() if count > len(group) / 2}


def best_name(group, proved):
    """The name that looks most like all the others, plus the proved details."""
    names = [item["name"] for item in group]
    name = max(names, key=lambda name: sum(fuzz.ratio(name.lower(), other.lower()) for other in names))
    title = next(item["title"] for item in group if item["name"] == name)
    details = {detail for item in group for detail in details_of(item["title"])} & proved
    return add_details(make_name(title, proved), details)


def score(group, seen_words):
    """More websites, a higher place at Google Lens and words that are also on the photo are better."""
    words = {word for word in pc.words(group[0]["name"]) if word not in pc.GENERIC_WORDS}
    return len(sites_of(group)) + 1.5 / group[0]["position"] + min(4, len(words & seen_words))


NOT_ON_BOX = (r"www\.|https?:|\bm\.?r\.?p\b|add to cart|buy now|\b(log|sign) ?in\b|\bsearch\b|\bratings\b|\bdelivery\b|"      # a screenshot of a shop
              r"\bvisit the\b|\bflipkart\b|\bamazon\.")


def name_from_text(texts):
    """The biggest lines on the box: ['SONY', 'WH-1000XM5', '₹29,990'] -> 'SONY WH-1000XM5'"""
    lines = [without_marketing(text) for text in texts if not re.search(NOT_ON_BOX, text, re.I)]
    lines = [line for line in lines if re.search(r"[a-z]{2}", line, re.I)][:3]
    words = list(dict.fromkeys(" ".join(lines).split()))[:8]
    return " ".join(words) if len(words) >= 2 else ""


def names_of_pictures(pictures):
    """The best 3 names of looks.find(): [("Nike Air Force 1 07", "Looks like your photo", "https://...")]"""
    groups = group_titles(useful_matches(pictures))
    names = []
    for group in groups[:3]:
        is_same = any(pictures[item["position"] - 1]["score"] == 1 for item in group)
        names.append((best_name(group, details_most_agree_on(group)), "Same picture" if is_same else "Looks like your photo", group[0]["image"]))
    return sorted(names, key=lambda name: name[1] != "Same picture")


def box_agrees(guess, text):
    """Is the brand of the guess on the box, and also its model number if it has one? 'Converse Chuck Taylor' and 'CONVERSE' -> True"""
    brand = pc.clean(guess).split()[:1]
    return wiki.is_same_name(guess, text) or bool(brand and brand[0] in pc.words(text) and brand[0] not in pc.GENERIC_WORDS
                                                  and not is_colour(brand[0]) and pc.get_model_numbers(guess) <= pc.words(text))


def important_words(guess):
    return {word for word in pc.words(guess) if word not in pc.GENERIC_WORDS and not is_colour(word)} - {"sneakers", "trainers", "shoes"}


def name_agrees(guess, name):
    """Has the name every important word of the guess? 'Nike Air Max 90 sneakers' and 'Nike Air Max 90 Trainers Platinum' -> True"""
    if (pc.words(name) ^ pc.words(guess)) & pc.VERSION_WORDS:
        return False                                # iPhone 16 / 16 Pro
    important = important_words(guess)
    return same_product(name, guess) or (len(important) >= 2 and important <= pc.words(name))


def box_disagrees(guess, text):
    """Is a similar but different model on the box? 'Sony WH-1000XM4' and 'SONY WH-1000XM5' -> True, also 'iPhone 15' and 'iPhone 16'.
    Other numbers do not matter: a watch is full of them."""
    guess, text = guess.lower(), text.lower()
    codes = lambda words: {code for code in pc.get_model_numbers(words) if len(code) >= 5 and re.search("[a-z]", code)}
    similar = any(70 <= fuzz.ratio(code, other) < 100 for code in codes(guess) for other in codes(text)) and not codes(guess) & codes(text)
    after = [(number, re.findall(rf"\b{word} ?(\d+)\b", text)) for word, number in re.findall(r"\b([a-z]{3,}) (\d{1,3})\b", guess)]
    return similar or any(found and number not in found for number, found in after)


def add_guess(names, guess, text):
    """The name of Gemini comes first: it was right on all our test photos. It comes last if another model number is on the box.
    The reason tells if somebody agrees, so you can check it.
    Its name is shorter than the title of a shop, so our search finds more. names = [(name, reason, image)]"""
    names = [name for name in names if name[0]]
    if not guess or (names and names[0][1] == "Barcode"):           # a barcode is always right
        return names
    agree = [name for name in names if name_agrees(guess, name[0])]
    image = next((name[2] for name in agree if name[2]), "")
    if not text:            # the pictures were found with the name of Gemini, so only it can be first
        others = [name for name in names if name not in agree and important_words(guess) & pc.words(name[0])]
        return [(guess, "AI guess, similar pictures found" if agree else "AI guess", image), *others]
    if [name for name in agree if name[1] != "Text on the box"]:
        return [(guess, "AI guess, others agree", image), *(name for name in names if name not in agree)]
    if agree or box_agrees(guess, text):            # cleaner than the text on the box
        return [(guess, "AI guess, fits the box", ""), *names]
    if box_disagrees(guess, text):
        return [*names[:MAX_NAMES - 1], (guess, "AI guess", "")]
    return [(guess, "AI guess", ""), *names]


def make_candidates(visual_matches, texts, barcode_name, wiki_item=None, pictures=(), guess=""):
    """Up to 5 names: [{"title": "Sony WH-1000XM5", "reason": "Seen on 6 websites", "image": "https://..."}]"""
    all_text = " ".join(texts)
    seen_words, proved = pc.words(all_text), details_of(all_text) | details_of(barcode_name)
    groups = group_titles(useful_matches(visual_matches))
    groups.sort(key=lambda group: -score(group, seen_words))

    names = [(barcode_name, "Barcode", "")]
    for group in groups[:MAX_NAMES]:
        count = len(sites_of(group))
        image = next((item["image"] for item in group if str(item["image"]).startswith("https://")), "")
        names.append((best_name(group, proved), f"Seen on {count} website{'s' if count > 1 else ''}", image))
    names.insert(MAX_NAMES - 1, (name_from_text(texts), "Text on the box", ""))      # always gets a place
    # These names are cleaner than the text on the box ("Maggi 2-Minute Masala Noodles", not "Masala 2-Minute Noodles"), so they come first
    names[1:1] = ([(wiki_item["title"], "Known by Wikipedia", wiki_item["image"])] if wiki_item else []) + names_of_pictures(pictures)
    names = add_guess(names, guess, all_text)

    candidates = []
    for title, reason, image in names:
        if title and not any(same_product(title, other["title"]) for other in candidates):
            candidates.append({"title": title, "reason": reason, "image": image})
    return candidates[:MAX_NAMES]


# =====================================================================
# ALL STEPS TOGETHER
# =====================================================================
def ask_free_sources(image, number, words, country, sources, log):
    """Wikipedia and the picture search at the same time. Returns (the item of Wikipedia or {}, the kind of product, similar pictures)."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        item = pool.submit(lambda: (number and wiki.find_barcode(number)) or wiki.find(words)) if "Wikipedia" in sources else None
        pictures = pool.submit(looks.find, image, words, country, log) if "CLIP" in sources else None
        return (item.result() if item else {}, *(pictures.result() if pictures else ("", [])))


def identify(file, country="IN", log=print, level="ultra"):
    """A photo -> {"candidates": [...], "seen_text": "SONY WH-1000XM5"}. Raises PhotoError."""
    image, sources = open_photo(file), IMAGE_LEVELS[level]
    with ThreadPoolExecutor(max_workers=2) as pool:         # read the text while we look for the barcode
        reading = pool.submit(read_text, image)
        number = read_barcode(image)
        barcode_name = name_of_barcode(number, country, log) if number else ""
        asking = pool.submit(vision.ask, make_upload(image), log) if "Gemini" in sources and not barcode_name else None
        matches = ask_lens(make_upload(image), country, log) if "Google Lens" in sources and not barcode_name else []
        texts = reading.result()
        item, kind, pictures = {}, "", []
        if not barcode_name and not matches:
            words = name_from_text(texts) or (asking.result() if asking else "")      # no text on the photo: check the name of Gemini
            item, kind, pictures = ask_free_sources(image, number, words, country, sources, log)
        guess = asking.result() if asking else ""
    log(f"[Photo] barcode: {number or 'none'}, lines of text: {len(texts)}, Google Lens: {len(matches)} results, "
        f"Wikipedia: {item.get('title', 'nothing')}, kind: {kind or 'not sure'}, similar pictures: {len(pictures)}, Gemini: {guess or 'nothing'}.")

    candidates = make_candidates(matches, texts, barcode_name, item, pictures, guess)
    if not candidates and kind:
        raise PhotoError(f"This looks like: {kind}. But we cannot see which one. Use a photo with the brand and model on it, or type the name.")
    if not candidates and level == "ultra" and not search_apis.is_on(SERPAPI_KEYS):
        raise PhotoError("Photo search is not available right now. Please type the product name.")
    if not candidates:
        raise PhotoError("We could not find out which product this is. Please type the product name"
                         + (", or try a higher level." if level != "ultra" else "."))
    return {"candidates": candidates, "seen_text": " ".join(texts)[:300]}
