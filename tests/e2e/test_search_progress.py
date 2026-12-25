"""While the catalogs are searched, the page says what each has said."""

from unittest.mock import patch

from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from sources import catalogs
from sources.cascade import CascadeResult
from tests.candidates import answers
from tests.e2e.conftest import login
from tests.e2e.test_ingest import MOCK_ISBN_RESULT

CATALOGS = {catalog.code: catalog for catalog in catalogs.CATALOGS}

LOOKUP = "**/ingest/isbn-lookup/"


def told_in_turn(found, steps):
    """An ISBN lookup that tells its progress as a slow one would: the
    first catalogs asked, one answering, the others with nothing, then
    the last resort asked, and *found* in the end. It holds at each
    step until the test lets it go on."""

    def lookup(isbn, progress=None, again=False):
        for code in ("NLI", "LC", "DNB"):
            progress(CATALOGS[code], None)
        steps.hold()
        progress(CATALOGS["NLI"], CascadeResult())
        progress(CATALOGS["LC"], CascadeResult(error="timed out"))
        steps.hold()
        progress(CATALOGS["DNB"], CascadeResult())
        progress(CATALOGS["K10PLUS"], None)
        steps.hold()
        progress(
            CATALOGS["K10PLUS"],
            CascadeResult(records=MOCK_ISBN_RESULT["NLI"]),
        )
        steps.hold()
        return found

    return lookup


@patch("ingest.views.isbn_lookup")
def test_an_isbn_lookup_shows_each_catalogs_answer(
    mock_lookup, page, live_server, staff_user, steps
):
    mock_lookup.side_effect = told_in_turn(answers(MOCK_ISBN_RESULT), steps)
    ensure_fts_table()
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")
    page.get_by_label("ISBN").fill("0875847625")
    page.get_by_role("button", name="Look up").click()

    expect(
        page.get_by_text("National Library of Israel: asking…")
    ).to_be_visible()
    expect(
        page.get_by_text("Deutsche Nationalbibliothek: asking…")
    ).to_be_visible()
    # The catalogs of last resort are not named before they are asked.
    expect(page.get_by_text("K10plus union catalog")).to_have_count(0)
    steps.release()

    expect(
        page.get_by_text("National Library of Israel: nothing found")
    ).to_be_visible()
    expect(page.get_by_text("Library of Congress: no answer")).to_be_visible()
    steps.release()

    expect(page.get_by_text("K10plus union catalog: asking…")).to_be_visible()
    steps.release()
    expect(
        page.get_by_text("K10plus union catalog: found 1 record")
    ).to_be_visible()
    steps.release()

    expect(
        page.get_by_role("link", name="Use this record").first
    ).to_be_visible(timeout=10000)
    expect(page.get_by_text("K10plus union catalog: found")).to_be_hidden()


@patch("ingest.views.isbn_lookup")
def test_the_next_lookup_starts_from_the_first_catalogs(
    mock_lookup, page, live_server, staff_user, steps
):
    """What one search heard is not shown for the next."""
    mock_lookup.side_effect = told_in_turn(answers(MOCK_ISBN_RESULT), steps)
    ensure_fts_table()
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")
    page.get_by_label("ISBN").fill("0875847625")
    page.get_by_role("button", name="Look up").click()
    steps.release(2)
    expect(page.get_by_text("K10plus union catalog: asking…")).to_be_visible()
    steps.release(2)
    expect(
        page.get_by_role("link", name="Use this record").first
    ).to_be_visible(timeout=10000)

    # Another book: the same ISBN would lead to the scan waiting for it,
    # without a search.
    page.get_by_label("ISBN").fill("9780827609426")
    page.get_by_role("button", name="Look up").click()
    expect(
        page.get_by_text("National Library of Israel: asking…")
    ).to_be_visible()
    expect(page.get_by_text("K10plus union catalog")).to_have_count(0)

    with page.expect_response(LOOKUP):
        steps.release_all()


@patch("ingest.views.isbn_lookup")
def test_searching_again_from_the_queue_shows_them_too(
    mock_lookup, page, live_server, staff_user, steps
):
    mock_lookup.side_effect = told_in_turn(answers(MOCK_ISBN_RESULT), steps)
    ensure_fts_table()
    ScanResult.objects.create(
        scan_type="isbn",
        isbn="0875847625",
        candidate_records=[],
        scanned_by=staff_user,
    )
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/queue/")
    page.get_by_role("button", name="Search again").click()

    expect(
        page.get_by_text("National Library of Israel: asking…")
    ).to_be_visible()
    steps.release()
    expect(page.get_by_text("Library of Congress: no answer")).to_be_visible()
    steps.release_all()
    expect(
        page.get_by_role("link", name="Use this record").first
    ).to_be_visible(timeout=10000)
