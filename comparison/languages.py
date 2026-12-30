"""
Typed Hindi, Arabic and Hinglish become the English words that intent.py understands. No AI and no internet, only word lists.

    to_english("20 हजार के अंदर अच्छा फोन")      "20 thousand ke andar good phone"
    to_english("هاتف سامسونج تحت ٢٠٠٠ درهم")      "phone samsung under 2000 dirham"
    to_english("iphone 16 ka price batao")        "iphone 16 price"
    to_english("iphone 16")                       "iphone 16"

A word that is not in the lists stays as it is. To add a word, write it into HINDI or ARABIC.
Spoken words do not need this: the voice model (voice.py) writes English for every language.
Test it:  python test_languages.py
"""

import re
import unicodedata

# English: all words for it. The Hindi words for "under" stay behind the number, so intent.py gets its Hinglish words ("ke andar")
HINDI = {
    # numbers (1 to 99 are below)
    "ek": "एक", "1.5": "डेढ़", "2.5": "ढाई", "1.25": "सवा", "six": "छः, छे", "five": "पाँच", "fifteen": "पन्द्रह",
    "hundred": "सौ", "thousand": "हजार", "lakh": "लाख", "crore": "करोड़", "rupees": "रुपये, रुपए, रूपये, रुपया, रुपयों",
    "thousand ke andar": "हजार में", "lakh ke andar": "लाख में", "rupees ke andar": "रुपये में, रुपए में",
    # budget and wishes
    "ke andar": "के अंदर, के अन्दर, के भीतर, के बजट में", "ke niche": "के नीचे", "se kam": "से कम", "tak": "तक", "se": "से", "ke beech": "के बीच", "se zyada": "से ज्यादा, से अधिक", "se upar": "से ऊपर, के ऊपर",
    "cheapest": "सबसे सस्ता, सबसे सस्ती, सबसे सस्ते", "cheap": "सस्ता, सस्ती, सस्ते", "best": "सबसे अच्छा, सबसे अच्छी, सबसे अच्छे, सबसे बढ़िया, बेस्ट",
    "good": "अच्छा, अच्छी, अच्छे, बढ़िया", "price": "कीमत, दाम, प्राइस, रेट", "review": "रिव्यू, समीक्षा", "and": "और", "vs": "बनाम",
    "mujhe": "मुझे, कोई", "chahiye": "चाहिए, चाहिये", "dikhao": "दिखाओ, दिखाइए", "batao": "बताओ, बताइए", "wala": "वाला, वाली, वाले", "ka": "का, की, के", "kya hai": "क्या है",
    "kitne ka hai": "कितने का है, कितने की है",
    # products
    "phone": "फोन, मोबाइल, स्मार्टफोन, मोबाइल फोन", "laptop": "लैपटॉप", "tablet": "टैबलेट", "computer": "कंप्यूटर", "tv": "टीवी, टेलीविजन",
    "camera": "कैमरा, कैमरे", "battery": "बैटरी", "headphones": "हेडफोन, हैडफोन", "earbuds": "ईयरबड्स, इयरफोन", "speaker": "स्पीकर", "watch": "घड़ी",
    "smartwatch": "स्मार्टवॉच", "charger": "चार्जर", "refrigerator": "फ्रिज", "washing machine": "वॉशिंग मशीन, वाशिंग मशीन", "ac": "एसी", "fan": "पंखा",
    "cooler": "कूलर", "mixer": "मिक्सर", "shoes": "जूते, जूता", "shirt": "शर्ट", "jeans": "जींस", "saree": "साड़ी", "kurta": "कुर्ता, कुर्ती", "bag": "बैग",
    "perfume": "परफ्यूम", "bicycle": "साइकिल", "book": "किताब", "gift": "गिफ्ट, उपहार", "chair": "कुर्सी", "bed": "बेड",
    # brands and models
    "iphone": "आईफोन, आइफोन", "samsung": "सैमसंग", "galaxy": "गैलेक्सी", "apple": "एप्पल", "oneplus": "वनप्लस", "redmi": "रेडमी", "realme": "रियलमी",
    "vivo": "वीवो", "oppo": "ओप्पो", "sony": "सोनी", "boat": "बोट", "nokia": "नोकिया", "lg": "एलजी", "hp": "एचपी", "dell": "डेल", "nike": "नाइकी",
    "pro": "प्रो", "max": "मैक्स", "plus": "प्लस", "ultra": "अल्ट्रा",
}
ARABIC = {
    "two": "اثنين", "three": "ثلاثة", "four": "أربعة", "five": "خمسة", "six": "ستة", "seven": "سبعة", "eight": "ثمانية", "nine": "تسعة", "ten": "عشرة",
    "thousand": "ألف, آلاف", "two thousand": "ألفين, ألفان", "hundred": "مئة, مائة", "two hundred": "مئتين, مائتين", "dirham": "درهم",
    "between": "بين", "from": "من", "to": "إلى", "under": "تحت, أقل من, بأقل من", "above": "أكثر من, فوق", "price of": "سعر, كم سعر, ما سعر, ما هو سعر",
    "i want": "أريد", "looking for": "أبحث عن", "for mom": "لأمي",
    "review": "تقييم, تقييمات, مراجعة", "best": "أفضل, أحسن", "cheapest": "أرخص, رخيص, رخيصة", "good": "جيد, جيدة", "in dubai": "في دبي", "and": "و",
    "phone": "هاتف, هواتف, جوال, موبايل", "laptop": "لابتوب, حاسوب محمول", "tv": "تلفزيون", "camera": "كاميرا", "headphones": "سماعات, سماعة", "watch": "ساعة",
    "refrigerator": "ثلاجة", "washing machine": "غسالة", "ac": "مكيف", "shoes": "حذاء, أحذية", "bag": "حقيبة", "perfume": "عطر", "gift": "هدية",
    "iphone": "آيفون, ايفون", "samsung": "سامسونج", "galaxy": "جالاكسي", "apple": "أبل", "sony": "سوني", "pro": "برو", "max": "ماكس", "ultra": "الترا",
}
# 1 to 99. Hindi has its own word for each of them
HINDI_NUMBERS = """एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस
इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस
इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ
इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी
इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे""".split()
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()
HINGLISH = (      # (find, replace): the end of a question about a price or reviews
    (r"\s+(?:ka|ki|ke)\s+(?:price|rate|daam|dam|kimat|keemat|qeemat)(?:\s+(?:batao|bataiye|dikhao|kya hai|kitn[aie] hai))?$", " price"),
    (r"\s+kitn[aei]\s+(?:ka|ki|ke)\s+(?:hai|milega|milegi)$", " price"),
    (r"\s+(?:ka|ki|ke)\s+reviews?(?:\s+(?:batao|bataiye|dikhao|kaisa hai|kaise hain))?$", " review"),
)
LETTERS = r"\u0900-\u0963\u0970-\u097f\u0600-\u065f\u066e-\u06d3"          # Hindi and Arabic letters, without digits


