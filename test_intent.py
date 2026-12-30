"""
Tests for comparison/intent.py and comparison/discover.py. Offline: made-up pages and made-up API answers.

Run:  python test_intent.py
"""

import logging
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import price_compare as pc
from comparison import discover, search_apis
from comparison.intent import understand

pc.DEBUG = False
logging.disable()
search_apis.HITS_FILE = Path(tempfile.mkdtemp()) / "api_hits.json"
search_apis.KEYS_FILE = search_apis.HITS_FILE.with_name(".env.local")
search_apis.KEYS = {}
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def next_day(number):
    """The next Monday = 0 ... Sunday = 6, never today."""
    return (date.today() + timedelta(days=(number - date.today().weekday() - 1) % 7 + 1)).isoformat()


def next_date(day, month):
    """The next 25 December, as text."""
    this_year = date(date.today().year, month, day)
    return (this_year if this_year >= date.today() else date(this_year.year + 1, month, day)).isoformat()


# =====================================================================
# 1. PLAIN NAMES AND LINKS: these must come back unchanged
# =====================================================================
PLAIN = """
iphone 16
iphone 15
iPhone 16 Pro Max 256GB Black
iphone 16 pro max 256
ps5
xbox series x
nike air force 1 07
nike air max 270
nike air max 2090
levis 511
under armour shoes
Under Armour Charged Assert 9
under desk treadmill
under eye cream
zara crop top
good knight refill
good day biscuits
best buy gift card
one plus 13
oneplus 13r
nothing phone 2
nothing phone 2a plus
5000 mah power bank
mi power bank 10000mah
tv 40 to 50 inch
samsung tv 43 inch 4k
boat rockerz 255 pro
sony may
vsco
h and m jeans
H&M slim fit jeans
sony wh-1000xm5
canon eos r50
canon 100-400 lens
sony 200-600 lens
sigma 18-35mm f1.8
fisher price
fisher price rock a stack
top gun maverick blu ray
top ramen noodles
top load washing machine 7 kg
samsung galaxy s24 ultra
redmi note 13 pro max
redmi note 13 pro plus 5g
poco x6 pro 8gb 256gb
macbook air m3
hp victus 15 ryzen 5
dell inspiron 15 i5 12th gen
lenovo ideapad slim 3 16gb ram 512gb ssd
gift wrapping paper
amazon gift card 1000
plants vs zombies ps4
lego 10-12 years
2 in 1 laptop dell
1.5 ton split ac 5 star
lg 1.5 ton 5 star ac
prestige pressure cooker 5 l
philips trimmer 3000 series
gillette mach 3
himalaya neem face wash 150 ml
nivea men deep impact 100 ml
fogg black 250 ml
titan raga watch women
casio f91w
fossil gen 6
ray ban aviator
adidas superstar white
adidas ultraboost 22
puma smashic
crocs classic clog
puma t shirt men
allen solly shirt
american tourister trolley 77 cm
milton thermosteel 1000 ml
cello water bottle 1 litre
yonex astrox 88d
cosco cricket bat size 6
nike shoes size 9
made in india phone
noise colorfit pro 4 max
jbl flip 6
bose qc45
marshall emberton ii
gopro hero 12
dji mini 4 pro
kindle paperwhite 11th gen
fire tv stick 4k max
echo dot 5th gen
tp link archer c6
airpods pro 2
galaxy buds 2 pro
galaxy tab a9
fast charging cable type c
noise cancelling headphones
waterproof shoes
wireless mouse
around the neck headphones
price tag gun
minimum chips
maxx cover
rating plate steel
i phone 16
best friend bracelet
good luck bracelet
budget planner book
top handle bag
best time to wake alarm clock
usb c to usb a cable
size 28 to 32 jeans
lego star wars 75192
1000-2000 piece puzzle
find my phone sticker
the review copy
within temptation cd
reebok zig kinetica
good earth tea
one hundred years of solitude
twenty thousand leagues under the sea
WH-CH720N
  iphone 16
https://www.amazon.in/dp/B0DGHZWBYB
https://www.flipkart.com/apple-iphone-16/p/itm123?pid=MOBH4DQFG8NKFRDY&under=20000
http://dl.flipkart.com/s/abc
https://amzn.in/d/abc123
www.amazon.in/dp/B0DGHZWBYB
amazon.in/dp/B0DGHZWBYB
https://www.myntra.com/jeans/levis/best-under-2000/123/buy
https://shop.in/compare-a-vs-b
""".strip("\n").split("\n")

