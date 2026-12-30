from django.conf import settings
from django.urls import path

from comparison import api, developer_views, views

urlpatterns = [
    path("api/health/", api.health),                        # is the server awake?
    path("api/searches/", api.start),                       # for other websites: start a search
    path("api/searches/<str:key>/", api.progress),          # how far it is, and the result
    path("api/understand/", api.understand),                # a sentence -> product, budget, country ...
    path("api/suggest/", api.suggest),                      # "best phone under 20000" -> products to choose from
    path("api/recognise/", api.recognise),                  # a photo -> product names to choose from
    path("api/hear/", api.hear),                            # a recording -> text
]
if settings.DEBUG:                                          # the page itself has no login, so only on your own computer
    urlpatterns += [
        path("", views.index),                              # the page
        path("progress/", views.progress),                  # what the search is doing now
        path("understand/", views.understand),              # the same helpers as above, for the page
        path("suggest/", views.suggest),
        path("recognise/", views.recognise),
        path("hear/", views.hear),
        path("rates/", views.exchange_rates),
        path("developer/", developer_views.dashboard, name="developer"),                    # the API keys page
        path("developer/usage/", developer_views.usage),
        path("developer/key/", developer_views.replace_key, name="developer_key"),
        path("developer/login/", developer_views.login, name="developer_login"),
    ]
