"""What a search of the catalogs has heard so far, for the page that
started it to show while it waits.

The page makes up a token for each search and sends it with the
search. The search, which runs inside that request, records under the
token each catalog as it is asked and as it answers; the page asks for
the record about once a second until its search is answered. The record
is kept in the default cache, a file cache, so that whichever worker
process the page's questions reach reads what the search's process
wrote.
"""

import re
import threading

from django.core.cache import cache

from sources.catalogs import in_use, searched_by_title

# A token the page made up: 32 hexadecimal digits. Anything else is
# no token, and the search keeps no record.
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")

# How long a record is kept: longer than any search runs.
KEPT = 10 * 60

# What a catalog has said, in the order a person reads it. One that could
# not be reached in the last five minutes is not asked at all.
ASKING, FOUND, NOTHING, UNANSWERED = "asking", "found", "nothing", "unanswered"
NOT_ASKED = "not asked"


def _key(user, token):
    return f"search-progress:{user.pk}:{token}"


def line(catalog, answer):
    """One catalog's line: its name, and what it has said so far, if
    *answer* is anything yet."""
    if answer is None:
        state = ASKING
    elif answer.records:
        state = FOUND
    elif answer.not_asked:
        state = NOT_ASKED
    elif answer.error:
        state = UNANSWERED
    else:
        state = NOTHING
    found = len(answer.records) if answer is not None else 0
    return {"name": catalog.name, "state": state, "found": found}


def first_asked(kind):
    """The lines a search starts with, before any catalog answers: an
    ISBN lookup's first group of catalogs, or those a title page is
    searched in. The rest of an ISBN lookup's are shown only if they are
    asked."""
    if kind == "title":
        catalogs = searched_by_title()
    else:
        catalogs = [c for c in in_use() if not c.last_resort]
    return [line(catalog, None) for catalog in catalogs]


class SearchProgress:
    """Records one search's lines as its catalogs are asked and answer.

    The catalogs answer on threads of their own, so the lines are kept
    here under a lock and written to the cache whole each time. A record
    the cache deletes to make room while the search runs is written
    again, complete, with the next line; until then the page keeps
    showing what it last had.
    """

    def __init__(self, key):
        self._key = key
        self._lines = {}
        self._lock = threading.Lock()

    @classmethod
    def for_request(cls, request):
        """The record for the search *request* starts, or None when it
        names no token."""
        token = request.POST.get("progress", "")
        if not TOKEN_RE.match(token):
            return None
        return cls(_key(request.user, token))

    def __call__(self, catalog, answer):
        with self._lock:
            self._lines[catalog.code] = line(catalog, answer)
            cache.set(self._key, list(self._lines.values()), KEPT)


def heard(user, token):
    """The lines recorded for *user*'s search *token*, or None when
    there are none."""
    if not TOKEN_RE.match(token or ""):
        return None
    return cache.get(_key(user, token))
