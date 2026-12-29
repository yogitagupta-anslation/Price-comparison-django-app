"""
Developer tools: see how much of each API is left, and rotate (replace) its key.
These functions are made for the developer mode of the UI. The UI only has to call them:

    get_usage()                                    one row for each API, ready to show in a table
    update_keys("Serper", {"SERPER_API_KEY": "new key"})     the developer typed a new key
    auto_rotate()                                  make new keys, for providers that allow it

IMPORTANT: the UI must check that the user is a developer (login) before it calls these.

Until the UI is ready, try it here:
    python developer.py                 show the usage of all APIs
    python developer.py update Serper   type a new key (it stays hidden)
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
# keys = {"SERPAPI_API_KEY": "..."}. Each function returns (left, limit). None = not known.
# =====================================================================
def openwebninja_usage(keys):
    # "error 404" here means: the key is fine, but it is not subscribed to Real-Time Product Search
    data = call("GET", "https://api.openwebninja.com/usage", params={"api_id": "realtime_product_search"},
                headers={"x-api-key": keys["OPENWEBNINJA_API_KEY"]})
    quota = data["data"]["quotas"][0]
    return quota["remaining"], quota["limit"]


def serpapi_usage(keys):
    data = call("GET", "https://serpapi.com/account", params={"api_key": keys["SERPAPI_API_KEY"]})
    return data["total_searches_left"], data.get("searches_per_month")


def searchapi_usage(keys):
    data = call("GET", "https://www.searchapi.io/api/v1/me",
                headers={"Authorization": f"Bearer {keys['SEARCHAPI_API_KEY']}"})
    return data["account"]["remaining_searches"], data["account"].get("monthly_allowance") or None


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
}

# Providers that can make a new key by API: {"Name": function(old keys) -> new keys}
# EMPTY for now: we found no official way to do this for any of our 11 APIs.
KEY_MAKERS = {}


# =====================================================================
# 1. SHOW THE USAGE
# =====================================================================
def all_apis():
    """{'Serper': ['SERPER_API_KEY'], ...} Each API once, even if it is in many groups."""
    groups = [*search_apis.PRICE_GROUPS.values(), search_apis.WEB_GROUP]
    return {name: needed_keys for group in groups for name, function, needed_keys in group}


def is_low(left, limit):
    if left is None:
        return False
    return left <= (limit * LOW_PERCENT / 100 if limit else 10)


def check_api(name):
    """Everything the UI needs to show about one API. The full key is never included."""
    needed_keys = all_apis()[name]
    keys = {key_name: search_apis.key(key_name) for key_name in needed_keys}
    row = {"api": name, "keys_needed": needed_keys, "key_ending": "", "status": "No key",
           "left": None, "limit": None, "unit": "$" if name == "DataForSEO" else "searches",
           "hits_this_month": search_apis.count_hits(name),
           "key_page": KEY_PAGES[name], "can_auto_rotate": name in KEY_MAKERS}
    if not all(keys.values()):
        return row

    last_key = keys[needed_keys[-1]]
    row["key_ending"] = "..." + last_key[-4:] if len(last_key) >= 12 else "..."
    if name not in USAGE_CHECKS:
        return {**row, "status": "Key added (provider does not show usage)"}
    try:
        row["left"], row["limit"] = USAGE_CHECKS[name](keys)
        row["status"] = "Low" if is_low(row["left"], row["limit"]) else "OK"
    except ApiError as error:
        row["status"] = f"Problem: {error}"
        if name == "OpenWeb Ninja" and "404" in str(error):
            row["status"] = "Subscribe to Real-Time Product Search on their website"
    except (KeyError, IndexError, TypeError):
        row["status"] = "Problem: the provider changed its answer"
    return row


def get_usage():
    """One row for each API. All providers are asked at the same time."""
    with search_apis.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(check_api, all_apis()))


# =====================================================================
# 2. ROTATE A KEY
# =====================================================================
def save_keys(new_keys):
    """Change only these lines in .env.local. Everything else stays the same."""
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
    search_apis.KEYS.update(new_keys)                   # use the new key from now on, no restart needed


def update_keys(api, new_keys):
    """Check the new key and save it. Returns (True or False, message for the UI)."""
    if api not in all_apis():
        return False, f"Unknown API: {api}"
    new_keys = {name: str(value).strip() for name, value in new_keys.items()}
    if set(new_keys) != set(all_apis()[api]):
        return False, f"Please give: {', '.join(all_apis()[api])}"
    if any(not value or len(value.split()) != 1 for value in new_keys.values()):
        return False, "A key cannot be empty or contain spaces."

    if api not in USAGE_CHECKS:
        save_keys(new_keys)
        return True, "Saved. This provider has no free check, so the key is not tested yet."
    try:
        left, limit = USAGE_CHECKS[api](new_keys)
    except ApiError as error:
        return False, f"Not saved, the old key stays. {error}"
    except (KeyError, IndexError, TypeError):
        save_keys(new_keys)
        return True, "Saved. The provider accepted the key, but did not show the usage."
    save_keys(new_keys)
    return True, f"Saved. The new key works. Left: {left:,}"


def auto_rotate():
    """Make a new key for every API that is low, if its provider allows it. Returns messages."""
    messages = []
    for row in get_usage():
        if row["status"] == "Low" and row["can_auto_rotate"]:
            old_keys = {name: search_apis.key(name) for name in row["keys_needed"]}
            try:
                new_keys = KEY_MAKERS[row["api"]](old_keys)
            except ApiError as error:
                messages.append(f"{row['api']}: could not make a new key. {error}")
                continue
            messages.append(f"{row['api']}: {update_keys(row['api'], new_keys)[1]}")
        elif row["status"] == "Low":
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
        left, limit = [f"{value:,}" if value is not None else "-" for value in (row["left"], row["limit"])]
        table.add_row(row["api"], row["key_ending"] or "-", left, limit,
                      str(row["hits_this_month"]), row["status"])
    Console().print(table)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 1:
        show_usage()
        return
    api = " ".join(sys.argv[2:])
    if sys.argv[1] != "update" or api not in all_apis():
        sys.exit(f"Use: python developer.py update NAME\nNames: {', '.join(all_apis())}")
    print("Get a new key here:", KEY_PAGES[api])
    print(update_keys(api, {name: getpass.getpass(f"New {name}: ") for name in all_apis()[api]})[1])


if __name__ == "__main__":
    main()