# =====================================================================
# 2. WISHES: {kind: [(text, what must be in the answer)]}
# =====================================================================
FRIDAY, LAKH = next_day(4), 100000
SENTENCES = {
    "budget": [
        ("iphone 16 under 60000", dict(intent="product", product="iphone 16", max_price=60000, currency="INR")),
        ("iphone 16 under 60,000", dict(intent="product", product="iphone 16", max_price=60000)),
        ("iphone 16 below ₹60k", dict(product="iphone 16", max_price=60000, currency="INR")),
        ("iphone 16 less than 60000 rupees", dict(product="iphone 16", max_price=60000)),
        ("iphone 16 pro under 1.2 lakh", dict(product="iphone 16 pro", max_price=120000)),
        ("macbook pro m4 within 2 lakhs", dict(product="macbook pro m4", max_price=2 * LAKH)),
        ("ps5 upto 45k", dict(product="ps5", max_price=45000)),
        ("ps5 up to rs 45000", dict(product="ps5", max_price=45000)),
        ("ps5 max 45000", dict(product="ps5", max_price=45000)),
        ("ps5 45k max", dict(product="ps5", max_price=45000)),
        ("ps5 not more than 45,000", dict(product="ps5", max_price=45000)),
        ("ps5 for under 45000", dict(product="ps5", max_price=45000)),
        ("sony wh-1000xm5 under Rs. 25,000", dict(product="sony wh-1000xm5", max_price=25000)),
        ("sony wh-1000xm5 under 25000/-", dict(product="sony wh-1000xm5", max_price=25000)),
        ("nike air force 1 07 under 8000", dict(product="nike air force 1 07", max_price=8000)),
        ("under armour shoes under 3000", dict(product="under armour shoes", brand="Under Armour", max_price=3000)),
        ("puma smashic under 3000", dict(intent="product", product="puma smashic", max_price=3000)),
        ("laptop under twenty thousand", dict(intent="discover", max_price=20000)),
        ("laptop under twenty five thousand", dict(max_price=25000)),
        ("laptop under one lakh", dict(max_price=LAKH)),
        ("car charger under five hundred", dict(max_price=500)),
        ("laptop under 1 crore", dict(max_price=10000000)),
        ("laptop 40-60k", dict(product="laptop", min_price=40000, max_price=60000)),
        ("laptop 40k-60k", dict(min_price=40000, max_price=60000)),
        ("laptop 40k to 60k", dict(min_price=40000, max_price=60000)),
        ("laptop 1-2 lakh", dict(min_price=LAKH, max_price=2 * LAKH)),
        ("laptop 40000 to 60000", dict(min_price=40000, max_price=60000)),
        ("laptop between 40000 and 60000", dict(product="laptop", min_price=40000, max_price=60000)),
        ("laptop between 40 and 60k", dict(min_price=40000, max_price=60000)),
        ("laptop from 40,000 to 60,000", dict(min_price=40000, max_price=60000)),
        ("phone price range 10000 to 15000", dict(product="phone", min_price=10000, max_price=15000)),
        ("shirt 500-800", dict(min_price=500, max_price=800)),
        ("laptop above 50000", dict(min_price=50000, max_price=None)),
        ("laptop more than 50k", dict(min_price=50000)),
        ("laptop above 50k under 80k", dict(min_price=50000, max_price=80000)),
        ("phone around 20k", dict(min_price=16000, max_price=24000)),
        ("phone budget 20k", dict(product="phone", max_price=20000)),
        ("phone my budget is 20000", dict(product="phone", max_price=20000)),
        ("phone 20k or less", dict(max_price=20000)),
        ("tv 40 to 50 inch under 40k", dict(intent="discover", product="tv 40 to 50 inch", min_price=None, max_price=40000)),
        ("5000 mah power bank under 1000", dict(product="5000 mah power bank", max_price=1000)),
        ("air conditioner 1.5 ton under 40000", dict(intent="discover", product="air conditioner 1.5 ton", max_price=40000)),
    ],
    "not a budget": [
        ("best power bank above 10000 mah", dict(min_price=None)), ("best tv under 50 inch", dict(max_price=None)),
        ("best trimmer under 100 minutes", dict(max_price=None)), ("best heater under 2000 watts", dict(max_price=None)),
        ("best bottle under 500 ml", dict(max_price=None)), ("best laptop under 2 kg", dict(max_price=None)),
        ("best phone under 3", dict(max_price=None)), ("best lamp within 5 days", dict(max_price=None)),
        ("best pen drive above 128 gb", dict(min_price=None)), ("best monitor over 144hz", dict(min_price=None)),
        ("best dumbbells 10-20 kg", dict(max_price=None)), ("best camera above 200 mp", dict(min_price=None)),
        ("best table under 100 cm", dict(max_price=None)), ("best mixer above 750w", dict(min_price=None)),
    ],
    "discover": [
        ("laptop", dict(intent="discover", product="laptop", category="laptop")),
        ("Laptops", dict(intent="discover", category="laptop")),
        ("washing machine", dict(intent="discover", category="washing machine")),
        ("headphones", dict(intent="discover", category="headphones")),
        ("i need a laptop", dict(intent="discover", product="laptop")),
        ("best laptop", dict(intent="discover", product="laptop")),
        ("top 10 phones", dict(intent="discover", product="phones")),
        ("best phones under 20k", dict(intent="discover", product="phones", max_price=20000)),
        ("which phone is best under 20k", dict(intent="discover", product="phone", max_price=20000)),
        ("which is the best phone under 20k", dict(intent="discover", product="phone", max_price=20000)),
        ("suggest me a good phone", dict(intent="discover", product="phone")),
        ("suggest a laptop for students under 50k", dict(intent="discover", product="laptop", features=["for students"])),
        ("recommend running shoes", dict(intent="discover", category="shoes")),
        ("show me phones under 15000", dict(intent="discover", product="phones", max_price=15000)),
        ("i want to buy a samsung phone under 15k", dict(intent="discover", product="samsung phone", brand="Samsung")),
        ("samsung phone under 15k", dict(intent="discover", brand="Samsung", category="phone")),
        ("nike shoes under 3000", dict(intent="discover", brand="Nike", category="shoes")),
        ("iphone under 50000", dict(intent="discover", brand="Apple", category="phone")),
        ("8gb ram laptop under 50k", dict(intent="discover", product="8gb ram laptop")),
        ("5g phone under 12000", dict(intent="discover", product="5g phone")),
        ("i5 laptop under 60000", dict(intent="discover", product="i5 laptop")),
        ("laptop i7 16gb 512gb ssd under 80k", dict(intent="discover", category="laptop")),
        ("whats the best laptop for coding", dict(intent="discover", product="laptop", features=["for coding"])),
        ("tshirt pack of 3 under 500", dict(intent="discover", category="shirt")),
        ("best stapler under 200", dict(intent="discover", product="stapler", max_price=200)),
        ("h and m jeans under 2000", dict(intent="discover", product="h and m jeans", brand="H&M", category="jeans")),
        ("kurti under 1000 size xl", dict(intent="discover", category="kurta", max_price=1000)),
        ("budget friendly laptop", dict(intent="discover", product="laptop")),
        ("nike or adidas shoes under 5k", dict(intent="discover", brand="", max_price=5000)),
        ("best kurta for women", dict(intent="discover", product="kurta for women")),
        ("cheap earbuds", dict(intent="discover", product="earbuds", sort="price")),
        ("best rated air fryer", dict(intent="discover", product="air fryer", sort="rating")),
        ("best laptop bag under 1000", dict(intent="discover", category="backpack")),
    ],
    "features": [
        ("phone with good camera under 20k", dict(intent="discover", product="phone", features=["good camera"])),
        ("phone with good camera", dict(intent="discover", product="phone", features=["good camera"])),
        ("good camera phone", dict(intent="discover", product="phone", features=["good camera"])),
        ("best camera phone under 30000", dict(product="phone", features=["best camera"])),
        ("good camera under 30000", dict(product="camera", category="camera", features=[])),
        ("phone with long battery under 15k", dict(product="phone", features=["long battery"])),
        ("phone with long battery life under 15k", dict(product="phone", features=["long battery life"])),
        ("phone with good camera and long battery under 20k", dict(product="phone", features=["good camera", "long battery"])),
        ("gaming laptop with good display under 80k", dict(product="gaming laptop", features=["good display"])),
        ("laptop for gaming under 80k", dict(product="laptop", features=["for gaming"])),
        ("noise cancelling headphones under 5k", dict(product="headphones", features=["noise cancelling"])),
        ("waterproof bluetooth speaker under 3000", dict(product="bluetooth speaker", features=["waterproof"])),
        ("headphones with good bass under 2k", dict(product="headphones", features=["good bass"])),
        ("good sound bar under 5000", dict(category="soundbar", features=[])),
    ],
    "gift": [
        ("gift for mom under 2k by friday", dict(intent="discover", category="gift", product="gift for mom", max_price=2000, date=FRIDAY)),
        ("gift for mom", dict(intent="discover", category="gift")),
        ("gifts for dad under 1500", dict(intent="discover", category="gift", max_price=1500)),
        ("birthday gift for wife under 5k", dict(intent="discover", category="gift", max_price=5000)),
        ("gift ideas for sister", dict(intent="discover", category="gift")),
        ("anniversary gift under 3000", dict(intent="discover", category="gift", max_price=3000)),
        ("gift under 500", dict(intent="discover", category="gift", max_price=500)),
        ("best gift for boyfriend", dict(intent="discover", category="gift")),
        ("i want a gift for my mother", dict(intent="discover", category="gift")),
        ("watch as a gift for dad", dict(intent="discover", category="watch", product="watch for dad")),
        ("gift card under 1000", dict(product="gift card", max_price=1000)),
    ],
    "compare": [
        ("compare s24 vs iphone 15", dict(intent="compare", compare=["s24", "iphone 15"])),
        ("s24 vs iphone 15", dict(intent="compare", compare=["s24", "iphone 15"])),
        ("s24 versus iphone 15", dict(intent="compare", compare=["s24", "iphone 15"])),
        ("s24 vs. iphone 15", dict(compare=["s24", "iphone 15"])),
        ("compare s24 and iphone 15", dict(intent="compare", compare=["s24", "iphone 15"])),
        ("compare s24 with iphone 15", dict(intent="compare", compare=["s24", "iphone 15"])),
        ("compare s24, iphone 15 and pixel 9", dict(compare=["s24", "iphone 15", "pixel 9"])),
        ("s24 vs iphone 15 vs pixel 9", dict(compare=["s24", "iphone 15", "pixel 9"])),
        ("s24 vs iphone 15 vs pixel 9 vs oneplus 13", dict(compare=["s24", "iphone 15", "pixel 9"])),
        ("iphone 16 pro 1tb vs 512gb", dict(compare=["iphone 16 pro 1tb", "iphone 16 pro 512gb"])),
        ("iphone 16 pro 1 tb vs 512 gb", dict(compare=["iphone 16 pro 1 tb", "iphone 16 pro 512gb"])),
        ("iphone 16 vs 15", dict(compare=["iphone 16", "iphone 15"])),
        ("iphone 16 vs 16 pro", dict(compare=["iphone 16", "iphone 16 pro"])),
        ("iphone 16 pro vs plus", dict(compare=["iphone 16 pro", "iphone 16 plus"])),
        ("iphone 16 black vs white", dict(compare=["iphone 16 black", "iphone 16 white"])),
        ("difference between ps5 and xbox series x", dict(compare=["ps5", "xbox series x"])),
        ("which is better iphone 16 or s24", dict(compare=["iphone 16", "s24"])),
        ("compare h and m jeans and zara jeans", dict(compare=["h and m jeans", "zara jeans"])),
        ("compare iphone 16 vs s24 under 70000", dict(compare=["iphone 16", "s24"], max_price=70000)),
        ("compare iphone 16 vs s24 in uk", dict(compare=["iphone 16", "s24"], country="GB")),
        ("compare iphone 16 and iphone 15 reviews", dict(compare=["iphone 16", "iphone 15"], choice="2")),
        ("compare prices of iphone 16 and s24", dict(compare=["iphone 16", "s24"], choice="1")),
        ("iphone 16 vs s24 which is better", dict(compare=["iphone 16", "s24"])),
        ("compare iphone 16", dict(intent="product", product="iphone 16")),
    ],
    "reviews": [
        ("reviews of sony wh-1000xm5", dict(intent="reviews", product="sony wh-1000xm5", choice="2")),
        ("review of iphone 16", dict(intent="reviews", product="iphone 16", choice="2")),
        ("iphone 16 reviews", dict(intent="reviews", product="iphone 16", choice="2")),
        ("iphone 16 review", dict(intent="reviews", product="iphone 16", choice="2")),
        ("iphone 16 rating", dict(intent="reviews", product="iphone 16", choice="2")),
        ("ratings for ps5", dict(intent="reviews", product="ps5", choice="2")),
        ("reviews and ratings of ps5", dict(intent="reviews", product="ps5", choice="2")),
        ("customer reviews of boat rockerz 255 pro", dict(intent="reviews", product="boat rockerz 255 pro")),
        ("show me reviews of nothing phone 2", dict(intent="reviews", product="nothing phone 2")),
        ("iphone 16 reviews in uk", dict(intent="reviews", product="iphone 16", country="GB")),
        ("price and reviews of iphone 16", dict(intent="product", product="iphone 16", choice="3")),
        ("price of iphone 16", dict(intent="product", product="iphone 16", choice="1")),
        ("what is the price of iphone 16", dict(intent="product", product="iphone 16", choice="1")),
        ("review iphone 16", dict(intent="reviews", product="iphone 16", choice="2")),
        ("samsung tv 55 inch review", dict(intent="discover", product="samsung tv 55 inch", choice="2", sort="rating")),
        ("iphone 16 price", dict(intent="product", product="iphone 16", choice="1")),
    ],
    "place and cheapest": [
        ("cheapest iphone 16 128gb black in dubai", dict(intent="product", product="iphone 16 128gb black", country="AE", sort="price")),
        ("cheapest iphone 16", dict(intent="product", product="iphone 16", sort="price")),
        ("iphone 16 cheapest price", dict(product="iphone 16", sort="price")),
        ("iphone 16 lowest price", dict(product="iphone 16", sort="price")),
        ("lowest price of ps5", dict(product="ps5", sort="price")),
        ("best price for ps5", dict(product="ps5", sort="price")),
        ("cheapest laptop", dict(intent="discover", product="laptop", sort="price")),
        ("iphone 16 in usa", dict(product="iphone 16", country="US", currency="USD")),
        ("iphone 16 in the uk", dict(product="iphone 16", country="GB", currency="GBP")),
        ("iphone 16 in abu dhabi", dict(product="iphone 16", country="AE", currency="AED")),
        ("iphone 16 in india", dict(product="iphone 16", country="IN")),
        ("iphone 16 price in india", dict(product="iphone 16", country="IN")),
        ("best phone in dubai under 900", dict(intent="discover", product="phone", country="AE", max_price=900, currency="AED")),
        ("ps5 in london under £400", dict(product="ps5", country="GB", max_price=400, currency="GBP")),
        ("phone under $300", dict(max_price=300, currency="USD", country=None)),
        ("phone under AED 900", dict(max_price=900, currency="AED")),
        ("phone under 900 dirhams", dict(max_price=900, currency="AED")),
        ("iphone 16 in france", dict(product="iphone 16", country=None)),
        ("nike shoes in germany", dict(product="nike shoes", country=None)),
    ],
    "date": [
        ("laptop by friday", dict(intent="discover", product="laptop", date=FRIDAY)),
        ("laptop by next monday", dict(product="laptop", date=next_day(0))),
        ("laptop before 25 december", dict(product="laptop", date=next_date(25, 12))),
        ("laptop by 14th feb", dict(product="laptop", date=next_date(14, 2))),
        ("laptop by march 3", dict(product="laptop", date=next_date(3, 3))),
        ("laptop by tomorrow", dict(product="laptop", date=(date.today() + timedelta(days=1)).isoformat())),
        ("laptop within 5 days", dict(product="laptop", date=(date.today() + timedelta(days=5)).isoformat())),
        ("iphone 16 delivered by sunday", dict(intent="product", product="iphone 16", date=next_day(6))),
        ("case by spigen", dict(product="case by spigen", date=None)),
        ("i need shoes by saturday under 2000", dict(product="shoes", max_price=2000, date=next_day(5))),
    ],
    "typo": [
        ("lapto", dict(intent="discover", product="laptop", category="laptop")),
        ("samsng phone under 15k", dict(intent="discover", product="samsung phone", brand="Samsung")),
        ("best hedphones under 2000", dict(intent="discover", category="headphones")),
        ("smartphne under 15000", dict(intent="discover", category="phone")),
        ("refrigrator under 20k", dict(intent="discover", category="refrigerator")),
        ("best keybord", dict(intent="discover", product="keyboard")),
        ("samsng galaxy s24", dict(intent="product", product="samsng galaxy s24")),
        ("iphne 16 under 60000", dict(intent="product", product="iphne 16", max_price=60000)),
        ("fitbit charge under 10000", dict(product="fitbit charge")),
    ],
    "hinglish": [
        ("20000 ke andar phone", dict(intent="discover", product="phone", max_price=20000)),
        ("phone 20000 ke andar", dict(intent="discover", product="phone", max_price=20000)),
        ("20k se kam ka laptop", dict(intent="discover", product="laptop", max_price=20000)),
        ("15000 tak ka phone", dict(intent="discover", product="phone", max_price=15000)),
        ("15 hazar tak ka phone", dict(intent="discover", product="phone", max_price=15000)),
        ("sasta phone", dict(intent="discover", product="phone", sort="price")),
        ("sabse sasta iphone 16", dict(intent="product", product="iphone 16", sort="price")),
        ("accha camera wala phone 20k tak", dict(intent="discover", product="phone", features=["accha camera"])),
        ("mujhe laptop chahiye 50000 tak", dict(intent="discover", product="laptop", max_price=50000)),
    ],
    "unclear": [
        ("1.5 lakh", dict(intent="unclear", max_price=150000)), ("20k", dict(intent="unclear", max_price=20000)),
        ("20000", dict(intent="unclear")), ("under 20000", dict(intent="unclear", max_price=20000)),
        ("cheapest", dict(intent="unclear")), ("in dubai", dict(intent="unclear", country="AE")), ("", dict(intent="unclear")),
        ("by friday", dict(intent="unclear", date=FRIDAY)),
    ],
}


