"""A catalog that did not answer is not asked again for a while, except
by Search again.

Two books are looked up by ISBN, one after the other. No catalog has
either, so the catalogs of last resort are asked, and the K10plus union
catalog gives no answer to the first. The second lookup does not ask it,
and says so. Search again from the second book's row in the review queue
asks it, and it has the book.
"""

import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from sources.sru import SRUResult
from tests.e2e.conftest import login

FIRST, SECOND = "0875847625", "9780452265332"
NOTHING = SRUResult(
    success=True,
    data=(
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
        "<numberOfRecords>0</numberOfRecords></searchRetrieveResponse>"
    ),
)
FOUND = SRUResult(
    success=True,
    data=(
        Path(__file__).parents[1]
        / "fixtures"
        / "sru"
        / "new_ideas_k10plus.xml"
    ).read_text(),
)
TIMED_OUT = SRUResult(success=False, error="Request timed out after 30s")
NOT_ASKED = "not asked, because it did not answer in the last five minutes"
# Longer than the test can need; a catalog still held after it fails
# the search instead of hanging the run.
RELEASE_TIMEOUT = 30


def answering(*turns):
    """A catalog's search that gives the first of *turns* to its first
    query, the second to its second, and the last to every query after.
    A turn is an SRUResult, or an event and the SRUResult it gives once
    the test sets the event."""
    turns = list(turns)

    def search(query, max_records):
        turn = turns.pop(0) if len(turns) > 1 else turns[0]
        if isinstance(turn, tuple):
            release, turn = turn
            if not release.wait(timeout=RELEASE_TIMEOUT):
                raise AssertionError(f"{query} was never released")
        return turn

    return Mock(side_effect=search)


@pytest.fixture
def catalogs(monkeypatch):
    """Each catalog's search, by its code, and the two events that let
    a catalog answer: the University of Pennsylvania Libraries' to the
    second lookup, and the K10plus union catalog's to any query after
    the first. Until then each is still being asked."""
    held = {"PENN": threading.Event(), "K10PLUS": threading.Event()}
    searches = {
        "NLI": answering(NOTHING),
        "LC": answering(NOTHING),
        "DNB": answering(NOTHING),
        "K10PLUS": answering(TIMED_OUT, (held["K10PLUS"], FOUND)),
        "PENN": answering(NOTHING, (held["PENN"], NOTHING), NOTHING),
        "UMN": answering(NOTHING),
    }
    monkeypatch.setattr(
        "sources.cascade.client_for",
        lambda catalog: Mock(search=searches[catalog.code]),
    )
    yield searches, held
    for event in held.values():
        event.set()


def _look_up(page, isbn):
    page.get_by_label("ISBN").fill(isbn)
    page.get_by_role("button", name="Look up").click()


@pytest.mark.django_db(transaction=True)
def test_a_catalog_that_did_not_answer_is_asked_again_by_search_again(
    page, live_server, staff_user, catalogs
):
    searches, held = catalogs
    ensure_fts_table()
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    _look_up(page, FIRST)
    expect(
        page.get_by_role("heading", name=f"No records for ISBN {FIRST}")
    ).to_be_visible(timeout=10000)
    expect(
        page.get_by_text("Could not search the K10plus union catalog.")
    ).to_be_visible()
    expect(page.get_by_text(NOT_ASKED)).to_have_count(0)

    # The next lookup answers for it at once. Were it asked, it would be
    # held until the end of the test, and no results would come.
    _look_up(page, SECOND)
    expect(
        page.get_by_text(f"K10plus union catalog: {NOT_ASKED}")
    ).to_be_visible(timeout=10000)
    expect(
        page.get_by_text("University of Pennsylvania Libraries: asking…")
    ).to_be_visible()
    held["PENN"].set()
    expect(
        page.get_by_role("heading", name=f"No records for ISBN {SECOND}")
    ).to_be_visible(timeout=10000)
    expect(
        page.get_by_text(
            f"Could not search the K10plus union catalog ({NOT_ASKED})."
        )
    ).to_be_visible()
    assert searches["K10PLUS"].call_count == 1

    # The review queue says so too, and Search again asks it.
    page.goto(f"{live_server.url}/ingest/queue/")
    row = page.get_by_role("article", name=f"ISBN {SECOND}")
    expect(
        row.get_by_text(
            f"Could not search the K10plus union catalog ({NOT_ASKED})."
        )
    ).to_be_visible()
    row.get_by_role("button", name="Search again").click()
    expect(page.get_by_text("K10plus union catalog: asking…")).to_be_visible(
        timeout=10000
    )
    held["K10PLUS"].set()
    expect(page.get_by_role("link", name="Use this record")).to_be_visible(
        timeout=10000
    )
    expect(page.get_by_text(NOT_ASKED)).to_have_count(0)
    assert searches["K10PLUS"].call_count == 2
