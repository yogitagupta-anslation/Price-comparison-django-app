"""
Protects the website from bots: how much one visitor may do in one hour.
The limit for all visitors together (calls of one API per day) is DAILY_CALLS in search_apis.py.

You on your own computer have no limit.
Another website that uses our JSON API sends the header X-Visitor (see README.md), because all its visitors come from one address.
"""

import time
from threading import Lock

from comparison.assistant import Problem

PER_HOUR = {"search": 10, "suggest": 20, "recognise": 10, "hear": 20}
HOUR = 60 * 60
visits, visits_lock = [], Lock()            # [(time, visitor, "search")], only of the last hour and only in memory


class TooMany(Problem):
    """This visitor did it too often."""


def visitor_of(request):
    """The address of the visitor, or '' for you on your own computer."""
    address = request.META.get("REMOTE_ADDR", "")
    if address not in ("127.0.0.1", "::1"):
        return address
    return request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()       # a proxy on this computer adds the real address at the end


def check(visitor, action):
    """Count this visit. Raises TooMany if it is over the limit."""
    if not visitor:
        return
    now = time.time()
    with visits_lock:
        visits[:] = [visit for visit in visits if visit[0] > now - HOUR]
        times = [when for when, who, what in visits if (who, what) == (visitor, action)]
        if len(times) >= PER_HOUR[action]:
            minutes = int((times[0] + HOUR - now) / 60) + 1
            raise TooMany(f"You did this {len(times)} times in the last hour. Please try again in {minutes} minute{'s' if minutes > 1 else ''}.")
        visits.append((now, visitor, action))
