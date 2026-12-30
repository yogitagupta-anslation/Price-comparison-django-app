from django.conf import settings
from django.urls import path

from comparison import api, views

urlpatterns = [
    path("api/searches/", api.start),                       # for other websites: start a search
    path("api/searches/<str:key>/", api.progress),          # how far it is, and the result
]
if settings.DEBUG:                                          # the page itself has no login, so only on your own computer
    urlpatterns += [
        path("", views.index),                              # the page
        path("progress/", views.progress),                  # what the search is doing now
    ]
