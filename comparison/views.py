"""The website has one page: a form, and the results below it. The small functions at the end answer page.js."""

from django import forms
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.views.decorators.http import require_POST

import price_compare as pc
from comparison import assistant, countries, limits, rates, services, voice


def two_lines(name, details):
    return format_html("<span>{} <small>{}</small></span>", name, details)


LEVELS = [
    ("low", two_lines("Low", "Free search, about 30 seconds")),
    ("medium", two_lines("Medium", "Uses API credits, about 1 minute")),
    ("high", two_lines("High", "More shops and API credits, about 2 minutes")),
    ("ultra", two_lines("Ultra", "Most shops and API credits, up to 3 minutes")),
]
CHOICES = [("1", "Prices"), ("2", "Reviews and ratings"), ("3", "Both")]
COUNTRIES = [(country.code, two_lines(country.name, f"Prices in {country.currency}")) for country in countries.COUNTRIES.values()]
METHODS = [("link", "Link"), ("text", "Text"), ("image", "Image"), ("voice", "Voice")]


class SearchForm(forms.Form):
    """The questions of the search bar. The budget comes from page.js, when you typed something like 'under 20000'."""
    product = forms.CharField(max_length=2000, widget=forms.TextInput({"type": "search",
        "placeholder": "Product name, or best phone under 20000", "aria-label": "Product name or link"}))
    country = forms.ChoiceField(label="Location", choices=COUNTRIES, initial=countries.DEFAULT)
    level = forms.ChoiceField(label="Level", choices=LEVELS, initial="low")                    # low = never uses API credits
    choice = forms.ChoiceField(label="Show", choices=CHOICES, initial="3")
    min_price = forms.FloatField(required=False, min_value=0, widget=forms.HiddenInput)
    max_price = forms.FloatField(required=False, min_value=0, widget=forms.HiddenInput)
    trap = forms.CharField(required=False, widget=forms.TextInput({"tabindex": "-1", "autocomplete": "off"}))      # people do not see it, bots fill it in

    def clean_product(self):
        product = pc.check_product(self.cleaned_data["product"])
        if not product:
            raise forms.ValidationError("Add the brand and the model, for example: iphone 18 pro")
        return product


def run_search(request, form):
    """Returns the result, or None after it wrote the problem in the form."""
    question = dict(form.cleaned_data)
    try:
        if question.pop("trap"):
            raise assistant.Problem("This looks like a bot. Please load the page again.")
        limits.check(limits.visitor_of(request), "search")
    except assistant.Problem as problem:
        form.add_error("product", str(problem))
        return None
    result = services.search(**question)
    if not result:
        form.add_error("product", pc.NOT_READABLE)
    return result


def index(request):
    form, result = SearchForm(request.POST or None), None
    if form.is_valid():
        result = run_search(request, form)
    page = render_to_string("comparison/index.html", {
        "form": form, "result": result, "methods": METHODS, "voice_ready": voice.is_ready(),
        "currencies": services.CURRENCIES, "zones": {country.code: country.zones for country in countries.COUNTRIES.values()}}, request)
    return HttpResponse(pc.drop_half_emojis(page))


def progress(request):
    """While you wait, the page asks here what the search is doing. The same messages are in your terminal."""
    return JsonResponse({"messages": pc.messages})


# =====================================================================
# SMALL ANSWERS FOR page.js, BEFORE THE SEARCH
# =====================================================================
def answer(function, *question, limit=None):
    """Run it, and turn a problem into a text that the page can show. limit = (visitor, action), see limits.py"""
    try:
        if limit:
            limits.check(*limit)
        return JsonResponse(function(*question))
    except assistant.Problem as problem:
        return JsonResponse({"problem": str(problem)})


@require_POST
def understand(request):
    return answer(assistant.understand, request.POST.get("product"), request.POST.get("country"))


@require_POST
def suggest(request):
    return answer(assistant.suggest, *(request.POST.get(name, "") for name in ("product", "country", "level", "category")),
                  limit=(limits.visitor_of(request), "suggest"))


@require_POST
def recognise(request):
    return answer(assistant.recognise, request.FILES.get("photo"), request.POST.get("country"), request.POST.get("level"),
                  limit=(limits.visitor_of(request), "recognise"))


@require_POST
def hear(request):
    sound = request.FILES.get("sound")
    if not sound or sound.size > 600_000:
        return JsonResponse({"problem": "This recording is empty or too long. Please try again."})
    return answer(lambda: {"text": assistant.hear(sound.read(), request.POST.get("country"))}, limit=(limits.visitor_of(request), "hear"))


def exchange_rates(request):
    """For the approximate second price. An empty answer = no rates today."""
    return JsonResponse(rates.get_rates() or {})
