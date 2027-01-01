"""
Tests for comparison/voice.py. They use made-up sounds and a fake model, so nothing is downloaded.

Run:  python test_voice.py
"""

import io
import threading
import time
import wave
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from comparison import voice

voice.BIG_MODEL = "none"           # no test may load the real one

SENTENCES = {       # what the model heard: what we search
    "iphone sixteen one twenty eight gb": "iphone 16 128gb",
    "under twenty thousand": "under 20000",
    "one plus thirteen": "oneplus 13",
    "nothing phone two": "nothing phone 2",
    "sony w h one thousand x m five": "sony wh1000xm5",
    "iPhone 16, 128 GB.": "iPhone 16 128GB",
    "Um, iPhone 16 Pro.": "iPhone 16 Pro",
    "i phone fifteen": "iphone 15",
    "one plus twelve r two fifty six gb": "oneplus 12r 256gb",
    "nothing phone two a": "nothing phone 2a",
    "google pixel nine one twenty eight gigabytes": "google pixel 9 128gb",
    "pixel nine a under forty thousand": "pixel 9a under 40000",
    "samsung galaxy s twenty four ultra five twelve gb": "samsung galaxy s24 ultra 512gb",
    "galaxy a fifty five": "galaxy a55",
    "Samsung Galaxy S 24": "Samsung Galaxy S24",
    "redmi note thirteen five g": "redmi note 13 5g",
    "macbook air m three": "macbook air m3",
    "laptop i five sixteen gb ram": "laptop i5 16gb ram",
    "laptop under fifty thousand sixteen gb ram": "laptop under 50000 16gb ram",
    "one tb ssd": "1tb ssd",
    "two terabyte hard disk": "2tb hard disk",
    "play station five": "playstation 5",
    "p s five": "ps5",
    "buy a p s five": "buy a ps5",
    "rtx forty sixty laptop": "rtx 4060 laptop",
    "fifty five inch four k t v": "55 inch 4k tv",
    "one point five ton a c": "1.5 ton ac",
    "l g five star fridge": "lg 5 star fridge",
    "dyson v eleven": "dyson v11",
    "airpods pro two": "airpods pro 2",
    "size nine shoes": "size 9 shoes",
    "under one lakh": "under 100000",
    "under one lakh twenty thousand": "under 120000",
    "under 1.5 lakh": "under 150000",
    "under 20 thousand rupees": "under 20000 rupees",
    "phone under ₹20,000": "phone under ₹20000",
    "under 1,20,000.": "under 120000",
    "under fifteen hundred": "under 1500",
    "under a thousand": "under 1000",
    "under two thousand five hundred": "under 2500",
    "between one thousand and two thousand": "between 1000 and 2000",
    "between ten thousand and twenty-five thousand": "between 10000 and 25000",
    "one hundred and twenty eight gb": "128gb",
    "one hundred thousand rupees": "100000 rupees",
    "twenty twenty four model": "2024 model",
    "nineteen eighty four book": "1984 book",
    "ten eighty p monitor": "1080p monitor",
    "Google Pixel 9256GB": "Google Pixel 9 256GB",
    "smart TV under one lock": "smart TV under 100000",
    "five g phone": "5g phone",
    "five g b ram": "5gb ram",
    "door lock with two keys": "door lock with two keys",
    "Sony WH-1000 XM5": "Sony WH-1000XM5",
    # normal text stays as it is
    "which one is the best": "which one is the best",
    "all in one printer": "all in one printer",
    "buy one get one free": "buy one get one free",
    "one piece dress": "one piece dress",
    "two tone shoes": "two tone shoes",
    "xbox one controller": "xbox one controller",
    "a t shirt for men": "a t shirt for men",
    "men's t shirt size m 2 pack": "men's t shirt size m 2 pack",
    "usb type c 65 watt charger": "usb type c 65 watt charger",
    "vitamin c 500 tablets": "vitamin c 500 tablets",
    "a hundred percent cotton": "100 percent cotton",
    "I want a good phone for my mother": "I want a good phone for my mother",
    "Which phone has the best camera?": "Which phone has the best camera?",
    "umbrella for summer": "umbrella for summer",
    "Rs. 500 watch": "Rs. 500 watch",
    "Levi's 511 jeans": "Levi's 511 jeans",
    "h and m jacket": "h and m jacket",
    "Rs. 20,000 under a smartphone": "under Rs. 20000 a smartphone",
    "20,000K under headphone": "under 20000 headphone",
    "phone above 10000 under 20000": "phone above 10000 under 20000",
    "4K TV": "4K TV",
    "5000 under armour shoes": "5000 under armour shoes",
    "2 x 4 wood": "2 x 4 wood",
    "": "",
}


