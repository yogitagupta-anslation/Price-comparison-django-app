"""Adds the time of the last change to every .css and .js link, so your browser never shows an old design."""

import os

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import StaticFilesStorage


class FreshFiles(StaticFilesStorage):
    def url(self, name):
        """'comparison/style.css' -> '/static/comparison/style.css?v=1767073612'"""
        address, file = super().url(name), finders.find(name)
        return f"{address}?v={int(os.path.getmtime(file))}" if file and name.endswith((".css", ".js")) else address
