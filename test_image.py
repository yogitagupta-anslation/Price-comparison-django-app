"""
Tests for the image search. The photos and the answers of Google Lens are made up, so no internet is needed.

Run:  python test_image.py
"""

import io
import struct
import tempfile
import warnings
import zlib
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

import price_compare as pc
from comparison import image_search as photos
from comparison import search_apis as apis

pc.DEBUG = False
warnings.simplefilter("ignore", Image.DecompressionBombWarning)
TEST_FOLDER = Path(tempfile.mkdtemp())
apis.KEYS_FILE = TEST_FOLDER / ".env.local"         # never touch your real keys
apis.HITS_FILE = TEST_FOLDER / "api_hits.json"
apis.KEYS = {}
apis.requests.request = None                        # a forgotten fake answer gives an error, not a real call

SONY = "4548736132566"
quiet = lambda message: None
photos.wiki.find = photos.wiki.find_barcode = lambda text: {}            # no internet
photos.looks.find = lambda *arguments: ("", [])


class Upload(io.BytesIO):
    """Looks like a file that Django received."""
    @property
    def size(self):
        return len(self.getvalue())


def picture(size=(400, 300), colour="red", kind="JPEG", mode="RGB", **options):
    file = Upload()
    Image.new(mode, size, colour).save(file, kind, **options)
    file.seek(0)
    return file


def barcode_picture(kind="EAN13", text=SONY):
    import numpy
    import zxingcpp
    code = zxingcpp.create_barcode(text, getattr(zxingcpp.BarcodeFormat, kind))
    image = Image.fromarray(numpy.array(zxingcpp.write_barcode_to_image(code, scale=4))).convert("RGB")
    page = Image.new("RGB", (900, 600), "white")
    page.paste(image, (100, 100))
    return page


def as_upload(image):
    file = Upload()
    image.save(file, "PNG")
    file.seek(0)
    return file


def problem(function, *arguments):
    try:
        function(*arguments)
    except photos.PhotoError as error:
        return str(error)
    return ""


def lens(*rows):
    """('Sony XM5', 'croma.com') -> what Google Lens gives"""
    return [{"position": number, "title": title, "link": f"https://www.{site}/p/{number}", "source": site,
             "thumbnail": f"https://img.test/{number}.jpg"} for number, (title, site) in enumerate(rows, 1)]


def titles(candidates):
    return [candidate["title"] for candidate in candidates]


# ---------- The photo ----------
def test_wrong_files():
    assert "JPEG, PNG or WebP" in problem(photos.clean_photo, Upload(b"hello"))
    assert "JPEG, PNG or WebP" in problem(photos.clean_photo, picture(kind="GIF"))
    assert "JPEG, PNG or WebP" in problem(photos.clean_photo, Upload(b"<svg xmlns='http://www.w3.org/2000/svg'/>"))
    assert "JPEG, PNG or WebP" in problem(photos.clean_photo, Upload(picture().getvalue()[:600]))     # cut in half
    assert "empty" in problem(photos.clean_photo, Upload(b""))


def test_too_large():
    assert "8 MB" in problem(photos.clean_photo, Upload(b"x" * (photos.MAX_FILE + 1)))
    no_size = io.BytesIO(b"x" * (photos.MAX_FILE + 1))          # a file that does not tell its size
    assert "8 MB" in problem(photos.clean_photo, no_size)