def make_wav(seconds=1.0, loud=0.5, rate=16000, channels=1, width=2):
    """A made-up WAV file with one tone."""
    tone = np.sin(np.arange(int(seconds * rate * channels)) / 10) * loud * 32767
    file = io.BytesIO()
    with wave.open(file, "wb") as clip:
        clip.setnchannels(channels)
        clip.setsampwidth(width)
        clip.setframerate(rate)
        clip.writeframes(tone.astype("<i2").tobytes() if width == 2 else tone.astype("<i4").tobytes())
    return file.getvalue()


class FakeModel:
    """Says always the same. Remembers how it was called."""
    def __init__(self, text="", slow=0, repeats=False):
        self.repeats, self.sure = repeats, 1
        self.language = "en"
        self.text, self.slow, self.calls, self.running, self.most = text, slow, [], 0, 0

    def transcribe(self, sound, **settings):
        self.calls.append(settings)
        self.running += 1
        self.most = max(self.most, self.running)
        time.sleep(self.slow)
        self.running -= 1
        return iter([SimpleNamespace(text=" " + self.text, compression_ratio=9 if self.repeats and settings["hotwords"] else 1)]), SimpleNamespace(language_probability=self.sure, language=self.language)


def error_of(wav_bytes, model=None):
    """The sentence that the page would show."""
    with patch.dict(voice.loaded, {"small": model or FakeModel("must not be used")}):
        try:
            return f"no error, heard: {voice.hear(wav_bytes)}"
        except voice.VoiceError as error:
            return str(error)


def test_clean_words():
    wrong = [f"{said!r} -> {voice.clean_words(said)!r}, not {good!r}" for said, good in SENTENCES.items() if voice.clean_words(said) != good]
    assert len(SENTENCES) >= 40 and not wrong, "\n     " + "\n     ".join(wrong)


def test_clean_words_twice():
    """Cleaning clean text changes nothing."""
    wrong = [good for good in SENTENCES.values() if voice.clean_words(good) != good]
    assert not wrong, wrong


def test_silence():
    assert error_of(make_wav(loud=0)) == voice.NOTHING
    assert error_of(make_wav(seconds=0)) == voice.NOTHING
    assert error_of(make_wav(), FakeModel("")) == voice.NOTHING
    assert error_of(make_wav(), FakeModel(" . ")) == voice.NOTHING


def test_wrong_format():
    for wav in (make_wav(rate=44100), make_wav(channels=2), make_wav(width=4)):
        assert "wrong format" in error_of(wav)
    good = make_wav()
    for junk in (b"", b"hello", good[:20], good[:40], b"\x1aE\xdf\xa3" + good, b"RIFF" + b"\xff" * 60):
        assert "cannot read" in error_of(junk), junk[:10]


def test_cut_file():
    """The end of the file is missing: we use what is there."""
    assert error_of(make_wav()[:-1001], FakeModel("boat")) == "no error, heard: boat"


def test_too_long():
    assert "too long" in error_of(make_wav(seconds=16))
    assert "too long" in error_of(make_wav(seconds=60))
    assert error_of(make_wav(seconds=15), FakeModel("boat")) == "no error, heard: boat"


def test_hear():
    model = FakeModel("One Plus thirteen under fifty thousand.")
    with patch.dict(voice.loaded, {"small": model}):
        assert voice.hear(make_wav(), "IN") == "oneplus 13 under 50000"
        voice.hear(make_wav(), "US")
    assert model.calls[0]["task"] == "translate" and "language" not in model.calls[0] and model.calls[0]["max_new_tokens"] < 100
    assert "boAt" in model.calls[0]["hotwords"] and "boAt" not in model.calls[1]["hotwords"]


def test_model_repeats_a_brand():
    """Then it listens once more, without the names of the brands."""
    model = FakeModel("samsung phone", repeats=True)
    with patch.dict(voice.loaded, {"small": model}):
        assert voice.hear(make_wav()) == "samsung phone"
    assert [bool(call["hotwords"]) for call in model.calls] == [True, False]


def test_dollar_sign():
    """The model writes $ for every price. Only in the USA it is right."""
    with patch.dict(voice.loaded, {"small": FakeModel("Gift under $1,500.")}):
        assert voice.hear(make_wav(), "IN") == "Gift under 1500"
        assert voice.hear(make_wav(), "US") == "Gift under $1500"


def test_not_sure_about_the_language():
    """Then it listens again, as Hindi in India and as Arabic in the Emirates. Not in the USA."""
    for country, language in (("IN", "hi"), ("AE", "ar"), ("US", None)):
        model = FakeModel("boat")
        model.sure = 0.2
        with patch.dict(voice.loaded, {"small": model}):
            voice.hear(make_wav(), country)
        assert model.calls[-1].get("language") == language and len(model.calls) == (2 if language else 1)


