"""Tests for typed Hindi, Arabic and Hinglish.   Run:  python test_languages.py"""

from comparison.intent import understand
from comparison.languages import to_english

WISHES = {      # what you type: (intent, product, lowest price, highest price, choice)
    "20 हजार के अंदर अच्छा फोन": ("discover", "phone", None, 20000, None),
    "20 हज़ार के अंदर फ़ोन": ("discover", "phone", None, 20000, None),
    "बीस हजार से कम का फोन दिखाओ": ("discover", "phone", None, 20000, None),
    "मुझे ५०००० रुपये तक का लैपटॉप चाहिए": ("discover", "laptop", None, 50000, None),
    "एक लाख के नीचे लैपटॉप": ("discover", "laptop", None, 100000, None),
    "10000 से ज्यादा का फोन": ("discover", "phone", 10000, None, None),
    "सबसे सस्ता आईफोन 16": ("product", "iphone 16", None, None, None),
    "आईफोन 16 प्रो की कीमत": ("product", "iphone 16 pro", None, None, "1"),
    "सैमसंग गैलेक्सी s24": ("product", "samsung galaxy s24", None, None, None),
    "सोनी wh-1000xm5 का रिव्यू": ("reviews", "sony wh-1000xm5", None, None, "2"),
    "फोन": ("discover", "phone", None, None, None),
    "هاتف تحت ٢٠٠٠ درهم": ("discover", "phone", None, 2000, None),
    "أفضل لابتوب أقل من 3000 درهم": ("discover", "laptop", None, 3000, None),
    "أرخص آيفون 16": ("product", "iphone 16", None, None, None),
    "ढाई हजार के अंदर फोन": ("discover", "phone", None, 2500, None),
    "डेढ़ लाख के अंदर लैपटॉप": ("discover", "laptop", None, 150000, None),
    "साढ़े तीन हजार तक का फोन": ("discover", "phone", None, 3500, None),
    "पैंतीस हजार तक का लैपटॉप": ("discover", "laptop", None, 35000, None),
    "तीन हजार पांच सौ के अंदर फोन": ("discover", "phone", None, 3500, None),
    "20 से 30 हजार के बीच फोन": ("discover", "phone", 20000, 30000, None),
    "10000 से 20000 तक का फोन": ("discover", "phone", 10000, 20000, None),
    "10000 और 20000 के बीच फोन": ("discover", "phone", 10000, 20000, None),
    "20 हजार में अच्छा फोन दिखाओ": ("discover", "phone", None, 20000, None),
    "20 हजार के बजट में फोन": ("discover", "phone", None, 20000, None),
    "आईफोन 16 की कीमत क्या है?": ("product", "iphone 16", None, None, "1"),
    "आईफोन 16 कितने का है": ("product", "iphone 16", None, None, "1"),
    "मुझे एक अच्छा फोन चाहिए": ("discover", "phone", None, None, None),
    "كم سعر آيفون 16؟": ("product", "iphone 16", None, None, "1"),
    "أفضل الهواتف تحت ٢٬٠٠٠ درهم": ("discover", "phone", None, 2000, None),
    "هاتف تحت ألفين درهم": ("discover", "phone", None, 2000, None),
    "هاتف بين 1000 و 2000 درهم": ("discover", "phone", 1000, 2000, None),
    "هاتف من 1000 إلى 2000 درهم": ("discover", "phone", 1000, 2000, None),
    "أريد هاتف": ("discover", "phone", None, None, None),
    "I want a camera phone": ("discover", "camera phone", None, None, None),
    "iphone 16 ka price batao": ("product", "iphone 16", None, None, "1"),
    "iphone 16 ka daam kya hai?": ("product", "iphone 16", None, None, "1"),
    "sony wh-1000xm5 kitne ka hai": ("product", "sony wh-1000xm5", None, None, "1"),
    "oneplus 13 ka review batao": ("reviews", "oneplus 13", None, None, "2"),
}
UNCHANGED = ["iphone 16", "Sony WH-1000XM5 Black", "ke andar", "4k tv", "Café crème 250 g", "फलाना s24", "ダイソン v11", "fisher price", "Is it good?", ""]


def test_wishes():
    wrong = []
    for text, right in WISHES.items():
        wish = understand(text)
        found = tuple(wish[name] for name in ("intent", "product", "min_price", "max_price", "choice"))
        if found != right:
            wrong.append(f"{text}: {found}, not {right}")
    assert not wrong, "\n     " + "\n     ".join(wrong)


def test_other_text_stays():
    wrong = [text for text in UNCHANGED if to_english(text) != text]
    assert not wrong, wrong


def test_links_stay():
    link = "https://www.amazon.in/फोन/dp/B09XS7JWHH"
    assert understand(link)["product"] == link


def test_twice_is_the_same():
    for text in WISHES:
        assert to_english(to_english(text)) == to_english(text), text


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
