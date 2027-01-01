"""
Voice search: a short sound clip becomes text. It runs on this computer (free, no API), with faster-whisper.
You can speak Hindi, Hinglish, English, Arabic and many more languages: the model finds the language itself and writes English.

    voice.is_ready()             True when the package and the model are here
    voice.hear(wav_bytes)        "iphone 16 128GB under 20000", or VoiceError with a simple sentence for the page
    voice.clean_words(text)      "iphone sixteen one twenty eight gb" -> "iphone 16 128gb"

Install once:   pip install faster-whisper
                python -c "from faster_whisper import download_model; download_model('small')"       (about 480 MB)
For Hindi, Arabic and all other languages a bigger model is much better with real voices (about 1.5 GB, optional):
                python -c "from faster_whisper import download_model; download_model('medium')"
The small model still hears which language it is, and does English alone, because it is faster.
Nothing is saved on disk, and nothing is downloaded during a search.
Test it:        python test_voice.py
"""

import importlib.util
import io
import os
import re
import threading
import wave

import numpy as np

from comparison import languages

MODEL = "small"
BIG_MODEL = "medium"         # for all languages except English, if it is installed
THREADS = min(8, os.cpu_count() or 4)
RATE = 16000                # samples in one second
MAX_BYTES = 600_000
MAX_SECONDS = 15
SILENCE = 0.003             # quieter than this everywhere = nobody spoke (1 = the loudest possible)
WAIT_SECONDS = 30           # how long a clip waits for the clip before it
LONGEST_ANSWER = 60         # in parts of words. A search is short, so more is a mistake of the model
NOTHING = "I heard nothing. Please try again."

# The model writes these names correctly, because we tell it that they may come
BRANDS = ("iPhone 16 Pro, Samsung Galaxy S24, OnePlus 13, Nothing Phone, Google Pixel, Redmi Note, Realme, Vivo, Oppo, Sony WH-1000XM5, "
          "JBL, Bose, MacBook, iPad, AirPods, PlayStation 5, Asus, Lenovo, HP, Dell, LG, Nike, Adidas, Puma, Dyson")
COUNTRY_BRANDS = {"IN": ", boAt, Noise, Croma, Flipkart, rupees, lakh", "AE": ", Noon, dirhams", "GB": ", Currys, Argos, pounds"}

HOME_LANGUAGES = {"IN": "hi", "AE": "ar"}         # when the model is not sure which language it hears

load_lock = threading.Lock()        # the model is loaded only once
hear_lock = threading.Lock()        # only one clip at a time, because it uses the whole processor
loaded = {}


class VoiceError(Exception):
    """Its text is a simple sentence that the page can show."""


# =====================================================================
# THE MODEL
# =====================================================================
def is_ready(model=MODEL):
    """Is this model on this computer? Quick check, without loading it."""
    if not importlib.util.find_spec("faster_whisper"):
        return False
    from huggingface_hub import try_to_load_from_cache
    files = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
    return all(isinstance(try_to_load_from_cache(f"Systran/faster-whisper-{model}", name), str) for name in files)


def get_model(model=MODEL):
    """Load a model the first time, then keep it in memory."""
    with load_lock:
        if model not in loaded:
            try:
                from faster_whisper import WhisperModel
                loaded[model] = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=THREADS, local_files_only=True)
            except Exception as error:
                raise VoiceError("Voice search is not installed on this server yet.") from error
        return loaded[model]