def find_wrong(text, expected):
    """What is different from the expected answer? '' = all good."""
    wish = understand(text)
    return ", ".join(f"{name} is {wish[name]!r}, not {value!r}" for name, value in expected.items() if wish[name] != value)


def test_plain_names_stay_unchanged():
    wrong = [text for text in PLAIN if understand(text)["intent"] not in ("product", "link") or understand(text)["product"] != text
             or understand(text)["max_price"] or understand(text)["min_price"] or understand(text)["country"]]
    print(f"     plain names and links: {len(PLAIN) - len(wrong)} of {len(PLAIN)}")
    assert not wrong, wrong


def test_wishes():
    all_wrong = []
    for kind, sentences in SENTENCES.items():
        wrong = [f"\n       {text!r}: {problem}" for text, expected in sentences if (problem := find_wrong(text, expected))]
        print(f"     {kind}: {len(sentences) - len(wrong)} of {len(sentences)}")
        all_wrong += wrong
    assert not all_wrong, "".join(all_wrong)


def test_notes_chips_and_question():
    wish = understand("gift for mom under 2k by friday")
    assert "Delivery date depends on your PIN code. Check it on the shop page." in wish["notes"]
    assert {"name": "Budget", "text": "Under ₹2,000"} in wish["chips"]
    assert "address" in " ".join(understand("laptop in uk by friday")["notes"])
    assert "Matched by search and ratings, we cannot test the camera." in understand("phone with good camera")["notes"]
    assert "France" in understand("iphone 16 in france")["notes"][0]
    assert "budget is not used" in understand("phone under $300")["notes"][0]
    assert not understand("phone under $300", "US")["notes"]
    assert "₹1,50,000" in understand("1.5 lakh")["question"] and not understand("laptop")["question"]
    assert understand("see this https://amzn.in/d/abc")["product"] == "https://amzn.in/d/abc"
    assert understand("mug under 4", "US")["max_price"] is None and understand("mug under 20", "US")["max_price"] == 20
    assert understand("phone under 300", "US")["currency"] == "USD" and understand(None)["intent"] == "unclear"


