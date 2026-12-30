"""Read the saved product pages again, for the price history:  python manage.py update_prices"""

from django.core.management.base import BaseCommand

from comparison import history


class Command(BaseCommand):
    help = "Save today's price of every product that somebody searched in the last days. Uses no API."

    def handle(self, *args, **options):
        self.stdout.write("{} of {} pages updated.".format(*history.update()))
