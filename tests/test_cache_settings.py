"""The caches as settings.py sets them.

Every test runs with locmem caches in their place (tests/conftest.py),
so these read the settings module itself.
"""

from otzar import settings as project
from otzar.middleware import TRIES_CACHE

FILE_CACHE = "django.core.cache.backends.filebased.FileBasedCache"


def test_the_default_cache_holds_a_month_of_answers():
    default = project.CACHES["default"]

    assert default["BACKEND"] == FILE_CACHE
    assert default["OPTIONS"]["MAX_ENTRIES"] == 10_000


def test_the_gate_counts_have_a_file_cache_of_their_own():
    # A file cache, so that both worker processes read the same counts,
    # and in a directory of its own, so that filling the default cache
    # cannot delete them.
    gate = project.CACHES[TRIES_CACHE]

    assert TRIES_CACHE != "default"
    assert gate["BACKEND"] == FILE_CACHE
    assert gate["LOCATION"] != project.CACHES["default"]["LOCATION"]
