"""
Django settings: only what this small website needs. One page, no database (so no 'migrate'), no login.

Start the website:  python manage.py runserver      (then open http://127.0.0.1:8000)
"""

import mimetypes
import os

from django.core.management.utils import get_random_secret_key

DEBUG = os.environ.get("DEBUG", "1") == "1"     # on = show errors on the page. Only for your own computer! Server: DEBUG=0
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "").split()     # empty + DEBUG = only this computer can open the website
SECRET_KEY = get_random_secret_key()    # nobody logs in, so it can be a new one at every start

INSTALLED_APPS = ["django.contrib.staticfiles", "comparison"]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",                # other websites cannot start a search
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,                   # find index.html in comparison/templates
}]

STATIC_URL = "static/"                  # style.css and the .js files are in comparison/static
STORAGES = {"staticfiles": {"BACKEND": "comparison.fresh_files.FreshFiles"}}         # your browser always gets the newest design
mimetypes.add_type("text/javascript", ".js")        # some Windows computers forget this, then the browser ignores the file

# The page asks for the progress twice a second. Without this line, that would fill your terminal.
LOGGING = {"version": 1, "incremental": True, "loggers": {"django.server": {"level": "WARNING"}}}

FILE_UPLOAD_MAX_MEMORY_SIZE = 9_000_000     # a photo (up to 8 MB) stays in memory, it is never saved on disk

TIME_ZONE = "Asia/Kolkata"
USE_THOUSAND_SEPARATOR = True           # show 4445 ratings as 4,445
