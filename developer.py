"""
Developer tools: see how much of each API is left, and add, rotate (replace) or remove its keys.
These functions are made for the developer mode of the UI. The UI only has to call them:

    get_usage()                                    one row for each API, ready to show in a table
    update_keys("Serper", {"SERPER_API_KEY": "new key"})     the developer typed a new key. slot=2: for the second key
    remove_key("Serper", 2)    rename_key("Serper", 2, "Office")    test_key("Serper", 2)
    auto_rotate()                                  make new keys, for providers that allow it

IMPORTANT: the UI must check that the user is a developer (login) before it calls these.

Until the UI is ready, try it here:
    python developer.py                 show the usage of all APIs
    python developer.py update Serper   type a new key (it stays hidden)
    python developer.py add SerpApi     type one more key
"""

import getpass
import os
import sys
import time

from rich.console import Console
from rich.table import Table

from comparison import search_apis
from comparison.search_apis import ApiError, call

LOW_PERCENT = 10        # warn if less than this is left


# =====================================================================
# ASK A PROVIDER HOW MUCH IS LEFT (free, uses no credits)
# keys = {"SERPAPI_API_KEY": "..."}. Each function returns (left, limit), and the renewal date if the provider sends it.
# =====================================================================
def openwebninja_usage(keys):
    # "error 404" here means: the key is fine, but it is not subscribed to Real-Time Product Search
    data = call("GET", "https://api.openwebninja.com/usage", params={"api_id": "realtime_product_search"},
                headers={"x-api-key": keys["OPENWEBNINJA_API_KEY"]})
    quota = data["data"]["quotas"][0]
    return quota["remaining"], quota["limit"]


def serpapi_usage(keys):
    data = call("GET", "https://serpapi.com/account", params={"api_key": keys["SERPAPI_API_KEY"]})
    return data["total_searches_left"], data.get("searches_per_month"), data.get("plan_renewal_date")


def searchapi_usage(keys):
    data = call("GET", "https://www.searchapi.io/api/v1/me",
                headers={"Authorization": f"Bearer {keys['SEARCHAPI_API_KEY']}"})
    return (data["account"]["remaining_searches"], data["account"].get("monthly_allowance") or None,
            (data.get("subscription") or {}).get("period_end"))


def search1api_usage(keys):
    data = call("GET", "https://api.search1api.com/usage",
                headers={"Authorization": f"Bearer {keys['SEARCH1API_KEY']}"})
    return data["usage"], None


def scrapingdog_usage(keys):
    data = call("GET", "https://api.scrapingdog.com/account", params={"api_key": keys["SCRAPINGDOG_API_KEY"]})
    return data["requestLimit"] - data["requestUsed"], data["requestLimit"]


def zenserp_usage(keys):
    data = call("GET", "https://app.zenserp.com/api/v2/status", headers={"apikey": keys["ZENSERP_API_KEY"]})
    return data["remaining_requests"], None


def dataforseo_usage(keys):
    """This one is in dollars, not in searches."""
    data = call("GET", "https://api.dataforseo.com/v3/appendix/user_data",
                auth=(keys["DATAFORSEO_LOGIN"], keys["DATAFORSEO_PASSWORD"]))
    money = data["tasks"][0]["result"][0]["money"]
    return money["balance"], money.get("total")


# The other APIs have no official usage page. For them we only show our own count of hits.
USAGE_CHECKS = {
    "OpenWeb Ninja": openwebninja_usage,
    "SerpApi": serpapi_usage,
    "SearchApi": searchapi_usage,
    "Search1API": search1api_usage,
    "Scrapingdog": scrapingdog_usage,
    "Zenserp": zenserp_usage,
    "DataForSEO": dataforseo_usage,
}

# Shown when a provider does not send a date. We only write what the provider itself says.
CREDIT_RULES = {
    "SerpApi": "Every month, date not shown", "OpenWeb Ninja": "Every month, date not shown",
    "Zenserp": "Every month, date not shown", "Brave": "Every month, date not shown",
    "DataForSEO": "Money you add does not expire",
    "Gemini": "Every day",
}