def png_header(width, height):
    """A tiny PNG that says it is a giant picture."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b""))


def test_bomb():
    for side in (7000, 11000, 60000):           # over our limit, over Pillow's warning, over Pillow's error
        assert "too many pixels" in problem(photos.clean_photo, Upload(png_header(side, side))), side


def test_formats_and_size():
    for kind in ("JPEG", "PNG", "WEBP"):
        photo = Image.open(io.BytesIO(photos.clean_photo(picture((3000, 1500), kind=kind))))
        assert photo.format == "JPEG" and photo.size == (1100, 550)
    noise = Image.effect_noise((2500, 2500), 100).convert("RGB")        # the hardest picture to make small
    assert len(photos.make_upload(noise)) < 480_000
    assert photos.open_photo(picture((3600, 1800))).size == (3000, 1500)
    for mode, colour in (("CMYK", 0), ("L", 9), ("P", 1)):
        assert photos.clean_photo(picture(mode=mode, colour=colour, kind="PNG" if mode == "P" else "JPEG"))


def test_upright_and_no_gps():
    exif = Image.Exif()
    exif[0x0112] = 6                                    # the phone was turned
    exif[0x010F] = "SecretPhone"
    exif.get_ifd(0x8825)[2] = (28.0, 36.0, 50.0)        # GPS
    file = picture((400, 200), exif=exif, comment=b"SecretComment")
    assert b"SecretPhone" in file.getvalue() and Image.open(file).getexif().get_ifd(0x8825)
    file.seek(0)
    photo = photos.clean_photo(file)
    result = Image.open(io.BytesIO(photo))
    assert result.size == (200, 400)
    assert not result.getexif() and b"Exif" not in photo and b"Secret" not in photo


def test_transparent_is_white():
    photo = Image.open(io.BytesIO(photos.clean_photo(picture(kind="PNG", mode="RGBA", colour=(0, 0, 0, 0)))))
    assert min(photo.getpixel((10, 10))) > 250


# ---------- Barcode ----------
def test_read_barcode():
    assert photos.read_barcode(barcode_picture()) == SONY
    assert photos.read_barcode(barcode_picture().rotate(90, expand=True)) == SONY
    assert photos.read_barcode(barcode_picture("EAN8", "96385074")) == "96385074"
    assert photos.read_barcode(barcode_picture("UPCA", "036000291452")).lstrip("0") == "36000291452"
    assert photos.read_barcode(barcode_picture("QRCode", "https://example.com")) == ""
    assert photos.read_barcode(barcode_picture("Code128", SONY)) == ""
    assert photos.read_barcode(Image.new("RGB", (300, 300), "white")) == ""
    with patch.dict("sys.modules", {"zxingcpp": None}):         # not installed
        assert photos.read_barcode(Image.new("RGB", (300, 300))) == ""


def test_two_barcodes():
    both = Image.new("RGB", (900, 1200), "white")
    both.paste(barcode_picture(), (0, 0))
    both.paste(barcode_picture(text="4006381333931"), (0, 600))
    assert photos.read_barcode(both) == ""


def test_check_digit():
    assert photos.is_barcode(SONY) and photos.is_barcode("96385074")
    assert not photos.is_barcode("4548736132567") and not photos.is_barcode("0000000000000") and not photos.is_barcode("abc")


def barcode_name(*rows):
    results = [{"title": title, "href": f"https://{site}/x", "body": body} for title, site, body in rows]
    with patch.object(pc, "run_searches", lambda searches, *more, **others: [results, []]):
        return photos.name_of_barcode(SONY, "IN", quiet)


def test_name_of_barcode():
    name = barcode_name(("Sony WH-1000XM5 Headphones, Black", "shop-a.in", f"EAN {SONY}"),
                        ("SONY WH1000XM5 Headphones Black | Shop B", "shop-b.com", f"code {SONY}"),
                        ("Barcode lookup", "codes.com", SONY))
    assert "1000xm5" in pc.clean(name) and "black" in pc.words(name), name
    assert barcode_name(("Sony WH-1000XM5", "shop-a.in", SONY), ("Sony WH-1000XM5", "shop-a.in", SONY)) == ""    # one website
    assert barcode_name(("Sony WH-1000XM5", "a.in", ""), ("Sony WH-1000XM5", "b.in", "")) == ""                  # number not there
    assert barcode_name(("Sony WH-1000XM5", "ebay.com", SONY), ("Sony WH-1000XM5", "ebay.co.uk", SONY)) == ""    # both are eBay
    assert barcode_name() == ""


# ---------- Text ----------
def test_read_text():
    class Answer:
        boxes = [[(0, 0), (9, 0), (9, 5), (0, 5)], [(0, 9), (9, 9), (9, 60), (0, 60)], [(0, 0), (1, 0), (1, 99), (0, 99)]]
        txts, scores = ("small", "SONY", "blur"), (0.9, 0.95, 0.2)
    with patch.object(photos, "ocr_engine", lambda image: Answer):
        assert photos.read_text(None) == ["SONY", "small"]
    with patch.object(photos, "ocr_engine", lambda image: 1 / 0):
        assert photos.read_text(None) == []
    with patch.object(photos, "ocr_engine", None), patch.dict("sys.modules", {"rapidocr": None}):
        assert photos.read_text(None) == []


def test_name_from_text():
    assert photos.name_from_text(["SONY", "₹29,990", "WH-1000XM5", "www.sony.in"]) == "SONY WH-1000XM5"
    assert photos.name_from_text(["SONY"]) == "" and photos.name_from_text([]) == ""


# ---------- Google Lens ----------
def test_clean_title():
    for title, shop, wanted in [
        ("Amazon.in: Buy Sony WH-1000XM5 Headphones Online at Best Price in India", "Amazon.in", "Sony WH-1000XM5 Headphones"),
        ("Sony - WH-1000XM5 | Sony Store", "Sony", "Sony | WH-1000XM5"),
        ("Puma Smashic Sneakers - Flipkart.com", "Flipkart", "Puma Smashic Sneakers"),
        ("New Balance 550 Shoes ₹12,999", "", "New Balance 550 Shoes"),
        ("EAN 5449000000996 - Coca Cola 33cl", "", "Coca Cola 33cl"),
        ("LAKMÉ® Peach Milk Gel", "", "LAKME Peach Milk Gel"),
        (None, "", ""),
    ]:
        assert photos.clean_title(title, shop) == wanted, photos.clean_title(title, shop)


def test_drop_details():
    assert photos.drop_details("Apple iPhone 16 5G 128 GB Black", set()) == "Apple iPhone 16 5G"
    assert photos.drop_details("Apple iPhone 16 128GB Black", {"128gb"}) == "Apple iPhone 16 128GB"
    assert photos.drop_details("Black+Decker Drill 550 Watt", set()) == "Black+Decker Drill"
    assert photos.drop_details("Sony WH-1000XM5 in Silver", set()) == "Sony WH-1000XM5"


PHONES = lens(("Apple iPhone 16 (Black, 128 GB)", "flipkart.com"), ("iPhone 16 128GB: 5G Mobile Phone; Black", "amazon.in"),
              ("Apple iPhone 16 Pro (256 GB)", "croma.com"), ("Apple iPhone 16 Back Cover", "covers.in"),
              ("Refurbished Apple iPhone 16", "cashify.in"), ("Apple iPhone 16 review", "blog.com"),
              ("Apple iPhone 16 unboxing", "youtube.com"), ("Apple iPhone 15", "vijaysales.com"),
              ("Apple iPhone 16 Teal", "jiomart.com"), (None, "empty.com"))


def test_grouping():
    found = photos.make_candidates(PHONES, [], "")
    assert titles(found) == ["Apple iPhone 16", "Apple iPhone 16 Pro", "Apple iPhone 15"], found
    assert found[0] == {"title": "Apple iPhone 16", "reason": "Seen on 3 websites", "image": "https://img.test/1.jpg"}
    assert found[1]["reason"] == "Seen on 1 website"


def test_proved_details():
    assert titles(photos.make_candidates(PHONES, ["iPhone 16", "128 GB"], ""))[0] == "Apple iPhone 16 128GB"
    assert titles(photos.make_candidates(PHONES, ["512GB"], ""))[0] == "Apple iPhone 16"       # no title says 512


def test_text_helps():
    shoes = lens(("Puma Smashic Sneakers", "a.in"), ("Puma Palermo Sneakers", "b.in"))
    assert titles(photos.make_candidates(shoes, [], ""))[0] == "Puma Smashic Sneakers"
    assert titles(photos.make_candidates(shoes, ["PALERMO"], ""))[0] == "Puma Palermo Sneakers"


def test_photo_of_an_accessory():
    chargers = lens(("Anker 20W USB C Charger", "a.in"), ("Anker 20W Charger USB C", "b.in"), ("Used Anker Charger", "c.in"))
    assert "Charger" in titles(photos.make_candidates(chargers, [], ""))[0]


def test_max_five_and_safe_images():
    many = lens(*[(f"{brand} Kettle", f"{brand}.in") for brand in ("Philips", "Prestige", "Bajaj", "Havells", "Milton", "Pigeon")])
    many[0]["thumbnail"] = "javascript:alert(1)"
    found = photos.make_candidates(many, ["Hello", "Kettle"], "Sony WH-1000XM5")
    assert len(found) == 5 and found[0]["reason"] == "Barcode" and found[1]["image"] == ""
    assert "Text on the box" in [candidate["reason"] for candidate in found]
    assert photos.make_candidates([], [], "") == []


# ---------- Gemini ----------
def gemini(name, photo=b"jpeg"):
    """What vision.ask() says if Gemini answers this. Returns (name, what we sent)."""
    sent = []
    text = name if name.startswith("{") else photos.vision.json.dumps({"name": name})
    reply = {"steps": [{"type": "thought"}, {"type": "model_output", "content": [{"type": "text", "text": text}]}]}
    with patch.dict(apis.KEYS, {"GEMINI_API_KEY": "test-gemini-key"}), patch.object(apis, "call", lambda *more, **options: sent.append(options) or reply):
        return photos.vision.ask(photo, lambda line: None), sent


def test_gemini():
    name, sent = gemini("Sony WH-1000XM5 headphones")
    assert name == "Sony WH-1000XM5 headphones" and sent[0]["json"]["store"] is False and sent[0]["json"]["input"][1]["data"] == "anBlZw=="
    for bad in ("", "see https://evil.com now", "www.evil.in", "{broken", '{"name": 5}', '{"other": ""}'):
        assert gemini(bad)[0] == "", bad
    assert len(gemini("word " * 50)[0].split()) == 10
    with patch.object(apis, "call", lambda *more, **options: 1 / 0), patch.dict(apis.KEYS, clear=True):
        assert photos.vision.ask(b"jpeg", print) == ""                    # no key, so no call


def test_gemini_problems():
    url = photos.vision.URL
    for number, text, kind in ((429, '{"error": {"code": "quota_exceeded"}}', "finished"), (429, '{"error": {"code": "rate_limit_exceeded"}}', "busy"),
                               (401, '{"error": {"code": "authentication"}}', "invalid"), (400, "API key not valid", "invalid")):
        assert apis.find_problem(url, number, text).kind == kind, text


def test_place_of_the_guess():
    found = [{"title": "Nike Air Max 90 Sneakers", "link": "https://shop.in/a", "thumbnail": "https://x.bing.net/1", "score": 0.9},
             {"title": "Puma Smashic Sneakers", "link": "https://shop.in/b", "thumbnail": "https://x.bing.net/2", "score": 0.9}]
    look = lambda guess, text=(), barcode="", pictures=found: photos.make_candidates([], list(text), barcode, {}, pictures, guess)
    names = look("Adidas Samba OG shoes", ["hello"])
    assert len(names) == 3 and (names[0]["title"], names[0]["reason"]) == ("Adidas Samba OG shoes", "AI guess")
    names = look("Puma Smashic Sneakers", ["hello"])
    assert len(names) == 2 and (names[0]["title"], names[0]["reason"]) == ("Puma Smashic Sneakers", "AI guess, others agree")
    names = look("Puma Smashic Sneakers")             # no text, so the pictures were searched with the name of Gemini
    assert [name["reason"] for name in names] == ["AI guess, similar pictures found"]
    names = look("Sony WH-1000XM5 headphones", ["SONY", "WH-1000XM5"])
    assert names[0]["reason"] == "AI guess, fits the box" and len(names) == 3
    nike = [{"title": "Nike Air Max 90 Trainers Pure Platinum Gorge Green", "link": "https://shop.in/a", "thumbnail": "https://x.bing.net/1", "score": 0.9}]
    names = look("Nike Air Max 90 sneakers", ["hello"], pictures=nike)
    assert (names[0]["title"], names[0]["reason"], names[0]["image"]) == ("Nike Air Max 90 sneakers", "AI guess, others agree", "https://x.bing.net/1")
    assert look("Nike Air Max 95 sneakers", ["hello"], pictures=nike)[0]["reason"] == "AI guess"
    assert look("Converse Chuck Taylor All Star sneakers", ["ALLASTAR", "CONVERSE"])[0]["title"].startswith("Converse Chuck")       # a real answer
    for guess, text in (("Sony WH-1000XM4 headphones", ["SONY", "WH-1000XM5"]), ("iPhone 15", ["iPhone 16"])):
        assert look(guess, text)[-1]["reason"] == "AI guess", guess
    dial = ["SPLIT RESET", "G-SHOCK", "19 90", "SHOCK RESIST", "1/1000", "WR20BAR", "CASIO"]           # a real watch
    for guess, text in (("Casio G-Shock GA-100 watch", dial), ("Sony WH-1000XM5", ["SONY WH-1000XM5"]), ("iPhone 16", ["iPhone 16"])):
        assert look(guess, text)[0]["title"] == guess
    assert look("Bose QC45", barcode="Sony WH-1000XM5", pictures=[])[0]["reason"] == "Barcode"
    assert [name["reason"] for name in look("white shoes", pictures=[])] == ["AI guess"] and look("", pictures=[]) == []


# ---------- All together ----------
class FakeSerpApi:
    """Every uploaded photo belongs to the key that uploaded it. finished = keys without credits."""
    def __init__(self, finished=()):
        self.calls, self.finished = [], finished

    def __call__(self, method, url, **options):
        key = (options.get("data") or options.get("params"))["api_key"]
        self.calls.append((method, url, key, options))
        if url.endswith("/image"):
            return {"image_id": f"photo of {key}"}
        assert options["params"]["image_id"] == f"photo of {key}"
        if key in self.finished:
            raise apis.ApiError("no credits left (429)", "finished")
        return {"visual_matches": PHONES}


def identify(server, image=None, text=(), country="IN", level="ultra"):
    """Returns (answer or the error text, all log lines)."""
    lines = []
    with patch.object(apis, "call", server), patch.object(photos, "read_text", lambda image: list(text)):
        try:
            return photos.identify(image or picture(), country, lines.append, level), "\n".join(lines)
        except photos.PhotoError as error:
            return str(error), "\n".join(lines)


def test_levels():
    """Every level asks more: low nothing, medium Wikipedia, high also the picture search, and only ultra Google Lens."""
    apis.KEYS["SERPAPI_API_KEY"] = "test-key-1234567"
    asked = []
    item = {"title": "Sony WH-1000XM5", "image": ""}
    found = [{"title": "Sony WH-1000XM5 Headphones", "link": "https://shop.in/a", "thumbnail": "https://x.bing.net/1", "score": 1.0}]
    with patch.object(photos.vision, "ask", lambda *arguments: asked.append("gemini") or "Sony WH-1000XM5"), \
            patch.object(photos.wiki, "find", lambda text: asked.append("wiki") or item), \
            patch.object(photos.looks, "find", lambda *arguments: asked.append("looks") or ("headphones", found)):
        for level, sources, lens in (("low", [], 0), ("medium", ["wiki"], 0), ("high", ["gemini", "looks", "wiki"], 0), ("ultra", ["gemini"], 2)):
            asked.clear()
            server = FakeSerpApi()
            answer, lines = identify(server, text=["SONY", "WH-1000XM5"], level=level)
            assert (sorted(asked), len(server.calls)) == (sources, lens), level
            assert answer["candidates"], level
        answer, lines = identify(FakeSerpApi(), text=["SONY", "WH-1000XM5"], level="medium")
        assert answer["candidates"][0]["reason"] == "Known by Wikipedia"


def test_only_the_kind_is_known():
    with patch.object(photos.looks, "find", lambda *arguments: ("sneakers", [])):
        message, lines = identify(FakeSerpApi(), level="high")
    assert message.startswith("This looks like: sneakers.")


def test_names_of_pictures():
    make = lambda title, site, score: {"title": title, "link": f"https://{site}/a", "thumbnail": "https://x.bing.net/1", "score": score}
    names = photos.names_of_pictures([make("Nike Air Force 1 07 White Sneakers", "a.in", 0.9), make("Puma Smashic Sneakers", "b.in", 1)])
    assert [(name, reason) for name, reason, image in names][0][1] == "Same picture" and "Puma" in names[0][0] and len(names) == 2


def test_clean_name_before_text():
    found = [{"title": "Maggi 2-Minute Masala Indian Noodles", "link": "https://shop.in/a", "thumbnail": "https://x.bing.net/1", "score": 0.89}]
    names = photos.make_candidates([], ["Masala", "2-Minute", "Noodles"], "", {}, found)
    assert titles(names) == ["Maggi 2-Minute Masala Indian Noodles"] and names[0]["reason"] == "Looks like your photo"


def test_model_number_finds_the_name():
    asked = []
    with patch.object(photos.wiki, "search_wikidata", lambda question: asked.append(question) or []):
        photos.wiki.ask_wikidata("WH-1000XM5 ANOS")
    assert asked[-1] == "WH-1000XM5"


def test_wikipedia_names():
    for title, text, answer in (("iPhone 16", "iPhone 16 128GB", True), ("IPhone 6", "iPhone 16", False), ("Sony", "SONY WH-1000XM5", False), ("DSEE", "SONY WH-1000XM5", False),
                                ("Sony WH-1000XM5 Noise-Canceling Headphones", "SONY WH-1000XM5", True), ("Sony WH-1000XM4", "SONY WH-1000XM5", False)):
        assert photos.wiki.is_same_name(title, text) == answer, title
    with patch.object(photos.wiki.requests, "get", side_effect=photos.wiki.requests.ConnectionError):
        assert photos.wiki.ask("https://www.wikidata.org") == {}            # Wikimedia is busy: go on without it


def test_only_pictures_of_bing():
    with patch.object(photos.looks.requests, "get") as get:
        for address in ("https://evil.com/a.jpg", "http://127.0.0.1/a", "https://bing.net.evil.com/a", ""):
            assert photos.looks.download_picture({"thumbnail": address}) is None
        assert not get.called


def test_identify():
    apis.KEYS["SERPAPI_API_KEY"] = "test-key-1234567"
    server = FakeSerpApi()
    answer, lines = identify(server, text=["iPhone"], country="GB")
    assert titles(answer["candidates"])[0] == "Apple iPhone 16" and answer["seen_text"] == "iPhone"
    (method, url, _, options), (method_2, url_2, _, options_2) = server.calls
    assert (method, url) == ("POST", "https://serpapi.com/image") and options["files"]["image"][1].startswith(b"\xff\xd8")
    assert (method_2, url_2) == ("GET", "https://serpapi.com/search")
    assert options_2["params"]["engine"] == "google_lens" and options_2["params"]["country"] == "gb"
    assert "test-key" not in lines and "xff" not in lines and "your photo" in lines


def test_barcode_skips_lens():
    apis.KEYS["SERPAPI_API_KEY"] = "test-key-1234567"
    server = FakeSerpApi()
    with patch.object(photos, "name_of_barcode", lambda *more: "Sony WH-1000XM5"):
        answer, lines = identify(server, as_upload(barcode_picture()))
    assert answer["candidates"] == [{"title": "Sony WH-1000XM5", "reason": "Barcode", "image": ""}] and not server.calls


def test_no_key():
    server = FakeSerpApi()
    message, lines = identify(server)
    assert "type the product name" in message and "not available" in message and not server.calls
    answer, lines = identify(server, text=["SONY", "WH-1000XM5"])
    assert answer["candidates"] == [{"title": "SONY WH-1000XM5", "reason": "Text on the box", "image": ""}]


def test_finished():
    apis.KEYS["SERPAPI_API_KEY"] = "test-key-1234567"
    message, lines = identify(FakeSerpApi(finished=["test-key-1234567"]))
    assert "type the product name" in message and "test-key" not in message + lines


def test_next_key_uploads_again():
    """A photo that was uploaded with key 1 cannot be used with key 2."""
    apis.KEYS.update({"SERPAPI_API_KEY": "first-key-123", "SERPAPI_API_KEY_2": "second-key-123"})
    server = FakeSerpApi(finished=["first-key-123"])
    answer, lines = identify(server)
    assert titles(answer["candidates"])[0] == "Apple iPhone 16"
    assert [(method, key) for method, url, key, options in server.calls] == [
        ("POST", "first-key-123"), ("GET", "first-key-123"), ("POST", "second-key-123"), ("GET", "second-key-123")]
    assert "first-key" not in lines and "second-key" not in lines


if __name__ == "__main__":
    tests = [(name, test) for name, test in list(globals().items()) if name.startswith("test_")]
    failed = 0
    for name, test in tests:
        apis.KEYS.clear()
        try:
            test()
            print("PASS", name)
        except Exception as error:
            failed += 1
            print("FAIL", name, type(error).__name__, error)
    print(f"{len(tests) - failed} of {len(tests)} tests passed")
    raise SystemExit(failed > 0)
