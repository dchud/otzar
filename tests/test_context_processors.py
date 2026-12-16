"""The main navigation's current section, read from the request."""

import pytest
from django.test import RequestFactory
from django.urls import resolve

from otzar.context_processors import nav_section


def _request(path):
    request = RequestFactory().get(path)
    request.resolver_match = resolve(path)
    return request


@pytest.mark.parametrize(
    "path,section",
    [
        ("/", "search"),
        ("/search/", "search"),
        ("/browse/", "browse"),
        ("/browse/authors/", "browse"),
        ("/browse/places/Jerusalem/", "browse"),
        ("/ingest/scan/", "add"),
        ("/ingest/scan-title/", "add"),
        ("/ingest/new/", "add"),
        ("/ingest/", "queue"),
        ("/ingest/queue/", "queue"),
        ("/accounts/login/", None),
        ("/ingest/edit/otzar-V2/", None),
    ],
)
def test_each_page_belongs_to_its_section(path, section):
    assert nav_section(_request(path)) == section


def test_a_request_that_matched_no_url_belongs_to_no_section():
    assert nav_section(RequestFactory().get("/no-such-page/")) is None
