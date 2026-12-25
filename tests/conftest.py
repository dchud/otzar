from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import caches
from django.test import override_settings

from sources.openlibrary import OpenLibraryResult


@pytest.fixture(autouse=True)
def isolated_response_cache():
    """Give every test its own empty caches.

    ``sources.cache.ResponseCache`` is backed by Django's default cache,
    which this project configures as a file cache under ``DATA_DIR``. The
    SRU and VIAF clients consult it before issuing a request, so without
    isolation a response stored by one test would be served to the next:
    a test asserting on request counts would pass or fail depending on
    what ran before it, and running the suite would write into the
    developer's real cache directory.

    That is not a hypothetical. Removing this fixture makes
    ``test_search_by_author_cascades_on_empty`` fail, because its first
    cascade query is one an earlier test in the same module has already
    put in the cache -- so the request it expects never leaves.

    The fixture belongs here rather than beside a single test module
    because the ordering it defends against runs across modules, and the
    test it rescues is not one of the ones that added the caching.
    ``tests/e2e/`` inherits it as a subdirectory.

    Swapping in a per-test locmem backend removes both problems. The
    override is what makes the ordering guarantee; the clears defend
    against a locmem instance being reused across tests for the same
    LOCATION. The site password gate's cache is swapped the same way,
    in a LOCATION of its own, so that it stays apart from the default
    as it does in settings.
    """
    with override_settings(
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "otzar-test-response-cache",
            },
            "gate": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "otzar-test-gate-cache",
            },
        }
    ):
        for each in caches.all():
            each.clear()
        yield
        for each in caches.all():
            each.clear()


@pytest.fixture(autouse=True)
def filesystem_media_storage():
    """Keep media on the filesystem for every test.

    ``settings.py`` switches media to S3 when ``AWS_S3_MEDIA_BUCKET`` is
    set, and it loads the developer's ``.env``. A ``.env`` naming a
    bucket -- for a local check against a scratch bucket -- would
    otherwise move the whole suite onto S3: the tests that isolate media
    by pointing ``MEDIA_ROOT`` at a temporary directory would write to
    the bucket, or fail on the blocked socket. Tests of the S3 path
    override this themselves.
    """
    with override_settings(
        STORAGES={
            **settings.STORAGES,
            "default": {
                "BACKEND": "django.core.files.storage.FileSystemStorage"
            },
        }
    ):
        yield


@pytest.fixture(autouse=True)
def site_password_off():
    """Start every test with the site password gate off.

    ``settings.py`` reads ``SITE_PASSWORD`` from the developer's
    ``.env``, and a password there would put every page, the login
    pages included, behind the gate for the whole suite. Tests of the
    gate set the password themselves.
    """
    with override_settings(SITE_PASSWORD=""):
        yield


@pytest.fixture(autouse=True)
def open_library_has_nothing():
    """Have Open Library answer that it has no edition, unless a test
    says otherwise.

    An ISBN lookup asks it whenever no catalog has a record, which is
    what most tests of a lookup that finds nothing set up. They are
    about the catalogs, and each would otherwise ask Open Library over
    the blocked socket and list it among those that could not be
    searched. A test of what Open Library gives says so to the mock this
    yields, which stands in for ``sources.cascade.look_up``; the tests
    of ``sources.openlibrary`` stand in for its requests instead.
    """
    with patch(
        "sources.cascade.look_up",
        return_value=OpenLibraryResult(success=True),
    ) as look_up:
        yield look_up