# =====================================================================
# SOUND -> TEXT
# =====================================================================
def read_wav(wav_bytes):
    """WAV file -> numbers from -1 to 1. Only 16 kHz, mono, 16-bit, because voice.js sends exactly this."""
    if len(wav_bytes) > MAX_BYTES:
        raise VoiceError(f"This recording is too long. Please speak for less than {MAX_SECONDS} seconds.")
    try:
        with wave.open(io.BytesIO(wav_bytes)) as clip:
            kind = (clip.getframerate(), clip.getnchannels(), clip.getsampwidth())
            data = clip.readframes(clip.getnframes())
    except (wave.Error, EOFError, RuntimeError, ValueError) as error:
        raise VoiceError("I cannot read this recording. Please try again.") from error
    if kind != (RATE, 1, 2):
        raise VoiceError("This recording has the wrong format. It must be WAV, 16 kHz, mono, 16-bit.")
    if len(data) > MAX_SECONDS * RATE * 2:
        raise VoiceError(f"This recording is too long. Please speak for less than {MAX_SECONDS} seconds.")
    return np.frombuffer(data[:len(data) // 2 * 2], dtype="<i2").astype(np.float32) / 32768


def listen(sound, brands, country="IN"):
    """The model writes English words, whatever language you speak."""
    settings = dict(task="translate", vad_filter=True, temperature=0, condition_on_previous_text=False, max_new_tokens=LONGEST_ANSWER)
    for names in (brands, None):
        parts, info = get_model().transcribe(sound, hotwords=names, **settings)
        if info.language_probability < 0.5 and country in HOME_LANGUAGES:       # "sabse sasta Samsung phone" sounds a bit like English
            settings["language"] = HOME_LANGUAGES[country]
            parts, info = get_model().transcribe(sound, hotwords=names, **settings)
        if info.language != "en" and (better := listen_better(sound, info.language)):
            return better
        if info.language == "ar" and (arabic := read_arabic(sound)):
            return arabic
        parts = list(parts)             # the real work happens here
        if all(part.compression_ratio < 2.4 for part in parts):
            break                       # above 2.4 it only repeats a brand: "Samsung Galaxy S25 Samsung Galaxy S25 ...". Then without the names
    return " ".join(part.text.strip() for part in parts)


def listen_better(sound, language):
    """The big model, without the names of the brands: on real voices they made it repeat "Samsung Galaxy S24". "" if it is not installed."""
    if BIG_MODEL not in loaded and not is_ready(BIG_MODEL):
        return ""
    parts, info = get_model(BIG_MODEL).transcribe(sound, task="translate", language=language, beam_size=2, vad_filter=True, temperature=0,
                                                  condition_on_previous_text=False, max_new_tokens=LONGEST_ANSWER)
    parts = list(parts)
    return " ".join(part.text.strip() for part in parts) if all(part.compression_ratio < 2.4 for part in parts) else ""


def read_arabic(sound):
    """Translating a few Arabic words often goes wrong. So first write them in Arabic, and use our own word list.
    Returns "" if one of the words is not in the list."""
    parts, info = get_model().transcribe(sound, task="transcribe", language="ar", vad_filter=True, temperature=0, max_new_tokens=LONGEST_ANSWER)
    text = languages.to_english(" ".join(part.text.strip() for part in parts))
    return "" if re.search(f"[{languages.LETTERS}]", text) else text


def hear(wav_bytes, country="IN"):
    """The spoken words of a WAV clip, already in shop style."""
    sound = read_wav(wav_bytes)
    if not len(sound) or np.abs(sound).max() < SILENCE:
        raise VoiceError(NOTHING)
    if not hear_lock.acquire(timeout=WAIT_SECONDS):
        raise VoiceError("Many people are speaking now. Please try again.")
    try:
        text = listen(sound, BRANDS + COUNTRY_BRANDS.get(country, ""), country)
    except VoiceError:
        raise
    except Exception as error:
        raise VoiceError("I could not understand this recording. Please try again.") from error
    finally:
        hear_lock.release()
    if country != "US":
        text = text.replace("$", "")        # the model writes "$1,500" also when nobody said dollars
    text = clean_words(text)
    if not re.search(r"\w", text):
        raise VoiceError(NOTHING)
    return text


# =====================================================================
# SPOKEN NUMBERS -> SHOP STYLE
# =====================================================================
ONES = {word: number for number, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {word: number * 10 for number, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100_000, "lakhs": 100_000, "million": 1_000_000, "crore": 10_000_000}
UNITS = set("gb tb g k star ton inch inches litre litres liter liters kg kilo watt watts ml rupees dollars pounds dirhams".split())

# "two" alone becomes 2 only after these words or before a unit: "nothing phone two", "two tb". So "two tone shoes" stays
MODEL_WORDS = set("phone iphone ipad pixel galaxy watch buds airpods fold flip oneplus playstation kindle series gen size "
                  "wh wf xm ps redmi realme poco narzo rtx".split())


def small_number(words, at):
    """Number below 100 -> (number, how many words). ["twenty", "eight"] -> (28, 2). Not a number -> (0, 0)"""
    word, after = words[at] if at < len(words) else "", words[at + 1] if at + 1 < len(words) else ""
    if word in TENS:
        return (TENS[word] + ONES[after], 2) if 0 < ONES.get(after, 0) < 10 else (TENS[word], 1)
    return (ONES[word], 1) if word in ONES else (0, 0)


def big_number(words, at):
    """["one", "lakh", "twenty", "thousand"] -> (120000, 4). ["20", "thousand"] -> (20000, 2). No hundred, thousand ... -> (0, 0)"""
    total, now, last = 0, at, float("inf")
    while now < len(words):
        start = now + (words[now] == "and" and total > 0)
        number, used = small_number(words, start)
        if start < len(words) and re.fullmatch(r"\d+(\.\d+)?", words[start]):
            number, used = float(words[start]), 1
        elif words[start:start + 1] == ["a"]:
            number, used = 1, 1
        end = start + used
        scale = SCALES.get(words[end]) if used and end < len(words) else None
        if scale and words[end + 1:end + 2] == ["thousand"] and scale == 100:       # "one hundred thousand"
            scale, end = 100_000, end + 1
        if scale and scale < last:
            total, last, now = total + number * scale, scale, end + 1
            continue
        price_then_size = last > 100 and end < len(words) and words[end] in UNITS       # "fifty thousand sixteen gb" = 2 numbers
        if total and used and not scale and words[start] in {*ONES, *TENS} and not price_then_size:      # "one hundred twenty eight"
            total, now = total + number, end
        break
    return (round(total), now - at) if total else (0, 0)


def read_number(words, at):
    """The number that starts here -> (text, how many words). ["one", "twenty", "eight"] -> ("128", 3). None -> ("", 0)"""
    number, used = big_number(words, at)
    if used:
        return str(number), used
    number, used = small_number(words, at)
    if not used:
        return "", 0
    before, after = words[at - 1] if at else "", words[at + used] if at + used < len(words) else ""
    second, more = small_number(words, at + used)
    pair = number < 10 or number in (10, 19, 20) or before in ("rtx", "gtx")        # 1 28, 10 80, 20 24, rtx 40 60
    pair = pair and before != "i"                                                   # i 5, 16 gb
    if number and pair and second > 9 and words[at + used + more:at + used + more + 1] not in ([scale] for scale in SCALES):
        return f"{number}{second}", used + more
    if after == "point" and second == 0 and words[at + used + 1:at + used + 2] and words[at + used + 1] in ONES:
        return f"{number}.{ONES[words[at + used + 1]]}", used + 2
    single_letter = len(before) == 1 and before.isalpha() and before not in "ai"
    core_i = before == "i" and number in (3, 5, 7, 9)
    model = before in MODEL_WORDS or single_letter or core_i or (before == "pro" and number > 1)
    if number < 10 and not model and after not in UNITS:
        return "", 0
    return str(number), used


def numbers_to_digits(text):
    """'under twenty thousand' -> 'under 20000'. All other words stay as they are."""
    originals = text.split()
    words, result, at = [word.lower() for word in originals], [], 0
    while at < len(words):
        number, used = read_number(words, at)
        result.append(number if used else originals[at])
        at += used or 1
    return " ".join(result)


NUMBER_WORDS = "|".join([*ONES, *TENS])
BEFORE = (      # (find, replace) before the numbers are read
    (r"\b(um+|uh+|hmm+|erm)\b[,.]?", " "),
    (r"(?<!\brs)[.,](?=\s|$)", " "),                                # full stops and commas between words
    (r"(?<=\d),(?=\d{2,3}\b)", ""),                                 # 20,000 -> 20000
    (rf"\b({'|'.join(TENS)})-(?=({NUMBER_WORDS})\b)", r"\1 "),      # twenty-eight
    (r"\bi phone\b", "iphone"),
    (r"(?<=\d\d),?000 ?k\b", "000"),                               # "bees hazaar ke" -> "20000K"
    (r"^((?:rs\.? ?|₹)?\d{4,}(?: rupees)?) under (?!rs|[\d₹$£]|armou?r)", r"under \1 "),       # Hindi order: "20000 under phone"
    (r"\b(?:is |of )?(?:up to|upto|worth|inside|in) (?:rs\.? ?|₹ ?)(?=\d{3})", "under "),       # translated Hindi: "a phone worth Rs. 20000"
    (r"\b(?:is |of )?(?:up to|upto|worth|inside) (?=\d{4})", "under "),
    (r"\b(?:with|for|of) (?:rs\.? ?)?(\d{3,}) rupees\b", r"under \1"), (r"\b(?:below|under) the (?=\d{3})", "under "),
    (r"^(\d{2,3}000) (?!pieces?\b|watts?\b|w\b|mah\b|ml\b|btu\b|rpm\b|under\b|rupees\b)(\D+)$|^(\d000) (?!pieces?\b|watts?\b|w\b|mah\b|ml\b|btu\b|rpm\b|under\b|rupees\b)(\D+)$",
     lambda found: f"{found[2] or found[4]} under {found[1] or found[3]}"),      # "5000 Nike shoes"
    (r"\b(?:for|in|within) (?:rs\.? ?|₹ ?)?(?=\d{4,}$)", "under "), (r"\bsonica\b", "Sony"),        # "Laptop for 50000", "Sony ka TV"
    (r"(?<=\d) dh\b", " dirhams"),
    (r"^i (?:need|want|am looking for) (?:an? )?(?=.* under \d)", ""),
    (r"\b(?:subsea|sabse|sub se) s[au]st\w{1,3}\b", "cheapest"),                 # sabse sasta
    (r"^the price (?:of )?(.+)$", r"\1 price"), (r"^the (.+ price)$", r"\1"),
    (r"^the (\w+) of (\w+)\b", r"\2 \1"),                       # "the TV of Sony"
    (r"^a (?=\w+ under )", ""),
    (r"\bplay station\b", "playstation"),
    (r"\b(one|1) plus\b(?! (one|1)\b)", "oneplus"),
    (r"\b(four|4) k\b", "4k"), (r"\b(eight|8) k\b", "8k"), (r"\b(four|4) g\b(?! b\b)", "4g"), (r"\b(five|5) g\b(?! b\b)", "5g"),
    (r"\b(under|below|above|over|around|within|to) (\w+) (?:locks?|lacs?|lacks?)\b", r"\1 \2 lakh"),       # the model hears "one lock"
    (r"\ba c$|(?<=\bton )a c\b", "ac"),
    (r"\bgigabytes?\b", "gb"), (r"\bterabytes?\b", "tb"),
    (r"(?<!\bsize )(?<![\w'’-])(?![ai] )([a-z]) (?=[a-z]\b(?!['’-]))", r"\1"),       # w h -> wh, g b -> gb
)
AFTER = (       # and after it
    (r"\b(\d+) (gb|tb|k)\b", r"\1\2"),                              # 128 gb -> 128gb
    (r"\b([a-z]?\d{1,2})(128|256|512)(gb)\b", r"\1 \2\3"),               # pixel 9256gb = pixel 9 256gb
    (r"\b(720|1080|1440) p\b", r"\1p"),
    (r"\b(oneplus \d+) ([rt])\b", r"\1\2"),                         # oneplus 13 r
    (r"\b(phone|pixel) (\d) a(?= \d| under|$)", r"\1 \2a"),         # pixel 9 a
    (r"\b(wh|wf|xm|ps) (\d)", r"\1\2"),
    (r"\b(w[hf]-?1000) ?(xm\d)\b", r"\1\2"),
    (r"\bi ([3579])\b", r"i\1"), (r"\b(galaxy|samsung) a (\d+)\b", r"\1 a\2"),
    (r"(?<!\d )(?<!\bsize )(?<!\btype )(?<!\bvitamin )(?<![\w'’-])([b-hj-z]) (\d{1,3})\b(?! (?:watts?|inch|inches|kg|ml|litres?|rupees)\b)", r"\1\2"),
)


def clean_words(text):
    """'Um, one plus thirteen under fifty thousand.' -> 'oneplus 13 under 50000'"""
    for find, replace in BEFORE:
        text = re.sub(find, replace, text, flags=re.IGNORECASE)
    text = numbers_to_digits(text)
    for find, replace in AFTER:
        text = re.sub(find, replace, text, flags=re.IGNORECASE)
    return text.strip()