def test_long_and_strange_texts():
    """Nothing that you can type may crash, or take long."""
    start = time.time()
    for part in ("a ", "1", "under ", "good camera ", "one ", "reviews and ", "20k to ", "₹", "(", "by friday ", "vs ", "\x00", "फोन "):
        for size in (290, 5000):
            understand((part * size)[:size])
    assert understand("a " * 2500)["intent"] == "product"
    assert time.time() - start < 5


# =====================================================================
# 3. DISCOVERY, with made-up answers
# =====================================================================
def offer(title, price, rating=None, rating_count=0, currency="INR", **more):
    return {"title": title, "url": "https://shop.in/x", "seller": "Shop", "price": price, "currency": currency, "mrp": None,
            "stock": "Unknown", "rating": rating, "rating_count": rating_count, "source": "Serper", "group": "Google Shopping", **more}


def discover_with(offers, text, level="medium", country="IN", page=("", "refused (503)")):
    """Run find_candidates without internet. Returns (products, how the API was called, links that were read)."""
    calls, links = [], []

    def find_offers(*arguments):
        calls.append(arguments)
        return offers

    def read(link, country):
        links.append(link)
        return page

    def read_with_browser(browser, wanted, country):
        links.extend(wanted)
        return {link: page for link in wanted}

    discover.cache.clear()
    with patch.object(search_apis, "find_offers", find_offers), patch.object(pc, "download_fast", read), \
            patch.object(discover, "sync_playwright"), patch.object(pc, "download_many_with_browser", read_with_browser):
        return discover.find_candidates(understand(text, country), level, country, log=lambda message: None), calls, links


