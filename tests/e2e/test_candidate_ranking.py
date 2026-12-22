"""End-to-end tests: catalog candidates ordered by agreement with the page."""

import os
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from sources.cascade import CascadeResult
from sources.marc import extract_marc_records, parse_record
from tests import test_marc as marc_fixtures
from tests.e2e.conftest import login

FIXTURE_IMAGE = os.path.join(
    os.path.dirname(__file__), "..", "fixtures", "title_pages", "blank.jpg"
)

# What the OCR reads off the title page of the LC fixture's book. The
# date is the one field that disagrees with the record, so the card
# shows both kinds of verdict.
PAGE = {
    "title": "איש ההלכה",
    "subtitle": None,
    "author": "יוסף דב סולובייצ'יק",
    "publisher": "Sefer Press",
    "place": "Jerusalem",
    "date": "1990",
    "title_romanized": "Halakhic man",
    "author_romanized": "Joseph Dov Soloveitchik",
}


def _parsed(sru_xml: str) -> dict:
    _, records = extract_marc_records(sru_xml)
    return parse_record(records[0])


@pytest.mark.django_db(transaction=True)
class TestCandidateRanking:
    """NLI used to come first whatever the page said; now the match does."""

    def _pending_scan(self, staff_user):
        scan = ScanResult.objects.create(
            scan_type="ocr",
            status="pending",
            ocr_output=PAGE,
            scanned_by=staff_user,
        )
        with open(FIXTURE_IMAGE, "rb") as fh:
            scan.image.save("blank.jpg", ContentFile(fh.read()))
        return scan

    def _search(self, page, live_server, scan):
        page.goto(f"{live_server.url}/ingest/scan-title/")
        expect(page.locator(f"#title-page-card-{scan.pk}")).to_be_visible(
            timeout=10000
        )
        page.get_by_role(
            "button", name="Open what was read from this photograph"
        ).click()
        expect(page.get_by_text("Read from the photo")).to_be_visible(
            timeout=10000
        )
        page.click('#search-controls button[type="submit"]')
        expect(
            page.get_by_role("link", name="Use this record").first
        ).to_be_visible(timeout=10000)

    def test_best_match_comes_first_across_catalogs(
        self, page, live_server, staff_user
    ):
        ensure_fts_table()
        scan = self._pending_scan(staff_user)
        login(page, live_server)

        with patch("ingest.views.title_search") as search:
            search.return_value = {
                "NLI": CascadeResult(
                    records=[_parsed(marc_fixtures.NLI_SRU_XML)]
                ),
                "LC": CascadeResult(
                    records=[_parsed(marc_fixtures.LC_SRU_XML)]
                ),
            }
            self._search(page, live_server, scan)

        expect(
            page.get_by_role("heading", name="most like the title page first")
        ).to_be_visible()

        cards = page.get_by_role("article", name=", from the ")
        expect(cards).to_have_count(2)
        first, second = cards.nth(0), cards.nth(1)
        expect(first).to_contain_text("Halakhic man")
        expect(first).to_contain_text("Library of Congress")
        expect(second).to_contain_text("מאה שערים")
        expect(second).to_contain_text("National Library of Israel")

        # Each says why it sits where it does.
        expect(first).to_contain_text(
            "title, author, publisher and place agree; date differs"
        )
        expect(second).not_to_contain_text("agree")

        # The list is evidence, not a decision: every record can still be
        # used, and nothing has been chosen.
        expect(page.get_by_role("link", name="Use this record")).to_have_count(
            2
        )

        # Using the first adds the record that was shown first, so the
        # stored order is the shown order.
        first.get_by_role("link", name="Use this record").click()
        expect(page.get_by_role("article")).to_contain_text("Halakhic man")
        page.get_by_role("button", name="Add to catalog").click()
        page.wait_for_url("**/ingest/scan-title/", timeout=5000)
        expect(page.get_by_role("status")).to_contain_text("Added ")

        record = Record.objects.get(title_romanized__contains="Halakhic man")
        assert record.source_catalog == "LC"
        scan.refresh_from_db()
        assert scan.status == "confirmed"
        assert scan.selected_candidate_index == 0
        assert scan.created_record == record
        assert scan.candidate_records[0]["source_catalog"] == "LC"
