"""An ISBN that no catalog has is looked up in Open Library.

None of the catalogs has the 2003 Free Press paperback of the new Bill
James historical baseball abstract, and Open Library does. Its edition
is offered on a card that says it is not a library catalog's record,
and the record added from it is credited to Open Library. The catalogs
and Open Library answer from the test: Open Library with the answers it
gave for the book, saved.
"""

import threading
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from sources import openlibrary
from sources.sru import SRUResult
from tests.e2e.conftest import login

ISBN = "0743227220"
TITLE = "The new Bill James historical baseball abstract"
SAVED = Path(__file__).parents[1] / "fixtures" / "openlibrary"
NOTHING = SRUResult(
    success=True,
    data=(
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
        "<numberOfRecords>0</numberOfRecords></searchRetrieveResponse>"
    ),
)
# Longer than the test can need; Open Library still held after it fails
# the lookup instead of hanging the run.
RELEASE_TIMEOUT = 30


@pytest.fixture
def open_library(monkeypatch, open_library_has_nothing):
    """No catalog has the book, and Open Library answers for it as it
    did, once the test sets the event this gives. Until then it is still
    being asked."""
    monkeypatch.setattr(
        "sources.cascade.client_for",
        lambda catalog: Mock(search=Mock(return_value=NOTHING)),
    )
    saved = {
        openlibrary.BOOKS_API: SAVED / f"books-{ISBN}.json",
        f"{openlibrary.BASE_URL}/books/OL22378020M.json": (
            SAVED / f"edition-{ISBN}.json"
        ),
    }

    def get(url, **_):
        return httpx.Response(
            200,
            text=saved[url].read_text(),
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(openlibrary.httpx, "get", get)
    monkeypatch.setattr(openlibrary, "REQUEST_DELAY", 0)
    release = threading.Event()

    def look_up(isbn):
        if not release.wait(timeout=RELEASE_TIMEOUT):
            raise AssertionError("Open Library was never released")
        return openlibrary.look_up(isbn)

    open_library_has_nothing.side_effect = look_up
    yield release
    release.set()


@pytest.mark.django_db(transaction=True)
def test_an_isbn_no_catalog_has_is_found_in_open_library(
    page, live_server, staff_user, open_library
):
    ensure_fts_table()
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")
    page.get_by_label("ISBN").fill(ISBN)
    page.get_by_role("button", name="Look up").click()

    # It is asked after the catalogs of last resort, and the page says so.
    expect(page.get_by_text("Open Library: asking…")).to_be_visible(
        timeout=10000
    )
    expect(
        page.get_by_text("University of Minnesota Libraries: nothing found")
    ).to_be_visible()
    open_library.set()

    expect(
        page.get_by_role("heading", name=f"1 record for ISBN {ISBN}")
    ).to_be_visible(timeout=10000)
    card = page.get_by_role("article", name=f"{TITLE}, from Open Library")
    expect(card.get_by_text("not a library catalog's record")).to_be_visible()
    # The statement of responsibility, and the author.
    expect(card.get_by_text("Bill James", exact=True)).to_have_count(2)
    expect(card.get_by_text("New York : Free Press, 2003")).to_be_visible()
    # It sends no MARC, so there is none to open.
    expect(card.get_by_text("MARC", exact=True)).to_have_count(0)
    expect(page.get_by_text("Could not search")).to_have_count(0)

    card.get_by_role("link", name="Use this record").click()
    page.get_by_role("button", name="Add to catalog").click()
    added = page.get_by_role("status").filter(has_text="Added")
    added.get_by_role("link", name=TITLE).click()

    expect(page.get_by_role("heading", name=TITLE)).to_be_visible()
    expect(page.get_by_text("Record from Open Library")).to_be_visible()
    expect(page.get_by_text("OL22378020M")).to_be_visible()
