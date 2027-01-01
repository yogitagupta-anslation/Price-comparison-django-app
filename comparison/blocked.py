"""
Remembers the shops that do not let programs read their pages (error 401, 403 or a CAPTCHA). We do not try to get around that.
After 2 searches with a refusal we leave the shop alone for 3 days, then we ask once again. Its price can still come from an API.

blocked_shops.json:  {"croma.com": {"times": 2, "day": "2027-01-01"}}
"""

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path

FILE = Path(os.environ.get("DATA_FOLDER") or Path(__file__).parent.parent) / "blocked_shops.json"
TIMES, DAYS = 2, 3          # only once can be bad luck


def is_refusal(problem):
    """Not every problem is a 'no': a page can be gone, or the shop is slow."""
    return bool(re.match(r"refused \((401|403)\)|anti-bot", problem))


def load():
    try:
        return {shop: {"times": int(info["times"]), "day": str(info["day"])} for shop, info in json.loads(FILE.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):        # no file yet, or a broken one
        return {}


def shops(times=TIMES):
    """The shops to leave alone now. times=1: all shops that refused us in the last days."""
    first_day = str(date.today() - timedelta(days=DAYS - 1))
    return {shop for shop, info in load().items() if info["times"] >= times and info["day"] >= first_day}


def learn(refused, worked):
    """After a search: remember the shops that refused us, and forget the shops that let us in."""
    old = load()
    new = {shop: info for shop, info in old.items() if shop not in worked}
    for shop in set(refused) - set(worked):
        new[shop] = {"times": old.get(shop, {"times": 0})["times"] + 1, "day": str(date.today())}
    if new != old:
        try:
            FILE.write_text(json.dumps(new, indent=2), encoding="utf-8")
        except OSError:
            pass            # the search is more important than our notes
