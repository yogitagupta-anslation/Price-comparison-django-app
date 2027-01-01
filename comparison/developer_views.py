"""
The API keys page (developer mode): http://127.0.0.1:8000/developer/
It shows how much of each key is used and left. You can add, replace, rename, test and remove keys. The logic is in developer.py.

It only works on your own computer. Do you want a password too? Add this line to .env.local and restart:
    DEVELOPER_PASSWORD=your password
"""

import hmac
import time
from datetime import datetime
from functools import wraps

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

import developer
import price_compare as pc
from comparison import search_apis

LOGIN_HOURS = 12
BUTTONS = [("replace", "Replace"), ("test", "Test"), ("rename", "Rename"), ("remove", "Remove")]       # for every key
ALSO_USED_FOR = {"SerpApi": ["Image search (Ultra)"], "Gemini": ["Image search (High, Ultra)"]}         # not a group in search_apis.py


# =====================================================================
# WHO MAY OPEN THE PAGE
# =====================================================================
def password():
    return search_apis.key("DEVELOPER_PASSWORD")


def is_logged_in(request):
    cookie = request.get_signed_cookie("developer", "", max_age=LOGIN_HOURS * 3600)
    return not password() or hmac.compare_digest(cookie.encode(), b"yes")


def only_developer(view):
    """Only this computer, and only with the password if you have set one."""
    @wraps(view)
    def check(request, *args):
        if request.META["REMOTE_ADDR"] not in ("127.0.0.1", "::1"):
            raise Http404
        if not is_logged_in(request):
            return render(request, "comparison/developer_login.html", status=403)
        return view(request, *args)
    return never_cache(check)


@require_POST
def login(request):
    if hmac.compare_digest(request.POST.get("password", "").encode(), password().encode()):
        answer = redirect("developer")
        answer.set_signed_cookie("developer", "yes", max_age=LOGIN_HOURS * 3600, httponly=True, samesite="Strict")
        return answer
    time.sleep(1)               # so nobody can try thousands of passwords
    return render(request, "comparison/developer_login.html", {"error": "Wrong password. Please try again."}, status=403)


# =====================================================================
# THE TABLE: THE APIS AND THEIR KEYS
# =====================================================================
def amount(number, unit):
    """(0.4, '$') -> '$0.40' and (2300, 'searches') -> '2,300'"""
    if number is None:
        return ""
    return f"${number:,.2f}" if unit == "$" else f"{number:,}"


def renew_text(row):
    """'5 Jan 2027, in 6 days' if the provider tells the date, or else what we know about this provider."""
    try:
        day = datetime.fromisoformat(str(row["renews"])).date()
    except ValueError:
        if row.get("until"):
            return f"Tried again after {datetime.fromtimestamp(row['until']):%d %b, %H:%M}"
        return developer.CREDIT_RULES.get(row["api"], "The provider does not show a date")
    days = (day - datetime.now().date()).days
    when = "today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}" if days > 0 else "already over"
    return f"{day.day} {day:%b %Y}, {when}"


def used_for(api):
    groups = {**search_apis.PRICE_GROUPS, "Web search": search_apis.WEB_GROUP}
    names = [name for name, group in groups.items() if api in [item[0] for item in group]]
    return ", ".join(names + ALSO_USED_FOR.get(api, []))


def used_in(api):
    """The modes that call this API: ['Medium (backup)', 'High']. Backup = only if the APIs before it find nothing."""
    modes = []
    for name, level in pc.LEVELS.items():
        lists = [names for names in level["apis"].values() if api in names]
        is_backup = not level["use_all_apis"] and all(names[0] != api for names in lists)
        modes += [name.title() + (" (backup)" if is_backup else "")] if lists else []
    return modes


def make_key(key, row):
    """Everything that developer_apis.html shows about one key of an API."""
    left, limit, status = key["left"], key["limit"], key["status"]
    colours = {"OK": "green", "Low": "amber", "Checking": "", "Finished": "bad", "Wrong key": "bad"}
    if status in colours:
        short, long = status, ""
    elif status.startswith("Key added"):
        short, long = "Key added", "This provider shows no usage"
    else:
        short, long = "Problem", status.removeprefix("Problem: ")
    return {**key, "short_status": short, "long_status": long, "colour": colours.get(status, "bad" if short == "Problem" else ""),
            "left_text": amount(left, row["unit"]), "limit_text": amount(limit, row["unit"]),
            "percent": max(0, min(100, round(left / limit * 100))) if limit and left is not None else None,
            "renew_text": renew_text({**key, "api": row["api"]})}


def make_row(row):
    """Everything that developer_apis.html shows about one API."""
    return {**row, "keys": [make_key(key, row) for key in row["keys"]], "is_full": len(row["keys"]) >= search_apis.MAX_KEYS,
            "used_for": used_for(row["api"]), "used_in": used_in(row["api"])}


def show(rows, asked):
    rows = [make_row(row) for row in rows]
    ready = [row for row in rows if row["keys"]]
    return {"asked": asked, "ready": ready, "actions": BUTTONS, "missing": [row for row in rows if not row["keys"]],
            "month": datetime.now().strftime("%B"), "month_hits": sum(row["hits_this_month"] for row in rows),
            "all_hits": sum(row["hits_total"] for row in rows),
            "warnings": sum(any(key["colour"] in ("amber", "bad") for key in row["keys"]) for row in ready)}


# =====================================================================
# THE PAGES
# =====================================================================
@only_developer
def dashboard(request):
    """Opens at once with our own numbers. developer.js then gets the numbers of the providers from usage()."""
    return render(request, "comparison/developer.html", show(developer.get_usage(ask=False), asked=False))


@only_developer
def usage(request):
    return render(request, "comparison/developer_apis.html", show(developer.get_usage(), asked=True))


@only_developer
@require_POST
def replace_key(request):
    """All buttons of a key. action = add, replace (normal), rename, test or remove. slot = 1 to 9, which key."""
    fields = request.POST.dict()
    fields.pop("csrfmiddlewaretoken", None)
    api, action, slot, label = [fields.pop(name, normal) for name, normal in (("api", ""), ("action", "replace"), ("slot", "1"), ("label", ""))]
    slot = int(slot) if slot in list("123456789") else 0
    actions = {"add": lambda: developer.update_keys(api, fields, slot=None), "replace": lambda: developer.update_keys(api, fields, slot),
               "rename": lambda: developer.rename_key(api, slot, label), "test": lambda: developer.test_key(api, slot),
               "remove": lambda: developer.remove_key(api, slot)}
    if action not in actions or not slot:
        return JsonResponse({"saved": False, "message": "This page is old. Please open it again."})
    saved, message = actions[action]()
    return JsonResponse({"saved": saved, "message": message})