OFFERS = [
    offer("Samsung Galaxy M35 5G (Blue, 128 GB)", 14999, 4.2, 9000, image="https://img/1.jpg"),
    offer("Samsung Galaxy M35 5G Mobile (Grey, 256 GB)", 16999, 4.2, 9000),
    offer("Redmi 13C (Black, 128 GB)", 8999, 4.0, 20000),
    offer("Realme P9 Pro 5G", 19999, 5.0, 2),
    offer("OnePlus 13", 62999, 4.8, 5000),                      # too expensive
    offer("Back Cover for Samsung Galaxy M35", 299, 4.5, 700),
    offer("Tempered Glass for Redmi 13C", 199, 4.6, 700),
    offer("Samsung Galaxy S20 (Refurbished)", 12999, 4.4, 800),
    offer("Vivo T3x 5G", None, 4.4, 800),                       # no price
    offer("Poco C75", 90, 4.4, 800, currency="USD"),            # other money
]


def test_discover_with_api():
    products, calls, links = discover_with(OFFERS, "phone with good camera under 20k")
    assert [item["title"][:13] for item in products] == ["Samsung Galax", "Redmi 13C (Bl", "Realme P9 Pro"], products
    assert set(products[0]) == {"title", "price", "currency", "price_text", "rating", "rating_count", "source", "url", "image"}
    assert products[0]["price_text"] == "₹14,999" and products[0]["image"] == "https://img/1.jpg"
    query, names, _, use_all, country = calls[0]
    assert query == "phone good camera under 20000" and use_all is False and country == "IN" and not links
    assert names == {"Google Shopping": pc.LEVEL_APIS["medium"]["Google Shopping"]}