# Where the developer gets a new key
KEY_PAGES = {
    "OpenWeb Ninja": "https://www.openwebninja.com",
    "SerpApi": "https://serpapi.com/manage-api-key",
    "Serper": "https://serper.dev",
    "SearchApi": "https://www.searchapi.io",
    "Search1API": "https://app.s1.dev/api-keys",
    "Scrapingdog": "https://www.scrapingdog.com",
    "Zenserp": "https://zenserp.com",
    "DataForSEO": "https://app.dataforseo.com/api-access",
    "Brave": "https://api-dashboard.search.brave.com",
    "Amazon Creators API": "https://affiliate-program.amazon.in",
    "Flipkart Affiliate": "https://affiliate.flipkart.com",
    "Gemini": "https://aistudio.google.com/apikey",
}

# Providers that can make a new key by API: {"Name": function(old keys) -> new keys}
# EMPTY for now: we found no official way to do this for any of our 12 APIs.
KEY_MAKERS = {}


# =====================================================================
# 1. SHOW THE USAGE
# =====================================================================
def all_apis():
    """{'Serper': ['SERPER_API_KEY'], ...} Each API once, even if it is in many groups."""
    groups = [*search_apis.PRICE_GROUPS.values(), search_apis.WEB_GROUP]
    return {name: needed_keys for group in groups for name, function, needed_keys in group} | {"Gemini": search_apis.GEMINI_KEYS}


def is_low(left, limit):
    if left is None:
        return False
    return left <= (limit * LOW_PERCENT / 100 if limit else 10)


def ask_provider(api, keys):
    """Ask how much is left, and remember what we learn: {'status': 'OK', 'left': 40, 'limit': 250, 'renews': '2027-01-05'}
    {} if this provider has no usage page."""
    if api not in USAGE_CHECKS:
        return {}
    code = search_apis.fingerprint(keys)
    try:
        left, limit, *date = USAGE_CHECKS[api](keys)
    except ApiError as error:
        if error.kind == "invalid":
            search_apis.mark_key(api, code, "invalid")
        if api == "OpenWeb Ninja" and "404" in str(error):
            return {"status": "Subscribe to Real-Time Product Search on their website"}
        return {"status": f"Problem: {error}"}
    except (KeyError, IndexError, TypeError):
        return {"status": "Problem: the provider changed its answer"}
    renews = date[0] if date else None
    search_apis.change_key(code, renews=str(renews or ""))
    search_apis.mark_key(api, code, "finished" if left <= 0 else "")
    return {"status": "Low" if is_low(left, limit) else "OK", "left": left, "limit": limit, "renews": renews}


def check_key(api, slot, ask=True):
    """Everything the UI needs to show about one key. The full key is never included."""
    keys = search_apis.slot_keys(all_apis()[api], slot)
    code, last_key = search_apis.fingerprint(keys), list(keys.values())[-1]
    row = {"slot": slot, "key_ending": "..." + last_key[-4:] if len(last_key) >= 12 else "...", "left": None, "limit": None, "renews": None,
           "status": "Key added (provider does not show usage)" if ask else "Checking"}
    if ask:
        row.update(ask_provider(api, keys))
        state = search_apis.key_state(code)
        row["status"] = {"finished": "Finished", "invalid": "Wrong key"}.get(state, row["status"])
    info = search_apis.key_info(code)                       # after asking, because that can change it
    return {**row, "label": info["label"] or f"Key {slot}", "hits": info["hits"].get(time.strftime("%Y-%m"), 0),
            "until": info["until"] if row["status"] == "Finished" else 0}


