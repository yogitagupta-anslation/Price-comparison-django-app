"""The addresses of the website. All of them are in comparison/urls.py"""

from django.urls import include, path

urlpatterns = [path("", include("comparison.urls"))]