def test_discover_sort_brand_and_accessory():
    products, _, _ = discover_with(OFFERS, "cheapest phone under 20k")
    assert [item["price"] for item in products] == [8999, 14999, 19999]
    products, _, _ = discover_with(OFFERS, "samsung phone under 20k")
    assert [item["price"] for item in products] == [14999]
    products, _, _ = discover_with(OFFERS, "best phone cover under 500")
    assert [item["price"] for item in products] == [299]


def test_same_model():
    assert discover.is_same_model("Samsung Galaxy M35 5G (Blue, 128 GB)", "Samsung Galaxy M35 5G Daybreak Blue, 256 GB")
    assert not discover.is_same_model("Apple iPhone 16 (Black)", "Apple iPhone 16 Pro (Black)")
    assert not discover.is_same_model("Apple iPhone 16 (Black)", "Apple iPhone 15 (Black)")
    assert not discover.is_same_model("Puma Mens Sneakers, White", "Puma Mens Sneakers, Leather Sole")
    many = [offer(f"Redmi A{number}", 9000 + number, 4.0, 100) for number in range(30)]
    assert len(discover_with(many, "phone under 20k")[0]) == 10


def card(asin, title, price="", rating="", count="", advert=False, old_price="", brand=""):
    """One product of a made-up Amazon results page."""
    label = '<span class="puis-sponsored-label-text">Sponsored</span>' if advert else ""
    old = f'<span class="a-price a-text-price" data-a-strike="true"><span class="a-offscreen">{old_price}</span></span>' if old_price else ""
    now = f'<span class="a-price"><span class="a-offscreen">{price}</span><span aria-hidden="true">{price}</span></span>' if price else ""
    stars = (f'<i class="a-icon a-icon-star-mini"><span class="a-icon-alt">{rating} out of 5 stars</span></i>'
             f'<a aria-label="{count} ratings" href="/x/dp/{asin}#customerReviews"><span>({count})</span></a>') if rating else ""
    return (f'<div data-asin="{asin}" data-component-type="s-search-result" class="s-result-item">{label}'
            f'<img class="s-image" src="https://m.media-amazon.com/{asin}.jpg">{f"<h2><span>{brand}</span></h2>" if brand else ""}'
            f'<a href="/x/dp/{asin}/ref=sr_1_1"><h2 aria-label="{title}"><span>{title}</span></h2></a>{stars}{old}{now}</div>')


