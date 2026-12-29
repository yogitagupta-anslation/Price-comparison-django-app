"""The website has one page: a form, and the results below it."""

from django import forms
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.utils.html import format_html

import price_compare as pc
from comparison import services


def two_lines(name, details):
    return format_html("<span>{} <small>{}</small></span>", name, details)


LEVELS = [
    ("low", two_lines("Low", "Free search, about 20 seconds")),
    ("medium", two_lines("Medium", "Uses API credits, about 1 minute")),
    ("high", two_lines("High", "More shops and API credits, about 2 minutes")),
    ("ultra", two_lines("Ultra", "Most shops and API credits, up to 3 minutes")),
]
CHOICES = [("1", "Prices"), ("2", "Reviews and ratings"), ("3", "Both")]


class SearchForm(forms.Form):
    """The same 3 questions as in the terminal. The page shows them in one search bar."""
    product = forms.CharField(max_length=2000, widget=forms.TextInput({"type": "search",
        "placeholder": "Product link or name, like iphone 18 pro 256gb", "aria-label": "Product link or name"}))
    level = forms.ChoiceField(choices=LEVELS, initial="low")                    # low = never uses API credits
    choice = forms.ChoiceField(label="Show", choices=CHOICES, initial="3")

    def clean_product(self):
        product = pc.check_product(self.cleaned_data["product"])
        if not product:
            raise forms.ValidationError("Add the brand and the model, for example: iphone 18 pro")
        return product


def index(request):
    form, result = SearchForm(request.POST or None), None
    if form.is_valid():
        result = services.search(**form.cleaned_data)
        if not result:
            form.add_error("product", pc.NOT_READABLE)
    page = render_to_string("comparison/index.html", {"form": form, "result": result}, request)
    return HttpResponse(pc.drop_half_emojis(page))


def progress(request):
    """While you wait, the page asks here what the search is doing. The same messages are in your terminal."""
    return JsonResponse({"messages": pc.messages})