def check_api(name, ask=True):
    """Everything the UI needs to show about one API: its own numbers, all its keys, and the numbers of the key in use.
    ask=False: only our own numbers, without asking the provider."""
    needed_keys = all_apis()[name]
    keys = [check_key(name, slot, ask) for slot in search_apis.find_slots(needed_keys)]
    ready = search_apis.ready_slots(name, needed_keys)
    for row in keys:
        row["in_use"] = row["slot"] in ready[:1]
    main = next((row for row in keys if row["in_use"]), keys[0] if keys else {"slot": 1, "key_ending": "", "status": "No key",
                                                                               "left": None, "limit": None, "renews": None})
    return {**main, "api": name, "keys_needed": needed_keys, "keys": keys, "unit": "$" if name == "DataForSEO" else "searches",
            "hits_this_month": search_apis.count_hits(name),
            "hits_total": sum(month.get(name, 0) for month in search_apis.load_hits().values()),
            "key_page": KEY_PAGES[name], "can_auto_rotate": name in KEY_MAKERS, "one_account": name in search_apis.ONE_ACCOUNT_ONLY}


def get_usage(ask=True):
    """One row for each API. All providers are asked at the same time."""
    with search_apis.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda name: check_api(name, ask), all_apis()))


# =====================================================================
# 2. ADD, REPLACE, RENAME, TEST OR REMOVE A KEY
# =====================================================================
def save_keys(new_keys):
    """Change only these lines in .env.local. Everything else stays the same."""
    with search_apis.files_lock:
        write_keys(new_keys)
        search_apis.KEYS.update(new_keys)               # use the new key from now on, no restart needed


def write_keys(new_keys):
    file = search_apis.KEYS_FILE
    lines = file.read_text(encoding="utf-8-sig").splitlines() if file.exists() else []
    for name, value in new_keys.items():
        new_line = f"{name}={value}"
        places = [number for number, line in enumerate(lines) if line.partition("=")[0].strip() == name]
        for number in places:
            lines[number] = new_line
        if not places:
            lines.append(new_line)

    new_file = file.with_name(file.name + ".new")       # first a new file, so a crash cannot break the old one
    new_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(new_file, file)


def save_slot(api, slot, new_keys):
    """Save a key and move the label of the old one to it. slot=None: the first free place. Returns the slot, or None if all are full."""
    needed_keys = all_apis()[api]
    with search_apis.files_lock:                    # so two new keys never get the same place
        search_apis.KEYS.update(search_apis.load_keys())        # maybe the file was changed by hand
        used = search_apis.find_slots(needed_keys)
        slot = slot or next((free for free in range(1, search_apis.MAX_KEYS + 1) if free not in used), None)
        if slot is None:
            return None
        old_code = search_apis.fingerprint(search_apis.slot_keys(needed_keys, slot))
        code, label = search_apis.fingerprint(new_keys), search_apis.key_info(old_code)["label"]
        save_keys({search_apis.slot_name(name, slot): new_keys[name] for name in needed_keys})
        if old_code != code:
            search_apis.forget_key(old_code)
            search_apis.change_key(code, label=label)
        search_apis.mark_key(api, code, "")         # you just gave this key, so the next search may try it
        return slot


def has_key(api, new_keys, slot):
    """Is this key already in another slot?"""
    needed_keys = all_apis()[api]
    return any(search_apis.slot_keys(needed_keys, other) == new_keys for other in search_apis.find_slots(needed_keys) if other != slot)


def update_keys(api, new_keys, slot=1):
    """Check the new key and save it. slot=None adds one more key. Returns (True or False, message for the UI)."""
    if api not in all_apis():
        return False, f"Unknown API: {api}"
    new_keys = {name: str(value).strip() for name, value in new_keys.items()}
    if set(new_keys) != set(all_apis()[api]):
        return False, f"Please give: {', '.join(all_apis()[api])}"
    if any(not value or len(value.split()) != 1 or not value.isascii() for value in new_keys.values()):
        return False, "A key cannot be empty or contain spaces or special characters like •."
    new_keys = {name: new_keys[name] for name in all_apis()[api]}           # always the same order
    if has_key(api, new_keys, slot):
        return False, "You already added this key."

    message = "Saved. This provider has no free check, so the key is not tested yet."
    try:
        if api in USAGE_CHECKS:
            left, *_ = USAGE_CHECKS[api](new_keys)
            message = f"Saved. The new key works. Left: {left:,}"
    except ApiError as error:
        return False, f"Not saved. {error}"
    except (KeyError, IndexError, TypeError):
        message = "Saved. The provider accepted the key, but did not show the usage."
    if save_slot(api, slot, new_keys) is None:
        return False, f"Not saved. {search_apis.MAX_KEYS} keys are the most for one API."
    return True, message


