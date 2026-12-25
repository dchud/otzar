"""A volume of the Talmud searched for from its title page.

The National Library of Israel is asked for the volume and then for the
set it is part of. What it found is shown whichever of the two went
unanswered, and it is named as a catalog that could not be searched
only when it found nothing.
"""

import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from django.core.files.base import ContentFile
from playwright.sync_api import expect

from ingest.models import ScanResult
from sources.sru import SRUResult
from tests.e2e.conftest import login
from tests.photographs import jpeg_bytes

ANSWERS = Path(__file__).parent.parent / "fixtures" / "sru"
VOLUME = {
    "title": "מסכת בבא מציעא מן תלמוד בבלי",
    "publisher": 'הוצאת ח. וגשל בע"מ',
    "place": "ירושלים",
    "title_romanized": "Masekhet Bava metsia",
}
TIMED_OUT = SRUResult(success=False, error="Request timed out after 30s")
# Longer than the test can need; a catalog still held after it fails
# the search instead of hanging the run.
RELEASE_TIMEOUT = 30


@pytest.fixture
def catalogs(monkeypatch):
    """The National Library of Israel has two records for the volume
    and gives no answer when asked for its set. The Library of Congress
    gives no answer either, once the test sets the event this yields:
    until then the page shows what the first said and that the second
    is still being asked."""
    release = threading.Event()
    volume = SRUResult(
        success=True,
        data=(ANSWERS / "bava_metsia_jerusalem_nli.xml").read_text(),
    )

    def nli(query, max_records):
        return TIMED_OUT if 'alma.title="תלמוד בבלי"' in query else volume

    def lc(query, max_records):
        if not release.wait(timeout=RELEASE_TIMEOUT):
            raise AssertionError("the Library of Congress was never released")
        return TIMED_OUT

    searches = {"NLI": nli, "LC": lc}
    monkeypatch.setattr(
        "sources.cascade.client_for",
        lambda catalog: Mock(search=Mock(side_effect=searches[catalog.code])),
    )
    yield release
    release.set()


@pytest.mark.django_db(transaction=True)
def test_what_was_found_is_shown_when_the_search_for_the_set_goes_unanswered(
    page, live_server, staff_user, catalogs
):
    scan = ScanResult.objects.create(
        scan_type="ocr",
        status="pending",
        ocr_output=VOLUME,
        scanned_by=staff_user,
    )
    scan.image.save("page.jpg", ContentFile(jpeg_bytes()))
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan-title/")
    page.get_by_role(
        "button", name="Open what was read from this photograph"
    ).click()
    expect(page.get_by_label("Title", exact=True)).to_have_value(
        VOLUME["title"]
    )
    page.get_by_role("button", name="Search catalogs").click()

    expect(
        page.get_by_text("National Library of Israel: found 2 records")
    ).to_be_visible(timeout=10000)
    expect(page.get_by_text("Library of Congress: asking…")).to_be_visible()
    catalogs.set()

    expect(page.get_by_role("heading", name="2 records")).to_be_visible(
        timeout=10000
    )
    expect(page.get_by_role("link", name="Use this record")).to_have_count(2)
    expect(
        page.get_by_text("Could not search the Library of Congress.")
    ).to_be_visible()
    expect(
        page.get_by_text("Could not search the National Library of Israel")
    ).to_have_count(0)

    scan.refresh_from_db()
    assert len(scan.candidate_records) == 2
    assert scan.unanswered == ["LC"]
