"""
Exchange rates, to show about how much a price is in another currency: '$999 (about ₹93,400)'.
Prices are never ranked with these rates. Both services are free and need no key.

    from comparison import rates
    today = rates.get_rates()                                   # None if nothing works
    rates.convert(999, "USD", "INR", today["rates"])            # 93366.54
"""

import json
import time
from pathlib import Path
from threading import Lock

import requests

from comparison import countries

RATES_FILE = Path(__file__).parent.parent / "exchange_rates.json"
MAX_AGE_DAYS = 7            # older saved rates are not used
WAIT = (3, 6)               # seconds to connect, seconds to read
CURRENCIES = [currency for currency in countries.SIGNS if currency != "USD"]

one_request = Lock()        # two visitors at the same time must not ask twice


# =====================================================================
# ASK THE TWO SERVICES (both answer: 1 USD = how much of the others)
# =====================================================================
def from_frankfurter():
    """Its answer is a list: [{"date": "2026-12-30", "base": "USD", "quote": "INR", "rate": 93.46}, ...]"""
    reply = requests.get("https://api.frankfurter.dev/v2/rates", timeout=WAIT,
                         params={"base": "USD", "quotes": ",".join(CURRENCIES)})
    reply.raise_for_status()
    rows = reply.json()
    return {"date": max(row["date"] for row in rows), "source": "Frankfurter", "source_url": "https://frankfurter.dev",
            "rates": {"USD": 1, **{row["quote"]: row["rate"] for row in rows}}}


def from_exchange_rate_api():
    """The backup. Its rules say that we must show the link to it."""
    reply = requests.get("https://open.er-api.com/v6/latest/USD", timeout=WAIT)
    reply.raise_for_status()
    answer = reply.json()
    date = time.strftime("%Y-%m-%d", time.gmtime(answer["time_last_update_unix"]))
    return {"date": date, "source": "Rates By Exchange Rate API", "source_url": "https://www.exchangerate-api.com",
            "rates": {currency: answer["rates"][currency] for currency in ["USD", *CURRENCIES]}}


def is_complete(found):
    """Every country of the tool must have a usable rate."""
    return all(found["rates"].get(country.currency, 0) > 0 for country in countries.COUNTRIES.values())


# =====================================================================
# THE SAVED FILE: {"asked": time of the last request, "saved": time of the last answer, "answer": {...}}
# =====================================================================
def load_file():
    try:
        saved = json.loads(RATES_FILE.read_text(encoding="utf-8"))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):       # no file yet, or a broken one
        return {}


def save_file(saved):
    try:
        RATES_FILE.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    except OSError:                     # then we ask again next time
        pass


def ask_services():
    """The first service that works, or None."""
    for service in (from_frankfurter, from_exchange_rate_api):
        try:
            found = service()
            if is_complete(found):
                return found
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):    # offline, or a new format
            continue
    return None


# =====================================================================
# USE THESE TWO
# =====================================================================
def get_rates():
    """Returns {"date": "2026-12-30", "source": "Frankfurter", "source_url": ..., "rates": {"USD": 1, "INR": 93.46, ...}} or None.
    Asks at most once a day, also if the answer was a problem."""
    with one_request:
        saved = load_file()
        if time.time() - saved.get("asked", 0) > 24 * 3600:
            answer = ask_services()
            saved["asked"] = time.time()
            if answer:
                saved.update(saved=time.time(), answer=answer)
            save_file(saved)
        is_fresh = time.time() - saved.get("saved", 0) < MAX_AGE_DAYS * 24 * 3600
        return saved.get("answer") if is_fresh else None


def convert(amount, from_currency, to_currency, rates):
    """(100, 'USD', 'INR', {'USD': 1, 'INR': 93.46}) -> 9346.0   None if we do not know one of them."""
    if not amount or not rates or not rates.get(from_currency) or not rates.get(to_currency):
        return None
    return round(amount / rates[from_currency] * rates[to_currency], 2)