def find_key(api, slot):
    """The fingerprint of a key that you already have, or '' if there is no such key."""
    needed_keys = all_apis().get(api)
    return search_apis.fingerprint(search_apis.slot_keys(needed_keys, slot)) if needed_keys and slot in search_apis.find_slots(needed_keys) else ""


def remove_key(api, slot):
    """Empty the lines of this key in .env.local. Returns (True or False, message)."""
    with search_apis.files_lock:
        code = find_key(api, slot)
        if not code:
            return False, "This key does not exist any more."
        save_keys({search_apis.slot_name(name, slot): "" for name in all_apis()[api]})
        search_apis.forget_key(code)
    if find_key(api, slot):
        return False, "This key is a setting of your computer (environment variable). Remove it there."
    return True, "Removed. This tool does not use the key any more. It still works at the provider."


def rename_key(api, slot, label):
    """Give a key a name, like 'Office account'. Returns (True or False, message)."""
    code, label = find_key(api, slot), " ".join(str(label).split())
    if not code:
        return False, "This key does not exist any more."
    if not 0 < len(label) <= 30:
        return False, "Please type a name of 1 to 30 letters."
    if any(value in label for value in search_apis.slot_keys(all_apis()[api], slot).values()):
        return False, "The name cannot contain the key."
    search_apis.change_key(code, label=label)
    return True, "Saved."


def test_key(api, slot):
    """Ask the free usage page. This is never a paid search. Returns (works or not, message)."""
    code = find_key(api, slot)
    if not code:
        return False, "This key does not exist any more."
    if api not in USAGE_CHECKS:
        if search_apis.key_state(code):
            search_apis.mark_key(api, code, "")
        return True, "This provider has no free check. The next search will try the key."
    row = check_key(api, slot)
    if row["left"] is None:
        return False, row["status"]
    return row["left"] > 0, f"The key works. Left: {row['left']:,}" if row["left"] > 0 else "The key is right, but it has no credits left."


def auto_rotate():
    """Make a new key for every API that is low, if its provider allows it. Returns messages."""
    messages = []
    for row in get_usage():
        is_empty = row["status"] in ("Low", "Finished")
        if is_empty and row["can_auto_rotate"]:
            try:
                new_keys = KEY_MAKERS[row["api"]](search_apis.slot_keys(row["keys_needed"], row["slot"]))
            except ApiError as error:
                messages.append(f"{row['api']}: could not make a new key. {error}")
                continue
            messages.append(f"{row['api']}: {update_keys(row['api'], new_keys, row['slot'])[1]}")
        elif is_empty:
            messages.append(f"{row['api']} is low. Get a new key or more credits: {row['key_page']}")
    return messages


# =====================================================================
# TRY IT WITHOUT THE UI
# =====================================================================
def show_usage():
    table = Table(title=f"API usage, {time.strftime('%d %b %Y')}")
    for column in ("API", "Key", "Left", "Limit", "Our hits this month", "Status"):
        table.add_column(column)
    for row in get_usage():
        for item in row["keys"]:
            left, limit = [f"{value:,}" if value is not None else "-" for value in (item["left"], item["limit"])]
            table.add_row(row["api"], f"{item['label']} {item['key_ending']}", left, limit, str(item["hits"]), item["status"])
        if not row["keys"]:
            table.add_row(row["api"], "-", "-", "-", str(row["hits_this_month"]), row["status"])
    Console().print(table)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 1:
        show_usage()
        return
    api = " ".join(sys.argv[2:])
    if sys.argv[1] not in ("update", "add") or api not in all_apis():
        sys.exit(f"Use: python developer.py update NAME (or add NAME)\nNames: {', '.join(all_apis())}")
    print("Get a new key here:", KEY_PAGES[api])
    new_keys = {name: getpass.getpass(f"New {name}: ") for name in all_apis()[api]}
    print(update_keys(api, new_keys, 1 if sys.argv[1] == "update" else None)[1])


if __name__ == "__main__":
    main()