AMAZON = "<html><title>Amazon.in : phone</title>" + "".join([
    card("B0AAAAAAA1", "Advert Phone X1", "₹9,999", "4.9", "9,999", advert=True),
    card("B0AAAAAAA2", "Redmi 13C (Black, 128GB)", "₹8,999", "4.0", "20,123", old_price="₹11,999"),
    card("B0AAAAAAA3", "Samsung Galaxy M35 5G (Blue, 128GB)", "₹14,999", "4.2", "9,001"),
    card("B0AAAAAAA4", "Sold Out Phone Z9"),
    card("B0AAAAAAA5", "T3x 5G", "₹13,499", brand="Vivo"),
    card("B0AAAAAAA6", "Back Cover for Redmi 13C", "₹199", "4.1", "50"),
]) + "</html>"


def test_discover_with_amazon():
    products, calls, links = discover_with([], "phone under 20k", "low", page=(AMAZON, ""))
    assert not calls and links == ["https://www.amazon.in/s?k=phone+under+20000&rh=p_36%3A-2000000"]
    assert [item["title"][:13] for item in products] == ["Samsung Galax", "Redmi 13C (Bl", "Vivo T3x 5G"], products
    redmi = products[1]
    assert (redmi["price"], redmi["rating"], redmi["rating_count"]) == (8999, 4.0, 20123)
    assert redmi["url"] == "https://www.amazon.in/dp/B0AAAAAAA2" and redmi["source"] == "amazon.in" and redmi["image"].endswith("A2.jpg")

    products, calls, links = discover_with([], "phone under 20k", "high", page=(AMAZON, ""))        # the API found nothing
    assert calls and len(links) == 1 and len(products) == 3


