"""
The JSON API for other websites (the Anslation AppStore). A search takes 20 seconds to 3 minutes, so it runs in the
background: POST api/searches/ starts one and gives its id, GET api/searches/<id>/ says how far it is.

All searches are kept in memory, so start the service with ONE process:
    gunicorn config.wsgi --workers 1 --threads 8
"""

import hmac
import json
import os
import secrets
import time
from threading import Lock, Thread

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

import price_compare as pc
from comparison import assistant, countries, history, limits, services

API_TOKEN = os.environ.get("API_TOKEN", "")
MAX_WAITING = 4                 # searches run one after the other, so more than this would wait too long
KEEP_SECONDS = 15 * 60          # how long a finished search can still be read
SAME_SECONDS = 10 * 60          # the same search again in this time: we give the answer that we already have

jobs, jobs_lock = {}, Lock()


def error(text, status):
    return JsonResponse({"error": text}, status=status)


def is_allowed(request):
    """Only a website that knows the token. On your own computer (DEBUG) your programs can also use it without one,
    but not a website that is open in your browser. Browsers always send "Origin" when they POST."""
    if not API_TOKEN:
        return settings.DEBUG and "Origin" not in request.headers
    return hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {API_TOKEN}".encode())


def visitor_of(request):
    """Who uses the other website. Without this header we do not know it, then only the daily limit of the APIs helps."""
    return request.headers.get("X-Visitor", "").strip()[:100]


def to_json(result, choice, budget=(None, None)):
    """The same as on the page, but links are plain addresses and not HTML."""
    page = services.prepare(result, choice, budget)
    for row in [*page["rows"], page["best"] or {}]:
        row.pop("link", None)
    if page["your_link"]:
        page["your_link"]["link"] = result["your_link"]["url"]
    page["price_history"] = history.for_products(result["products"]) if page["show_prices"] else None
    refused = result.get("refused", ())
    page["unread"] = [{"url": url, "name": pc.site_name(url), "refused": pc.site_name(url) in refused} for url in result["unread"]]
    del page["refused"]                             # here it is a part of "unread"
    return page


def run(job, product, level, choice, country=countries.DEFAULT, budget=(None, None)):
    try:
        with services.one_search:
            job["runs"] = True
            result = services.find(product, level, choice, country)
            job["messages"] = list(pc.messages)
        if result:
            job.update(status="done", result=to_json(result, choice, budget))
        else:
            job.update(status="failed", error=pc.NOT_READABLE)
    except Exception:                               # the visitor gets a normal message, the reason is in the terminal
        pc.console.print_exception()
        job.update(status="failed", error="The search stopped. Please try again.")
    finally:
        job.update(runs=False, ended=time.time())


def find_same(question):
    """Somebody asks the same right now, or did it a moment ago. Then nobody has to wait for a second search."""
    newest = time.time() - SAME_SECONDS
    return next((key for key, job in jobs.items() if job.get("question") == question
                 and (job["status"] == "running" or job["status"] == "done" and job.get("ended", time.time()) > newest)), None)


def health(request):
    """For the server: is the program running?"""
    return JsonResponse({"ok": True})


@csrf_exempt                                        # no cookies here: the token decides who can use it
def start(request):
    if not is_allowed(request):
        return error("Wrong or missing token.", 401)
    if request.method != "POST":
        return error("Send a POST request.", 405)
    try:
        data = json.loads(request.body)
        product, level, choice = str(data["product"]).strip()[:2000], data["level"], data["choice"]
        country = data.get("country") or countries.DEFAULT                          # these three are optional
        budget = tuple(float(data[name]) if data.get(name) else None for name in ("min_price", "max_price"))
        if not all(price is None or 0 <= price < 1e12 for price in budget):         # also refuses NaN
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return error("Send product, level and choice as JSON.", 400)
    if country not in list(countries.COUNTRIES):
        return error(f"This country does not exist. Use one of: {', '.join(countries.COUNTRIES)}.", 422)
    if level not in list(pc.LEVELS) or choice not in ("1", "2", "3"):
        return error("This level or choice does not exist.", 422)
    product = pc.check_product(product)
    if not product:
        return error("Add the brand and the model, for example: iphone 18 pro", 422)
    if not pc.is_public(product):
        return error("Use the link of a product page in an online shop.", 422)

    with jobs_lock:
        for old in [key for key, job in jobs.items() if job.get("ended", time.time()) < time.time() - KEEP_SECONDS]:
            del jobs[old]
        question = (product, level, choice, country, budget)
        same = find_same(question)
        if same:
            return JsonResponse({"id": same}, status=202)
        if sum(job["status"] == "running" for job in jobs.values()) >= MAX_WAITING:
            return error("Many people are searching right now. Please try again in a minute.", 429)
        try:
            limits.check(visitor_of(request), "search")
        except limits.TooMany as problem:
            return error(str(problem), 429)
        key = secrets.token_urlsafe(16)
        job = jobs[key] = {"status": "running", "messages": [], "runs": False, "question": question}
    Thread(target=run, args=(job, product, level, choice, country, budget), daemon=True).start()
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


# =====================================================================
# BEFORE A SEARCH: the same helpers as on the page (assistant.py). Send a normal form (multipart/form-data)
# =====================================================================
def answer(request, function, *question, limit=None):
    if not is_allowed(request):
        return error("Wrong or missing token.", 401)
    if request.method != "POST":
        return error("Send a POST request.", 405)
    try:
        if limit:
            limits.check(visitor_of(request), limit)
        return JsonResponse(function(*question))
    except limits.TooMany as problem:
        return error(str(problem), 429)
    except assistant.Problem as problem:
        return error(str(problem), 422)


def read(request, *names):
    """The text fields of a request that is allowed. Do not read anything from strangers."""
    return [request.POST.get(name, "") for name in names] if is_allowed(request) else [""] * len(names)


@csrf_exempt
def understand(request):
    return answer(request, assistant.understand, *read(request, "product", "country"))


@csrf_exempt
def suggest(request):
    return answer(request, assistant.suggest, *read(request, "product", "country", "level", "category"), limit="suggest")


@csrf_exempt
def recognise(request):
    photo = request.FILES.get("photo") if is_allowed(request) else None
    return answer(request, assistant.recognise, photo, *read(request, "country", "level"), limit="recognise")


@csrf_exempt
def hear(request):
    sound = request.FILES.get("sound") if is_allowed(request) else None
    if sound and sound.size > 600_000:
        return error("This recording is too long.", 422)
    return answer(request, lambda: {"text": assistant.hear(sound.read() if sound else b"", *read(request, "country"))}, limit="hear")
