"""
The JSON API for other websites (the Anslation AppStore). A search takes 20 seconds to 3 minutes, so it runs in the
background: POST api/searches/ starts one and gives its id, GET api/searches/<id>/ says how far it is.

All searches are kept in memory, so start the service with ONE process:
    gunicorn config.wsgi --workers 1 --threads 8
"""

import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import time
from threading import Lock, Thread

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

import price_compare as pc
from comparison import services

API_TOKEN = os.environ.get("API_TOKEN", "")
MAX_WAITING = 4                 # searches run one after the other, so more than this would wait too long
KEEP_SECONDS = 15 * 60          # how long a finished search can still be read

jobs, jobs_lock = {}, Lock()


def error(text, status):
    return JsonResponse({"error": text}, status=status)


def is_allowed(request):
    """Only a website that knows the token. On your own computer (DEBUG) your programs can also use it without one,
    but not a website that is open in your browser. Browsers always send "Origin" when they POST."""
    if not API_TOKEN:
        return settings.DEBUG and "Origin" not in request.headers
    return hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {API_TOKEN}".encode())


def is_public(product):
    """False for a link to this server or to its own network. Everything else, also a name, is fine."""
    if not product.lower().startswith("http"):      # compare() opens everything that starts with http
        return True
    # Only normal links, because a browser also opens strange ones like http:/127.0.0.1
    link = re.match(r"https?://([\w.-]+)(:\d+)?([/?#]|$)", product, re.I)
    try:
        found = socket.getaddrinfo(link.group(1), None) if link else []
        return bool(found) and all(ipaddress.ip_address(item[4][0]).is_global for item in found)
    except (OSError, ValueError):                   # no such website, or a broken link
        return False


def to_json(result, choice):
    """The same as on the page, but links are plain addresses and not HTML."""
    page = services.prepare(result, choice)
    for row in [*page["rows"], page["best"] or {}]:
        row.pop("link", None)
    page["unread"] = [{"url": url, "name": pc.site_name(url)} for url in result["unread"]]
    return page


def run(job, product, level, choice):
    try:
        with services.one_search:
            job["runs"] = True
            result = pc.compare(product, level, choice)
            job["messages"] = list(pc.messages)
        if result:
            job.update(status="done", result=to_json(result, choice))
        else:
            job.update(status="failed", error=pc.NOT_READABLE)
    except Exception:                               # the visitor gets a normal message, the reason is in the terminal
        pc.console.print_exception()
        job.update(status="failed", error="The search stopped. Please try again.")
    finally:
        job.update(runs=False, ended=time.time())


@csrf_exempt                                        # no cookies here: the token decides who can use it
def start(request):
    if not is_allowed(request):
        return error("Wrong or missing token.", 401)
    if request.method != "POST":
        return error("Send a POST request.", 405)
    try:
        data = json.loads(request.body)
        product, level, choice = str(data["product"]).strip()[:2000], data["level"], data["choice"]
    except (ValueError, KeyError, TypeError):
        return error("Send product, level and choice as JSON.", 400)
    if level not in list(pc.LEVELS) or choice not in ("1", "2", "3"):
        return error("This level or choice does not exist.", 422)
    product = pc.check_product(product)
    if not product:
        return error("Add the brand and the model, for example: iphone 18 pro", 422)
    if not is_public(product):
        return error("Use the link of a product page in an online shop.", 422)

    with jobs_lock:
        for old in [key for key, job in jobs.items() if job.get("ended", time.time()) < time.time() - KEEP_SECONDS]:
            del jobs[old]
        if sum(job["status"] == "running" for job in jobs.values()) >= MAX_WAITING:
            return error("Many people are searching right now. Please try again in a minute.", 429)
        key = secrets.token_urlsafe(16)
        job = jobs[key] = {"status": "running", "messages": [], "runs": False}
    Thread(target=run, args=(job, product, level, choice), daemon=True).start()
    return JsonResponse({"id": key}, status=202)


def progress(request, key):
    if not is_allowed(request):
        return error("Wrong or missing token.", 401)
    job = jobs.get(key)
    if not job:
        return error("This search does not exist.", 404)
    # Only the search that runs now may show the messages. All others wait for their turn.
    messages = list(pc.messages) if job["runs"] else job["messages"]
    answer = {"status": job["status"], "messages": messages}
    answer.update({name: job[name] for name in ("result", "error") if name in job})
    return JsonResponse(json.loads(pc.drop_half_emojis(json.dumps(answer, ensure_ascii=False, default=str))))