def test_big_model():
    """It does all languages except English. If it has no answer, the small model does it."""
    for language, heard, answer in (("en", "phone", "iphone"), ("hi", "phone", "phone"), ("ar", "phone", "phone"), ("hi", "", "iphone")):
        small, big = FakeModel("iphone"), FakeModel(heard)
        small.language = language
        with patch.object(voice, "BIG_MODEL", "medium"), patch.dict(voice.loaded, {"small": small, "medium": big}):
            assert voice.hear(make_wav()) == answer, language
        assert not big.calls if language == "en" else big.calls[0]["language"] == language and "hotwords" not in big.calls[0]


def test_arabic_word_list():
    for written, answer in (("أرخص آيفون 16", "cheapest iphone 16"), ("كلمة غريبة", "كلمة غريبة")):          # not in the list: what the model translated
        model = FakeModel(written)
        model.language = "ar"
        with patch.dict(voice.loaded, {"small": model}):
            assert voice.hear(make_wav(), "AE") == answer


def test_translated_hindi():
    for heard, answer in (("A phone worth Rs. 20,000", "phone under 20000"), ("Fridge inside 30,000", "Fridge under 30000"), ("Laptop of up to 50,000", "Laptop under 50000"),
                          ("The TV of Sony is up to Rs. 40,000", "Sony TV under 40000"), ("Gift for Mom in Rs. 2,000", "Gift for Mom under 2000"), ("43 inch TV in black", "43 inch TV in black"), ("I need a washing machine with 15,000 rupees", "washing machine under 15000"),
                          ("5,000 Nike shoes", "Nike shoes under 5000"), ("2000 watt heater", "2000 watt heater"), ("Laptop for 50,000", "Laptop under 50000"), ("SONICA TV for Rs.40,000", "Sony TV under 40000"),
                          ("A gift for my mom in 2000", "A gift for my mom under 2000"), ("charger for iPhone 16", "charger for iPhone 16"), ("Subsea Sasta Samsung Phone", "cheapest Samsung Phone"),
                          ("The price of iPhone 16", "iPhone 16 price"), ("Samsung Galaxy S24256GB", "Samsung Galaxy S24 256GB")):
        assert voice.clean_words(heard) == answer, voice.clean_words(heard)


def test_model_breaks():
    """The page never sees a technical error, and the next clip works again."""
    model = FakeModel("boat")
    with patch.object(model, "transcribe", side_effect=RuntimeError("secret details")):
        assert error_of(make_wav(), model) == "I could not understand this recording. Please try again."
    assert error_of(make_wav(), model) == "no error, heard: boat"


def run_together(job, count=4):
    workers = [threading.Thread(target=job) for _ in range(count)]
    [worker.start() for worker in workers]
    [worker.join() for worker in workers]


def test_one_clip_at_a_time():
    model = FakeModel("boat", slow=0.05)
    with patch.dict(voice.loaded, {"small": model}):
        run_together(lambda: voice.hear(make_wav()))
        assert len(model.calls) == 4 and model.most == 1
        with voice.hear_lock, patch.object(voice, "WAIT_SECONDS", 0.05):
            assert "Many people" in error_of(make_wav(), model)


def test_load_once_and_never_download():
    loads = []

    def slow_load(name, **settings):
        loads.append(settings)
        time.sleep(0.05)
        return FakeModel("boat")

    with patch.dict(voice.loaded, clear=True), patch.dict("sys.modules", {"faster_whisper": SimpleNamespace(WhisperModel=slow_load)}):
        run_together(voice.get_model)
    assert len(loads) == 1 and loads[0]["local_files_only"] is True


def test_not_installed():
    with patch.dict(voice.loaded, clear=True), patch.dict("sys.modules", {"faster_whisper": None}):
        try:
            voice.hear(make_wav())
            assert False, "no error"
        except voice.VoiceError as error:
            assert "not installed" in str(error)
        with patch("importlib.util.find_spec", return_value=None):
            assert voice.is_ready() is False
    with patch("importlib.util.find_spec", return_value=True), patch("huggingface_hub.try_to_load_from_cache", return_value=None):
        assert voice.is_ready() is False


if __name__ == "__main__":
    tests = [(name, test) for name, test in list(globals().items()) if name.startswith("test_")]
    failed = 0
    for name, test in tests:
        try:
            test()
            print("PASS", name)
        except Exception as error:
            failed += 1
            print("FAIL", name, type(error).__name__, error)
    print(f"{len(tests) - failed} of {len(tests)} tests passed")
    raise SystemExit(failed > 0)
