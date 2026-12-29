from django.urls import path

from comparison import views

urlpatterns = [
    path("", views.index),                      # the page
    path("progress/", views.progress),          # what the search is doing now
]
