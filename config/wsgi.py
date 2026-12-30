"""Used by a normal web server (WSGI). 'python manage.py runserver' uses this too."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()

from comparison import history          # only after Django has started

history.start_daily_update()