def plain(text):
    """One way to write a letter: हज़ार = हजार and أفضل = افضل. Digits of all languages become 0-9."""
    text = text.translate(str.maketrans("؟،٬", "?,,"))
    text = "".join(str(unicodedata.digit(letter)) if letter.isdecimal() else letter for letter in text)
    text = unicodedata.normalize("NFD", text)
    return re.sub(r"[\u093c\u064b-\u0655\u0640]", "", text)


WORDS = {plain(word): english for words in (HINDI, ARABIC) for english, line in words.items() for word in line.split(", ")}
for number, word in enumerate(HINDI_NUMBERS, 1):
    name = ONES[number] if number < 20 else TENS[number // 10] + (f" {ONES[number % 10]}" if number % 10 else "")
    WORDS.setdefault(plain(word), name)
    WORDS[plain(f"साढ़े {word}")] = f"{number}.5"                         # "three and a half"
WORDS |= {"ال" + word: english for word, english in WORDS.items() if "\u0600" < word[0] < "\u0700"}         # with the Arabic "the"
FIND = re.compile(rf"(?<![{LETTERS}])(?:{'|'.join(sorted(map(re.escape, WORDS), key=len, reverse=True))})(?![{LETTERS}])")


def to_english(text):
    """See the top of this file."""
    if re.search(f"[{LETTERS}]", text):
        text = FIND.sub(lambda match: f" {WORDS[match.group()]} ", plain(text))
        text = " ".join(text.split())
    for find, replace in HINGLISH:
        text = re.sub(find, replace, text.rstrip(" ?!.।"), flags=re.I) if re.search(find, text.rstrip(" ?!.।"), re.I) else text
    return text