def test_discover_refused():
    """Amazon says no: an honest empty list, and it is not saved."""
    products, _, links = discover_with([], "phone under 20k", "low")
    assert products == [] and len(links) == 2 and not discover.cache


def test_discover_other_country():
    products, calls, _ = discover_with([offer("Galaxy A16", 199, 4.4, 900, "USD")], "phone under $300", country="US")
    assert calls[0][4] == "US" and products[0]["price_text"] == "$199"
    products, calls, _ = discover_with([offer("Galaxy A16", 699, 4.4, 900, "AED")], "phone in dubai under 900")
    assert calls[0][4] == "AE" and products[0]["price_text"] == "AED 699"
    _, calls, _ = discover_with(OFFERS, "phone under $300")                                         # dollars, but shops in India
    assert calls[0][0] == "phone"


def test_cache():
    with patch.object(search_apis, "find_offers", side_effect=[OFFERS, AssertionError("asked twice")]):
        discover.cache.clear()
        wish = understand("phone under 20k")
        first = discover.find_candidates(wish, "medium", log=lambda message: None)
        assert first and first == discover.find_candidates(wish, "medium", log=lambda message: None)


def test_gift_ideas():
    for text, idea in (("gift for mom under 2k", "handbag"), ("gift for my dad", "wallet"), ("gift for kids", "board game"), ("gift under 500", "perfume")):
        ideas = discover.gift_ideas(understand(text))
        assert idea in ideas and 4 <= len(ideas) <= 6, text
    wish = discover.choose_gift(understand("gift for mom under 2k"), "handbag")
    assert discover.make_query(wish, "INR") == "handbag under 2000"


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
